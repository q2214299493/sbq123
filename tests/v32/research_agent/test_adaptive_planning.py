import copy
import json
import tempfile
import unittest
from pathlib import Path

from adaptive_examples import FIXTURES, read, script
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.loop import run
from sbq123.common.research_agent.planning import context
from sbq123.common.research_agent.recording import replay, verified
from sbq123.common.research_agent.state import handle_proposal, initial, observe, read_requested
from sbq123.common.research_agent.tools import Case


class AdaptivePlanning(unittest.TestCase):
    def initial_decision(self, name):
        case = Case(FIXTURES / (name + ".json"))
        state = initial(case)
        obs = read_requested(case, state, read("intake"))
        observe(state, obs)
        msg = script(name)[1]
        return case, state, msg

    def run_script(self, name):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        path = base / "messages.json"
        path.write_text(json.dumps(script(name)))
        result = run(FIXTURES / (name + ".json"), "scripted", base / "run", 8, 6, 60, script=path)
        self.assertEqual(result["status"], "COMPLETED", result["reason"])
        receipt, state, _ = verified(base / "run", "scripted")
        self.assertEqual(receipt["model_round_trips"], 0)
        replay(base / "run", base / "replay")
        self.assertEqual(verified(base / "replay", "replay")[1], state)
        return state

    def test_missing_and_independent(self):
        state = self.run_script("missing")
        self.assertEqual(state["decisions"]["path"]["missing"], ["endpoint_mapping"])
        self.assertEqual(state["decisions"]["conditions"]["missing"], [])
        self.assertEqual(state["decisions"]["path"]["selected"], "obtain")

    def test_valid_revision(self):
        state = self.run_script("valid")
        self.assertEqual(state["version"], 2)
        self.assertEqual(state["decisions"]["path"]["selected"], "review_record")
        self.assertEqual(state["revisions"][-1]["preserved_tasks"], ["conditions"])
        self.assertEqual(state["decisions"]["path"]["hypotheses"]["compatible"]["status"], "supported")

    def test_irrelevant_update(self):
        state = self.run_script("irrelevant")
        self.assertEqual(state["version"], 1)
        self.assertEqual(state["revisions"][-1]["changes"], {})
        self.assertEqual(state["revisions"][-1]["preserved_tasks"], ["conditions", "path"])

    def test_contradiction_retracts_dependent_precondition_only(self):
        state = self.run_script("contradictory")
        last = state["revisions"][-1]
        h = state["decisions"]["path"]["hypotheses"]["compatible"]
        self.assertEqual((h["status"], h["supporting"], h["contradicting"]), ("challenged", ["review"], ["crosscheck"]))
        self.assertEqual(last["invalidated_prerequisites"], ["endpoint_mapping"])
        self.assertEqual(last["changed_hypotheses"], ["path/compatible"])
        self.assertEqual(state["version"], 3)
        self.assertEqual(state["decisions"]["conditions"], state["revisions"][0]["changes"]["conditions"])

    def test_conflict_cannot_hide_opposing_source(self):
        case, state, msg = self.initial_decision("contradictory")
        handle_proposal(state, msg)
        for step in script("contradictory")[2:-1]:
            if step["type"] == "request":
                observe(state, read_requested(case, state, step))
            else:
                handle_proposal(state, step)
        msg = script("contradictory")[-1]
        msg["changes"]["path"]["because"] = ["review"]
        with self.assertRaises(Blocked):
            handle_proposal(state, msg)
        self.assertEqual(state["version"], 2)

    def test_comparison_and_source_bound_resource(self):
        _, state, msg = self.initial_decision("missing")
        state["observations"][0]["resource_notes"] = {"acquire_additional_evidence": "Owner estimate: two hours"}
        handle_proposal(state, msg)
        actions = state["decisions"]["path"]["alternatives"]
        self.assertEqual([a["id"] for a in actions if not a["blockers"]], ["obtain", "wait"])
        self.assertEqual(actions[1]["resource_estimate"], {"intake": "Owner estimate: two hours"})
        self.assertIsNone(actions[0]["resource_estimate"])

    def test_no_feasible_action(self):
        _, state, msg = self.initial_decision("missing")
        row = msg["changes"]["path"]
        for action in row["alternatives"]:
            action["authorization"] = "external_required"
        row["selected"] = None
        handle_proposal(state, msg)
        self.assertIsNone(state["decisions"]["path"]["selected"])

    def test_unavailable_authorization_or_unmet_computation(self):
        for patch in ({"authorization": "external_required"}, {"category": "propose_computation", "requires": []}):
            with self.subTest(patch=patch):
                _, state, msg = self.initial_decision("missing")
                msg["changes"]["path"]["alternatives"][1].update(patch)
                with self.assertRaises(Blocked):
                    handle_proposal(state, msg)
                self.assertEqual(state["decisions"], {})

    def test_unsupported_claim_or_unsupported_action(self):
        for target, patch in (("hypotheses", {"status": "validated"}), ("hypotheses", {"about": "conditions_review"}),
                              ("alternatives", {"confidence": 0.99}), ("alternatives", {"category": "run_shell"})):
            with self.subTest(patch=patch):
                _, state, msg = self.initial_decision("missing")
                msg["changes"]["path"][target][0].update(patch)
                with self.assertRaises(ValueError):
                    handle_proposal(state, msg)

    def test_no_full_plan_regeneration(self):
        case, state, msg = self.initial_decision("valid")
        handle_proposal(state, msg)
        observe(state, read_requested(case, state, read("review")))
        before = copy.deepcopy(state)
        with self.assertRaises(ValueError):
            handle_proposal(state, msg)
        self.assertEqual(state, before)

    def test_identity_and_critique(self):
        case, state, msg = self.initial_decision("valid")
        handle_proposal(state, msg)
        observe(state, read_requested(case, state, read("review")))
        for mutation in ("identity", "critique"):
            next_msg = script("valid")[-1]
            row = next_msg["changes"]["path"]
            if mutation == "identity":
                row["hypotheses"][0]["expects"] = "unmet"
            else:
                del row["critique"]["assumption"]
            with self.assertRaises(ValueError):
                handle_proposal(state, next_msg)

    def test_unread_reference_and_future_access(self):
        case, state, msg = self.initial_decision("valid")
        self.assertNotIn("review", context(state)["visible"])
        with self.assertRaises(Blocked):
            read_requested(case, state, read("review"))
        msg["changes"]["path"]["because"] = ["review"]
        with self.assertRaises(ValueError):
            handle_proposal(state, msg)

    def test_empty_catalog_requires_explicit_missing_evidence(self):
        data = json.loads((FIXTURES / "missing.json").read_bytes())
        data["evidence"] = {}
        data["planning"]["batches"] = [[]]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.json"
            path.write_text(json.dumps(data))
            state = initial(Case(path))
        msg = script("missing")[1]
        for task, row in msg["changes"].items():
            row["because"] = []
            row["missing"] = state["dependencies"][task]
            row["selected"] = "obtain"
        self.assertTrue(handle_proposal(state, msg))
        self.assertEqual(state["evidence"], {})
        self.assertTrue(all(row["missing"] for row in state["decisions"].values()))

    def test_multiple_scientific_explanations(self):
        _, state, msg = self.initial_decision("missing")
        hypotheses = msg["changes"]["path"]["hypotheses"]
        hypotheses.append({"id": "mismatch", "description": "The endpoint mapping may contain an identity mismatch.",
                           "about": "endpoint_mapping", "expects": "unmet", "reason": "No mapping review yet."})
        handle_proposal(state, msg)
        self.assertEqual(set(state["decisions"]["path"]["hypotheses"]), {"compatible", "mismatch"})

    def test_candidate_must_select_when_an_option_is_feasible(self):
        _, state, msg = self.initial_decision("missing")
        msg["changes"]["path"]["selected"] = None
        with self.assertRaises(ValueError):
            handle_proposal(state, msg)

    def test_document_digest_change_invalidates_replay(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            shutil.copytree(FIXTURES, base / "cases")
            messages = base / "script.json"
            messages.write_text(json.dumps(script("valid")))
            receipt = run(base / "cases/valid.json", "scripted", base / "run", 8, 6, 60, script=messages)
            self.assertEqual(receipt["status"], "COMPLETED")
            doc = base / "cases/records/review.json"
            doc.write_bytes(doc.read_bytes() + b" ")
            with self.assertRaises(Blocked):
                verified(base / "run", "scripted")

    def test_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            messages = base / "messages.json"
            messages.write_text(json.dumps([read("intake")]))
            receipt = run(FIXTURES / "missing.json", "scripted", base / "run", 1, 1, 60, script=messages)
            self.assertEqual(receipt["status"], "BLOCKED")
            self.assertIn("turn budget", receipt["reason"])
