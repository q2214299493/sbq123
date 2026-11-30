import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from adaptive_examples import FIXTURES, script
from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.research_agent import session, session_commands, session_store
from sbq123.common.research_agent.contracts import Blocked


def command(op, args=None, reason="Local planning review", trigger=()):
    return {"op": op, "args": args or {}, "reason": reason, "trigger": list(trigger)}


def declaration(key, requires=(), conditions=None, objective=None):
    return dict(id=key, objective=objective or key, scope="surface study", method="review",
                conditions=conditions or {}, depends_on=list(requires), evidence=[], requirements=[])


class Sessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cases = self.root / "inputs"
        shutil.copytree(FIXTURES, self.cases)
        self.db = self.root / "session.db"
        self.created = session.create(self.db, self.cases / "missing.json", "surface study")

    def apply(self, op, args=None, **kwargs):
        return session_commands.apply(self.db, command(op, args), **kwargs)[1]

    def state(self):
        return session.inspect(self.db)

    def phase(self, key, target, calculation=None):
        return self.apply("transition", {"task": key, "to": target, "calculation_id": calculation})

    def register(self, key, **kwargs):
        return self.apply("add-task", declaration(key, **kwargs))

    def advance(self, name, start=0):
        for message in script(name)[start:]:
            self.apply("message", message)

    def extend(self, name):
        return self.apply("extend-case", {"path": str(self.cases / (name + ".json"))})

    def observation(self, subject, status):
        doc = {"subject": subject, "status": status, "source_id": "manual-review"}
        data = json.dumps(doc).encode()
        path = self.root / (status + ".json")
        path.write_bytes(data)
        return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}

    def reconcile(self, key, ref):
        return self.apply("reconcile", {"task": key, "observation": ref})

    def cli(self, *args, code=0):
        p = subprocess.run([sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent",
                            "session", *map(str, args), "--db", str(self.db)], cwd=self.root,
                           text=True, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_checkpoint_cross_process_and_historical_view(self):
        self.cli("add-evidence", "--id", "intake")
        self.cli("pause")
        self.cli("add-evidence", "--id", "intake", code=2)
        self.cli("resume")
        answer = self.root / "decision.json"
        answer.write_text(json.dumps(script("missing")[1]))
        self.cli("step", "--message", answer)
        current = self.cli("inspect")
        self.assertEqual(current["session_id"], self.created["session_id"])
        self.assertEqual(current["schema_version"], 1)
        self.assertEqual(current["goal"], self.created["goal"])
        self.assertEqual(current["plan_version"], 2)
        self.assertTrue(current["open_questions"] and current["limitations"])
        self.assertNotIn("decision", self.cli("inspect", "--version", 1)["tasks"]["path"])
        self.assertNotIn("observations", current)
        self.assertNotIn("The operating conditions and units have", json.dumps(current))

    def test_hypotheses_and_version_patches(self):
        self.advance("missing")
        before = self.state()
        self.extend("contradictory")
        self.advance("contradictory", 2)
        contested = self.state()
        self.apply("pause")
        self.apply("resume")
        state = self.state()
        path = state["tasks"]["path"]["decision"]
        h = path["hypotheses"]["compatible"]
        self.assertEqual((h["status"], h["supporting"], h["contradicting"], h["unresolved"]),
                         ("contested", ["review"], ["crosscheck"], ["endpoint_mapping"]))
        self.assertEqual(before["tasks"]["conditions"], state["tasks"]["conditions"])
        self.assertEqual(contested["plan_version"], state["plan_version"])
        last = state["history"][-1]
        self.assertEqual(last["new_version"], last["previous_version"] + 1)
        self.assertEqual(last["changed_tasks"], ["path"])
        self.assertEqual(last["preserved_tasks"], ["conditions"])
        self.assertEqual(last["triggering_evidence"], {"crosscheck": state["evidence"]["crosscheck"]})
        self.assertTrue(last["decision_details"]["rationale"])
        recovered = session.inspect(self.db, last["previous_version"])
        self.assertEqual(recovered["tasks"]["path"]["decision"]["hypotheses"]["compatible"]["status"], "supported")

    def test_explicit_reviewer_rejection_keeps_evidence(self):
        self.extend("contradictory")
        self.advance("contradictory")
        args = dict(task="path", hypothesis="compatible", reviewer="operator", reason="Retire this working explanation",
                    evidence=["crosscheck"])
        with self.assertRaises(ValueError):
            self.apply("reject-hypothesis", dict(args, evidence=["intake"]))
        self.apply("reject-hypothesis", args)
        self.apply("resume")
        h = self.state()["tasks"]["path"]["decision"]["hypotheses"]["compatible"]
        self.assertEqual((h["status"], h["evidence_status"]), ("rejected", "contested"))
        self.assertEqual(h["rejection"]["evidence"]["crosscheck"], self.state()["evidence"]["crosscheck"])
        self.assertEqual(h["supporting"], ["review"])

    def test_irrelevant_batch_and_manifest_validation(self):
        self.advance("missing")
        previous = self.state()
        self.extend("irrelevant")
        self.advance("irrelevant", 2)
        self.assertEqual(previous["tasks"], self.state()["tasks"])
        self.assertEqual(previous["plan_version"], self.state()["plan_version"])
        with self.assertRaises(ValueError):
            self.extend("valid")

    def test_dedup_conditions_scope_method_and_evidence(self):
        self.apply("message", script("missing")[0])
        base = declaration("a", conditions={"temperature": {"value": 400, "unit": "K"}})
        self.apply("add-task", base)
        g = self.state()["generation"]
        equivalent = dict(base, id="b", conditions={"temperature": {"value": 400.0, "unit": "K"}})
        self.assertEqual(self.apply("add-task", equivalent), "a")
        self.assertEqual(self.state()["generation"], g)
        for k, fields in enumerate(({"scope": "other"}, {"evidence": ["intake"]}, {"method": "inspect"},
                                    {"conditions": {"temperature": {"value": 410, "unit": "K"}}},
                                    {"conditions": {"temperature": {"value": 400, "unit": "C"}}})):
            task = dict(base, id=f"t{k}", **fields)
            self.assertEqual(self.apply("add-task", task), task["id"])
        with self.assertRaises(ValueError):
            self.apply("add-task", dict(base, id="different", depends_on=["conditions"]))

    def test_graph_transitions_and_local_blocking(self):
        self.register("third", requires=["path", "conditions"])
        self.register("independent")
        original = self.state()["tasks"]["independent"]
        self.assertEqual(self.state()["tasks"]["third"]["blocked_by"], ["conditions", "path"])
        with self.assertRaises(Blocked):
            self.phase("third", "ready")
        with self.assertRaises(ValueError):
            self.phase("path", "completed")
        with self.assertRaises(ValueError):
            self.apply("dependencies", {"task": "path", "depends_on": ["third"]})
        with self.assertRaises(ValueError):
            self.apply("dependencies", {"task": "path", "depends_on": ["missing"]})
        self.phase("path", "awaiting_approval")
        self.phase("path", "ready")
        self.phase("path", "running")
        self.reconcile("path", self.observation("path", "finished"))
        self.phase("path", "completed")
        self.assertEqual(self.state()["tasks"]["third"]["blocked_by"], ["conditions"])
        self.assertEqual(self.state()["tasks"]["independent"], original)
        self.phase("conditions", "blocked")
        self.phase("conditions", "cancelled")
        with self.assertRaises(ValueError):
            self.phase("conditions", "ready")

    def test_supersession_rewires_only_eligible_dependents(self):
        self.register("follow", requires=["path"])
        self.register("replacement")
        prior = self.state()["plan_version"]
        with self.assertRaises(ValueError):
            self.apply("supersede", {"task": "path", "replacement": "follow"})
        self.apply("supersede", {"task": "path", "replacement": "replacement"})
        state = self.state()
        self.assertEqual(state["tasks"]["path"]["status"], "superseded")
        self.assertEqual(state["tasks"]["follow"]["blocked_by"], ["replacement"])
        self.assertEqual(state["history"][-1]["superseded_tasks"], ["path"])
        self.assertEqual(session.inspect(self.db, prior)["tasks"]["follow"]["blocked_by"], ["path"])

    def test_unknown_requires_fresh_reconciliation_never_resubmits(self):
        self.phase("path", "ready")
        self.phase("path", "running", "calc-existing")
        self.cli("resume")
        unknown = self.observation("calc-existing", "unknown")
        self.reconcile("path", unknown)
        with self.assertRaises(Blocked):
            self.phase("path", "completed")
        with self.assertRaises(ValueError):
            self.reconcile("path", self.observation("other", "running"))
        self.reconcile("path", self.observation("calc-existing", "failed"))
        self.assertEqual(self.state()["tasks"]["path"]["status"], "running")
        self.phase("path", "failed")
        task = self.state()["tasks"]["path"]
        self.assertEqual(task["calculation_id"], "calc-existing")
        self.assertEqual(task["execution"]["status"], "failed")

    def test_registry_uses_bound_job_and_latest_event_read_only(self):
        reg = self.root / "owner.db"
        with closing(sqlite3.connect(reg)) as db, db:
            db.executescript("CREATE TABLE jobs(job_record_id, calculation_id);"
                             "CREATE TABLE job_status_history(job_record_id, status_event_id, scheduler_status, checked_at);"
                             "INSERT INTO jobs VALUES('job-A','calc-1');"
                             "INSERT INTO job_status_history VALUES('job-A',1,'RUN','2026-11-30T01:00:00Z');")
        self.phase("path", "ready")
        self.phase("path", "running", "calc-1")
        ref = {"registry": str(reg), "job_record_id": "job-A", "status_event_id": 1}
        before = hashlib.sha256(reg.read_bytes()).hexdigest()
        self.reconcile("path", ref)
        self.assertEqual(hashlib.sha256(reg.read_bytes()).hexdigest(), before)
        with self.assertRaises(Blocked):
            self.reconcile("path", self.observation("calc-1", "finished"))
        with self.assertRaises(Blocked):
            self.reconcile("path", dict(ref, job_record_id="job-B"))
        with closing(sqlite3.connect(reg)) as db, db:
            db.execute("INSERT INTO job_status_history VALUES('job-A',2,'DONE','2026-11-30T02:00:00Z')")
        with self.assertRaises(Blocked):
            self.phase("path", "completed")
        self.reconcile("path", dict(ref, status_event_id=2))
        self.assertEqual(self.state()["tasks"]["path"]["phase"], "running")
        self.phase("path", "completed")

    def test_missing_changed_evidence_and_independent_branch(self):
        self.advance("missing")
        self.register("independent")
        p = self.cases / "records/intake.json"
        original = p.read_bytes()
        p.rename(self.root / "saved.json")
        self.apply("resume")
        self.assertIn("intake", self.state()["evidence_issues"])
        with self.assertRaises(Blocked):
            self.phase("path", "ready")
        self.phase("independent", "ready")
        p.write_bytes(original + b" ")
        self.apply("resume")
        self.assertIn("intake", self.state()["evidence_issues"])
        p.write_bytes(original)
        self.apply("resume")
        self.phase("path", "ready")
        self.assertEqual(self.state()["evidence_issues"], {})

    def test_changed_manifest_and_checkpoint_digest(self):
        path = self.cases / "missing.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(Blocked):
            self.apply("resume")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE session SET digest='bad'")
        with self.assertRaises(ValueError):
            self.state()

    def test_interrupted_transaction_and_duplicate_create(self):
        original = self.state()
        code = ("import sqlite3,os,sys; db=sqlite3.connect(sys.argv[1]); db.execute('BEGIN IMMEDIATE'); "
                "db.execute(\"UPDATE session SET digest='incomplete'\"); os._exit(73)")
        crash = subprocess.run([sys.executable, "-I", "-c", code, str(self.db)], timeout=15)
        self.assertEqual(crash.returncode, 73)
        self.assertEqual(self.cli("inspect"), original)
        with self.assertRaises(FileExistsError):
            session.create(self.db, self.cases / "missing.json", "new session")
        self.assertEqual(self.state(), original)

    def test_concurrent_duplicate_and_stale_writer(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda k: self.register(k, objective="same research"), ("one", "two")))
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.state()["tasks"]), 3)
        with self.assertRaises(Blocked):
            self.apply("pause", expected=0)
        self.assertEqual(self.state()["status"], "active")

    def test_new_scoped_research_task_receives_local_adaptive_decision(self):
        self.advance("missing")
        before = self.state()
        new = dict(declaration("replicate"), requirements=["endpoint_mapping"])
        self.apply("add-task", new)
        response = {"type": "decision", "changes": {"replicate": script("missing")[1]["changes"]["path"]}}
        self.apply("message", response)
        state = self.state()
        self.assertEqual(state["tasks"]["conditions"], before["tasks"]["conditions"])
        self.assertEqual(state["tasks"]["path"], before["tasks"]["path"])
        self.assertIn("decision", state["tasks"]["replicate"])
        self.assertEqual(state["batch"], 1)

    def test_model_cannot_issue_lifecycle_command(self):
        with self.assertRaises(ValueError):
            self.apply("message", command("transition", dict(task="path", to="running", calculation_id="x")))
        self.assertEqual(session_store.inspect(self.db)["generation"], 0)
        with patch("sbq123.common.research_agent.session_commands.live_session") as live:
            self.apply("pause")
            with self.assertRaises(Blocked):
                session_commands.model_step(self.db, None, 10)
            live.assert_not_called()

    def test_registered_project_evidence_remains_an_external_reference(self):
        source = self.root / "reviewed.json"
        source.write_bytes(b'{"private_observation": 1234}')
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        store = self.root / "trust.json"
        store.write_text(json.dumps({"format": "sbq123-project-trust/1", "project": "fixture",
                         "records": [{"kind": "network", "id": "network-7", "decision": "approved",
                                      "reviewer": "fixture reviewer", "reviewed_at": "2026-11-30T01:00:00Z",
                                      "sha256": digest, "path": source.name}]}))
        with patch.dict(os.environ, SBQ123_PROJECT_TRUST_STORE=str(store),
                        SBQ123_PROJECT_TRUST_SHA256=hashlib.sha256(store.read_bytes()).hexdigest()):
            ref = {"kind": "network", "id": "network-7", "sha256": digest}
            with self.assertRaises(Blocked):
                self.apply("link-evidence", dict(ref, sha256="0" * 64))
            key = self.apply("link-evidence", ref)
            self.apply("add-task", dict(declaration("inspect"), evidence=[key]))
            self.register("other")
            self.assertEqual(self.state()["tasks"]["inspect"]["identity"]["evidence"], {key: digest})
            self.assertNotIn("private_observation", json.dumps(self.state()))
            source.write_bytes(b"{}")
            self.cli("resume")
            self.assertEqual(self.state()["tasks"]["inspect"]["stale_evidence"], [key])
            with self.assertRaises(Blocked):
                self.phase("inspect", "ready")
            self.phase("other", "ready")

    def test_matching_observation_required_for_local_completion(self):
        self.phase("path", "ready")
        self.phase("path", "running")
        self.reconcile("path", self.observation("path", "running"))
        with self.assertRaises(Blocked):
            self.phase("path", "completed")
        self.reconcile("path", self.observation("path", "finished"))
        self.phase("path", "completed")
        self.phase("conditions", "ready")
        self.phase("conditions", "running")
        self.reconcile("conditions", self.observation("conditions", "finished"))
        self.phase("conditions", "completed")
        self.register("follow", requires=["path", "conditions"])
        self.phase("follow", "ready")
        self.assertEqual(self.state()["tasks"]["follow"]["status"], "ready")

    def test_model_turn_bound_to_current_session_and_generation(self):
        def respond(channel, payload):
            self.assertEqual(payload["session"]["id"], self.created["session_id"])
            return json.dumps(script("missing")[0]), {"input_sha256": sha256_json(payload)}
        with patch.object(session_commands, "configuration"), patch.object(session_commands, "live_session"), \
                patch.object(session_commands, "live_turn", side_effect=respond):
            state, _ = session_commands.model_step(self.db, None, 10)
        self.assertIn("intake", state["evidence"])

        def stale(channel, payload):
            self.apply("pause")
            return json.dumps(script("missing")[1]), {"input_sha256": sha256_json(payload)}
        with patch.object(session_commands, "configuration"), patch.object(session_commands, "live_session"), \
                patch.object(session_commands, "live_turn", side_effect=stale), self.assertRaises(Blocked):
            session_commands.model_step(self.db, None, 10)
        self.assertEqual(self.state()["plan_version"], 1)
        self.assertEqual(self.state()["status"], "paused")

    def test_restore_selected_plan_into_current_session(self):
        self.advance("missing")
        old = self.state()
        self.apply("dependencies", {"task": "path", "depends_on": ["conditions"]})
        self.apply("restore-plan", {"version": old["plan_version"], "tasks": ["path"]})
        restored = self.state()
        self.assertEqual(restored["tasks"], old["tasks"])
        self.assertEqual(restored["history"][-1]["decision_details"]["restored_from_version"], old["plan_version"])
        self.assertEqual(restored["history"][-1]["changed_tasks"], ["path"])
        self.extend("contradictory")
        self.advance("contradictory", 2)
        with self.assertRaises(Blocked):
            self.apply("restore-plan", {"version": old["plan_version"], "tasks": ["path"]})
        self.assertEqual(self.state()["tasks"]["path"]["decision"]["hypotheses"]["compatible"]["status"], "contested")

    def test_restore_never_rewinds_running_identity(self):
        self.phase("path", "ready")
        old_version = self.state()["plan_version"]
        self.phase("path", "running", "calc-7")
        with self.assertRaises(Blocked):
            self.apply("restore-plan", {"version": old_version, "tasks": ["conditions", "path"]})
        current = self.cli("resume")
        self.assertEqual(current["result"]["requires_reconciliation"], ["path"])
        self.assertEqual(self.state()["tasks"]["path"]["calculation_id"], "calc-7")
