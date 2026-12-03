"""Regression controls for append-only, hash-bound real research evidence."""
from pathlib import Path
import tempfile
import unittest

from sbq123.common.artifacts.artifact_io import sha256_file, write_json_exclusive
from sbq123.common.research_agent import session, session_commands, session_store
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.tools import Case


class ScopedEvidence(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.scope = self.root / "scope"
        self.scope.mkdir()
        self.source = self.scope / "rate.csv"
        self.source.write_bytes(b"role,value\nsummary,1\n")
        self.entry = {"file": "rate.csv", "origin": "archived rate table", "sha256": sha256_file(self.source)}

    def store(self, filename, obj):
        path = self.scope / filename
        write_json_exclusive(path, obj)
        return path

    def packet(self, entry, name="analysis"):
        path = self.store(f"{name}.json", {"kind": "scoped_research", "text": "Source-bound result",
                                           "findings": {"scope": "met"}, "sources": [entry]})
        return {"file": path.name, "sha256": sha256_file(path)}

    def case(self, entries, name="case", *, kind="scoped_research", batches=None, old="Original evidence",
             question="Which pathway is supported?"):
        spec = {"kind": kind, "goal": "Existing question", "tasks": {"old": "Existing assessment"},
                "evidence": entries, "planning": {
                    "requirements": {"old": old, **({"scope": "Scoped evidence"} if entries else {})},
                    "dependencies": {"old": ["old"]}, "batches": batches if batches is not None else [list(entries)]}}
        if kind == "scoped_research":
            spec["question"] = question
        return self.store(f"{name}.json", spec)

    def test_read_reports_source_identity_and_refuses_tampering_or_out_of_scope(self):
        case = Case(self.case({"analysis": self.packet(self.entry)}))
        request = session.read_request("analysis")
        self.assertEqual(case.execute(request)["sources"], [self.entry])
        with self.assertRaisesRegex(Blocked, "Unregistered evidence ID"):
            case.execute(session.read_request("oxide_rate"))
        self.source.write_bytes(b"unexpected\n")
        with self.assertRaisesRegex(Blocked, "Source artifact changed"):
            case.execute(request)
        outside = self.root / "outside.csv"
        outside.write_bytes(b"role,value\nsummary,1\n")
        path = self.case({"outside": self.packet(dict(self.entry, file="../outside.csv"), "outside")}, "boundary")
        with self.assertRaisesRegex(Blocked, "escaped"):
            Case(path).execute(session.read_request("outside"))

    def test_append_preserves_old_requirements_and_surfaces_pending_batch(self):
        db = self.root / "session.db"
        base = self.case({}, "base", kind="synthetic")
        state = session.create(db, base, "Surface study")

        def apply(op, args):
            previous = session_store.inspect(db)
            return session_commands.apply(db, {"op": op, "args": args, "trigger": [], "reason": "Regression control"},
                                          previous["generation"])[0]

        initial = apply("message", {"type": "decision", "changes": {"old": {
            "interpretation": "No evidence yet", "because": [], "missing": ["old"],
            "hypotheses": [{"id": "basis", "description": "Basis available", "about": "old", "expects": "met",
                            "reason": "Check source"}],
            "alternatives": [
                {"id": key, "category": category, "objective": key, "requires": [], "gain": "Record evidence",
                 "limitation": "Source unavailable", "risk": "Unresolved", "authorization": "planning_only",
                 "effect": "Record gap", "tradeoff": "Read-only"} for key, category in
                (("review", "inspect_existing_evidence"), ("stop", "stop_with_limitations"))],
            "selected": "review", "rationale": "Read an archive", "would_change": "A matching source",
            "critique": dict.fromkeys(("alternative_explanation", "missing_or_conflicting", "assumption",
                                      "prerequisites", "necessity", "independent_work"), "Check evidence")}}})
        entries = {"analysis": self.packet(self.entry)}
        invalid = self.case(entries, "invalid", old="Changed", batches=[[], ["analysis"]])
        with self.assertRaisesRegex(ValueError, "changes existing research requirements"):
            apply("extend-case", {"path": str(invalid)})
        updated = self.case(entries, "updated", batches=[[], ["analysis"]])
        apply("extend-case", {"path": str(updated)})
        reopened = apply("add-task", {"id": "review", "objective": "Inspect archived surface data",
                                     "method": "adaptive_planning", "scope": "one facet", "conditions": {},
                                     "evidence": [], "depends_on": [], "requirements": ["scope"]})
        bound = session.checked_case(reopened)
        research = session.hydrate(reopened, bound)
        self.assertEqual(reopened["session_id"], state["session_id"])
        self.assertEqual(reopened["decisions"], initial["decisions"])
        self.assertEqual(research["batch"], 1)
        self.assertEqual(set(research["tasks"]), {"old", "review"})
        self.assertEqual(session.checked_case(reopened).question, "Which pathway is supported?")
        self.assertEqual(apply("message", session.read_request("analysis"))["read_order"], ["analysis"])
