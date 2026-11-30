"""Regression checks for hypothesis status and its evidence history."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from adaptive_examples import FIXTURES, read, script
from sbq123.common.research_agent.loop import run
from sbq123.common.research_agent.planning_contract import assess, hypothesis
from sbq123.common.research_agent.recording import replay, verified


class HypothesisStatus(unittest.TestCase):
    def test_status_is_relative_to_the_prediction(self):
        for expects, opposite in (("met", "unmet"), ("unmet", "met")):
            row = dict(id="h", description="A testable prediction", about="p", expects=expects, reason="Review")
            cases = [
                (["unknown"], "unresolved", [], []),
                ([expects], "supported", ["doc0"], []),
                ([opposite], "challenged", [], ["doc0"]),
                ([expects, opposite], "contested", ["doc0"], ["doc1"]),
                ([opposite, expects, "unknown"], "contested", ["doc1"], ["doc0"]),
            ]
            for values, status, support, contrary in cases:
                with self.subTest(expects=expects, evidence=values):
                    observations = [{"id": f"doc{i}", "findings": {"p": value}} for i, value in enumerate(values)]
                    result = hypothesis(row, "task", ["p"], {"p": assess(observations, "p")}, {})
                    self.assertEqual(result["status"], status)
                    self.assertEqual(result["supporting"], support)
                    self.assertEqual(result["contradicting"], contrary)
                    self.assertEqual(result["unresolved"], [] if status == "supported" else ["p"])

    def test_reassessment_uses_current_sources_and_preserves_previous_snapshot(self):
        row = dict(id="h", description="A testable prediction", about="p", expects="met", reason="Initial review")
        support = {"id": "a", "findings": {"p": "met"}}
        contrary = {"id": "b", "findings": {"p": "unmet"}}
        old = hypothesis(row, "task", ["p"], {"p": assess([support, contrary], "p")}, {})
        for current, status, pro, con, pending in [
            ([support], "supported", ["a"], [], []),
            ([contrary], "challenged", [], ["b"], ["p"]),
            ([], "unresolved", [], [], ["p"]),
        ]:
            with self.subTest(status=status):
                revised = hypothesis(dict(row, reason="Reassess the new evidence set"), "task", ["p"],
                                     {"p": assess(current, "p")}, {"h": old})
                self.assertEqual((revised["status"], revised["supporting"], revised["contradicting"],
                                  revised["unresolved"]), (status, pro, con, pending))
                self.assertEqual(revised["id"], old["id"])
        self.assertEqual((old["status"], old["supporting"], old["contradicting"]), ("contested", ["a"], ["b"]))

    def test_later_record_and_irrelevant_update_preserve_the_dispute(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = root / "cases"
            shutil.copytree(FIXTURES, cases)
            path = cases / "contradictory.json"
            manifest = json.loads(path.read_bytes())
            manifest["evidence"]["display"] = json.loads((cases / "irrelevant.json").read_bytes())["evidence"]["display"]
            manifest["planning"]["batches"].append(["display"])
            path.write_text(json.dumps(manifest), encoding="utf-8")
            answers = script("contradictory") + [read("display"), {"type": "decision", "changes": {}}]
            messages = root / "answers.json"
            messages.write_text(json.dumps(answers), encoding="utf-8")
            out = root / "run"
            receipt = run(path, "scripted", out, 8, 4, 60, script=messages)
            self.assertEqual(receipt["status"], "COMPLETED", receipt["reason"])
            _, state, _ = verified(out, "scripted")
            history = state["revisions"]
            self.assertEqual([r["version"] for r in history], [1, 2, 3, 3])
            self.assertEqual(history[1]["changes"]["path"]["hypotheses"]["compatible"]["status"], "supported")
            current = state["decisions"]["path"]
            self.assertEqual(current, history[2]["changes"]["path"])
            self.assertEqual(history[3]["changes"], {})
            h = current["hypotheses"]["compatible"]
            self.assertEqual((h["status"], h["supporting"], h["contradicting"], h["unresolved"]),
                             ("contested", ["review"], ["crosscheck"], ["endpoint_mapping"]))
            self.assertEqual(state["decisions"]["conditions"], history[0]["changes"]["conditions"])
            replay(out, root / "replay")
            self.assertEqual(verified(root / "replay", "replay")[1], state)

            # A missing original cannot retroactively remove one side of a verified dispute.
            original = cases / manifest["evidence"]["review"]["file"]
            original.rename(original.with_suffix(".withheld"))
            with self.assertRaises(FileNotFoundError):
                verified(out, "scripted")
            with self.assertRaises(FileNotFoundError):
                replay(out, root / "missing-source-replay")
            self.assertFalse((root / "missing-source-replay").exists())
