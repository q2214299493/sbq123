"""Contract and orchestration regressions. Geometry integration also runs in the review demonstration."""
import copy
import json
import tempfile
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from adaptive_examples import FIXTURES
from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import atomistic, session, session_commands, session_store
from sbq123.common.research_agent.atomistic_contract import MODEL_FIELDS, assignment, source_bytes, validate_spec
from sbq123.common.research_agent.contracts import Blocked


class Atomistic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "session.db"
        session.create(self.db, FIXTURES / "missing.json", "Study")
        params = dict(id="model", objective="Model comparison", method="atomistic_strategy", conditions={},
                      scope="Local inspection", evidence=[], depends_on=[], requirements=[])
        for op, args in [("add-task", params), ("transition", {"task": "model", "to": "ready", "calculation_id": None})]:
            session_commands.apply(self.db, atomistic.command(op, args, "Director review"))
        self.state = session_store.inspect(self.db)
        source = self.root / "record"
        source.write_bytes(b"fixture")
        self.digest = sha256_bytes(source.read_bytes())
        claims = {"catalyst_identity": "X", "calculation_purpose": "Compare", "adsorbates": "A",
                  "crystal_structure_reference": "slab", "structure_provenance": "registered slab"}
        self.cards = {"s": dict(source="slab", claims=claims, note="Test source", polarity="support"),
                      "opp": dict(source="opposing", claims={"active_phase": "other"}, note="Disputed", polarity="contradict")}
        self.doc = dict(version="atomistic-assignment/1", session_id=self.state["session_id"], task="model",
                        fingerprint=self.state["tasks"]["model"]["fingerprint"], cards=self.cards,
                        sources={k: {"path": "record", "sha256": self.digest} for k in ("slab", "opposing", "plan")},
                        recipe={"slab": "slab", "plan": "plan", "surface_family": "registered"})
        self.manifest = self.root / "assignment.json"
        self.pin = atomistic.save(self.manifest, self.doc)
        self.candidates = {"c1": {"path": "record", "sha256": self.digest, "site": "site-A", "adsorbate": "A",
                                  "geometry": "fixture"}}
        model = {k: {"status": "documented", "value": claims[k], "basis": ["s"]} if k in claims else
                 {"status": "unknown", "value": None, "basis": []} for k in MODEL_FIELDS}
        self.spec = dict(version="CatalystModelSpec/1", model=model, supporting_evidence=["s"],
                         contradicting_evidence=["opp"], unresolved_fields=[k for k in MODEL_FIELDS if k not in claims],
                         candidate_models=[{"id": "c1", "comparison": "Review alternative coordination."}])
        self.propose = {"action": "propose", "spec": self.spec, "plan": ["Compare"], "discoveries": []}
        self.critic = dict(action="critique", assumption="Working phase uncertain", alternative="Alternative phase",
                           missing="Operando data", failure_pattern="Site migration", verdict="return")
        self.read = {"action": "read", "ids": list(self.cards)}

    def check(self, spec):
        validate_spec(spec, self.cards, set(self.cards), self.candidates)

    def test_contract_unknown_and_hypothesis(self):
        self.check(self.spec)
        self.spec["model"]["active_site_hypothesis"] = {"status": "hypothesis", "value": "Proposed site", "basis": ["s"]}
        self.check(self.spec)

    def test_contract_fabricated_indices_conflicts_or_dropped_sources(self):
        for key, value in (("surface_orientation", "(111)"), ("surface_termination", "metal"), ("active_phase", "other")):
            spec = copy.deepcopy(self.spec)
            spec["model"][key] = {"status": "documented", "value": value, "basis": ["s"]}
            with self.assertRaises(ValueError):
                self.check(spec)
        for key, value in (("contradicting_evidence", []), ("unresolved_fields", []), ("candidate_models", []),
                           ("version", "0"), ("candidate_models", [{"id": "invented", "comparison": "x"}])):
            with self.assertRaises(ValueError):
                self.check(dict(self.spec, **{key: value}))
        with self.assertRaises(ValueError):
            validate_spec(self.spec, self.cards, {"s"}, self.candidates)
        self.spec["model"]["surface_termination"]["value"] = "fabricated"
        with self.assertRaises(ValueError):
            self.check(self.spec)

    def test_assignment_and_source_binding(self):
        self.assertEqual(assignment(self.manifest, self.pin, self.state, "model"), self.doc)
        with self.assertRaises(Blocked):
            assignment(self.manifest, "0"*64, self.state, "model")
        with self.assertRaises(Blocked):
            assignment(self.manifest, self.pin, dict(self.state, session_id="other"), "model")
        for path in ("../record", str(self.root / "record")):
            with self.assertRaises(ValueError):
                source_bytes(self.root, {"path": path, "sha256": self.digest})
        (self.root / "record").write_bytes(b"changed")
        with self.assertRaises(Blocked):
            source_bytes(self.root, self.doc["sources"]["slab"])

    def loop(self, messages, actions=4, turns=12):
        self.journal = []
        answers = iter(messages)
        with patch.object(atomistic, "geometry", return_value=self.candidates):
            return atomistic.decision_loop(lambda _: (json.dumps(next(answers)), None), self.doc, {},
                                           self.manifest, self.root, time.monotonic()+30, turns, actions, self.journal)

    def test_proposer_critic_gate_revision_and_comparison(self):
        bad = dict(self.propose, spec=dict(self.spec, contradicting_evidence=[]))
        messages = [self.read, {"action": "generate"}, bad, self.critic, self.propose,
                    dict(self.critic, verdict="revise"), self.propose, self.critic]
        result = self.loop(messages)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["spec"]["contradicting_evidence"], ["opp"])
        self.assertIn("rejected", self.journal[3])
        self.assertEqual(sum(x["phase"]=="critic" for x in self.journal), 3)

    def test_forbidden_tools_and_budgets(self):
        denied = {"action": "shell", "command": "not executed"}
        result = self.loop([denied], turns=1)
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertIn("Unsupported", self.journal[0]["rejected"])
        self.assertEqual(self.loop([self.read, {"action": "generate"}], actions=1)["status"], "budget_exhausted")

    def test_critic_cannot_bypass_geometry(self):
        self.assertEqual(self.loop([self.read, self.propose, self.critic], turns=3)["status"], "budget_exhausted")
        self.assertIn("rejected", self.journal[-1])

    def args(self, messages):
        script = self.root / "replies.json"
        atomistic.save(script, messages)
        return Namespace(db=self.db, task="model", out=self.root/"run", assignment=self.manifest, sha256=self.pin,
                         script=script, model_config=None, max_turns=10, max_actions=4, timeout_seconds=30)

    def test_authorization_return_preserves_independent_and_provenance(self):
        before = session.inspect(self.db)["tasks"]["path"]
        handoff = atomistic.run(self.args([{"action":"request", "missing":["qualified endpoint"], "authorization":["DFT review"]}]))
        self.assertEqual(handoff["status"], "authorization_required")
        state = session.inspect(self.db)
        self.assertEqual(state["tasks"]["path"], before)
        self.assertEqual(state["tasks"]["model"]["phase"], "failed")
        self.assertEqual(state["tasks"]["model"]["execution"]["source_id"], "atomistic/"+handoff["result_sha256"])
        self.assertEqual(handoff["result_sha256"], sha256_bytes((self.root/"run/result.json").read_bytes()))

    def test_paused_or_stale_session_does_not_close_task(self):
        args = self.args([{"action":"request", "missing":["data"], "authorization":[]}])
        def concurrent(*unused):
            session_commands.apply(self.db, atomistic.command("pause", {}, "Director paused"))
            return {"status":"missing_prerequisites", "missing":["data"], "authorization":[]}
        with patch.object(atomistic, "decision_loop", side_effect=concurrent), self.assertRaises(Blocked):
            atomistic.run(args)
        self.assertEqual(session.inspect(self.db)["tasks"]["model"]["phase"], "running")
        self.assertFalse((args.out/"director.json").exists())
        with self.assertRaises(Blocked):
            atomistic.run(args)

    def test_geometry_refusal_returns_to_specialist_for_missing_input(self):
        messages = iter([self.read, {"action": "generate"}, {"action": "request", "missing": ["reviewed plan"],
                                                            "authorization": []}])
        journal = []
        with patch.object(atomistic, "geometry", side_effect=ValueError("Missing reviewed plan")):
            result = atomistic.decision_loop(lambda _: (json.dumps(next(messages)), None), self.doc, {},
                self.manifest, self.root, time.monotonic()+30, 5, 4, journal)
        self.assertEqual(result["status"], "missing_prerequisites")
        self.assertEqual(journal[-1]["input"]["feedback"]["gate_error"], "Missing reviewed plan")

    def test_exact_geometry_hash_and_registered_adsorbate_are_required(self):
        for change in ({"sha256": "0"*64}, {"adsorbate": "other"}):
            candidates = {"c1": dict(self.candidates["c1"], **change)}
            with self.assertRaises((Blocked, ValueError)):
                atomistic.checked_result(self.propose, self.critic, self.doc, self.cards, candidates, self.root)

    def test_unknown_fields_and_coordinate_injection_are_rejected(self):
        with self.assertRaises(ValueError):
            self.check(dict(self.spec, poscar="unconstrained coordinates"))
        result = self.loop([self.read, {"action": "generate", "coordinates": [[0, 0, 0]]}], turns=2)
        self.assertEqual(result["status"], "budget_exhausted")
        self.assertIn("rejected", self.journal[1])

    def test_conflicting_supported_claim_cannot_be_reported_as_documented(self):
        self.cards["opp"]["claims"] = {"catalyst_identity": "Y"}
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            self.check(self.spec)
