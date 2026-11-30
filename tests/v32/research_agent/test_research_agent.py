import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import sbq123.common.research_agent as agent
from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.research_agent.model_adapter import scripted_turn
from sbq123.common.research_agent.contracts import Blocked, decode, message
from sbq123.common.research_agent.loop import run
from sbq123.common.research_agent.recording import replay, verified
from sbq123.common.research_agent.tools import Case

FIXTURES = Path(__file__).parent / "fixtures"
READ = {"type": "request", "tool": "read", "arguments": {"id": "dossier"}}


class ResearchHost(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixtures = self.root / "fixtures"
        shutil.copytree(FIXTURES, self.fixtures)
        self.case = self.fixtures / "missing_endpoint.json"
        self.out = self.root / "run"

    def launch(self, **kwargs):
        return run(self.case, "scripted", self.out, kwargs.get("turns", 4), kwargs.get("actions", 8), 60)

    def replace_entry(self, path):
        data = decode(self.case.read_bytes())
        data["evidence"]["dossier"]["file"] = path
        self.case.write_text(json.dumps(data), encoding="utf-8")

    def test_installed_entry(self):
        if sys.flags.isolated:
            self.assertTrue(Path(agent.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()))
        result = subprocess.run([sys.executable, "-I", "-B", "-m", agent.__name__, "--help"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("replay", result.stdout)

    def test_request_final_and_replay(self):
        result = self.launch()
        self.assertEqual((result["status"], result["rounds"], result["model_round_trips"],
                          result["host_tool_executions"]), ("COMPLETED", 2, 0, 1))
        _, state, _ = verified(self.out, "scripted")
        self.assertEqual({r["task"]: r["status"] for r in state["plan"]},
                         {"path": "waiting", "conditions": "ready"})
        target = self.root / "replay"
        result = replay(self.out, target)
        self.assertEqual((result["model_round_trips"], result["host_tool_executions"]), (0, 0))
        self.assertEqual(verified(target, "replay")[1], state)
        with self.assertRaises(FileExistsError):
            replay(self.out, target)

    def test_transport_uses_one_session_and_receives_previous_observation(self):
        seen = []
        session = object()

        def decide(active_session, payload):
            self.assertIs(active_session, session)
            seen.append(list(payload["state"]["observations"]))
            return json.dumps(scripted_turn(payload)), {
                "thread": "mock", "turn": str(len(seen)), "model": "mock",
                "usage": None, "input_sha256": sha256_json(payload)}

        settings = ({"model": "mock", "executable": sys.executable, "transport": "test"}, [])
        with (patch("sbq123.common.research_agent.loop.configuration", return_value=settings),
              patch("sbq123.common.research_agent.loop.live_session", return_value=nullcontext(session)) as opened,
              patch("sbq123.common.research_agent.loop.live_turn", side_effect=decide)):
            receipt = run(self.case, "live", self.out, 4, 8, 60, self.case)
        opened.assert_called_once()
        self.assertEqual(receipt["status"], "COMPLETED")
        self.assertEqual(seen[0], [])
        self.assertEqual(seen[1], [Case(self.case).execute(READ)])
        verified(self.out, "live")

    def test_invalid_protocol(self):
        for obj in (dict(READ, tool="shell"), dict(READ, path="extra"),
                    dict(READ, arguments={"id": "../outside"})):
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                message(obj)
        with self.assertRaises(ValueError):
            decode('{"tool":"read","tool":"list"}')
        with patch("sbq123.common.research_agent.loop.scripted_turn", return_value=dict(READ, tool="shell")):
            receipt = self.launch()
        self.assertEqual(receipt["status"], "FAILED")
        self.assertIn("rejected", (self.out / "journal.jsonl").read_text())

    def test_unregistered_id(self):
        with self.assertRaises(Blocked):
            Case(self.case).execute(dict(READ, arguments={"id": "unknown"}))

    def test_traversal(self):
        self.replace_entry("../outside.json")
        with self.assertRaises(ValueError):
            Case(self.case)

    def test_link_escape(self):
        outside = self.root / "outside"
        outside.mkdir()
        shutil.copy(self.fixtures / "records/packet_a.json", outside / "data.json")
        link = self.fixtures / "external"
        if os.name == "nt":
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(outside)], check=True,
                           capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.replace_entry("external/data.json")
        with self.assertRaises(Blocked):
            Case(self.case).execute(READ)

    def test_changed_source(self):
        source = self.fixtures / "records/packet_a.json"
        source.write_bytes(source.read_bytes() + b" ")
        receipt = self.launch()
        self.assertEqual(receipt["status"], "BLOCKED")
        self.assertIn("digest changed", receipt["reason"])

    def test_action_budget(self):
        result = self.launch(actions=0)
        self.assertEqual((result["status"], result["host_tool_executions"]), ("BLOCKED", 0))

    def test_turn_budget_and_duplicate_read(self):
        with patch("sbq123.common.research_agent.loop.scripted_turn", return_value=READ):
            result = self.launch(turns=2)
        state = decode((self.out / "research_state.json").read_bytes())
        self.assertEqual((result["status"], result["host_tool_executions"], len(state["observations"])),
                         ("BLOCKED", 2, 1))

    def test_claims_require_observations(self):
        final = {"type": "final", "judgment": "Unverified", "hypotheses": [], "open_questions": [],
                 "plan": [{"task": task, "status": "ready", "next_step": "Check", "because": ["unread"]}
                          for task in ("path", "conditions")]}
        with patch("sbq123.common.research_agent.loop.scripted_turn", return_value=final):
            self.assertEqual(self.launch()["status"], "BLOCKED")

    def test_all_tasks_preserved(self):
        final = {"type": "final", "judgment": "Incomplete", "hypotheses": [], "open_questions": [],
                 "plan": [{"task": "path", "status": "waiting", "next_step": "Check", "because": ["dossier"]}]}
        with patch("sbq123.common.research_agent.loop.scripted_turn", side_effect=[READ, final]):
            self.assertEqual(self.launch()["status"], "FAILED")

    def test_verify_detects_tampering_and_source_changes(self):
        self.launch()
        with self.assertRaises(ValueError):
            verified(self.out, "live")
        source = self.fixtures / "records/packet_a.json"
        source.write_bytes(source.read_bytes() + b" ")
        with self.assertRaises(Blocked):
            verified(self.out, "scripted")
        (self.out / "journal.jsonl").write_bytes(b"")
        with self.assertRaises(ValueError):
            verified(self.out, "scripted")
