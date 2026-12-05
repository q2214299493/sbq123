"""Question-scoped decisions through the actual Research Session and Specialist engine."""
from hashlib import sha256
import json

import pytest

from sbq123.common.research_agent import execution_engine, session, session_commands, session_store
from sbq123.common.research_agent.contracts import Blocked
from test_execution_engine import cli


def save(root, name, doc):
    path = root / name
    raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
    path.write_bytes(raw)
    return {"file": name, "sha256": sha256(raw).hexdigest()}


def send(db, doc):
    return op(db, "message", doc)[1]


def op(db, name, args):
    return session_commands.apply(db, {"op": name, "args": args, "reason": "reasoning regression", "trigger": []})


def setup(root, *, admits_path=True, wrong_configuration=False):
    seed = save(root, "seed.xyz", b"2\nfrozen\nCu 0 0 0\nC 0 0 2\n")
    parent = save(root, "parent.xyz", b"1\nfrozen\nCu 0 0 0\n")
    row = {"id": "test", "structure": "seed", "format": "xyz", "pbc": [False, False, False],
           "structure_kind": "local", "representation": "coordinates", "support": [1], "adsorbate": [2],
           "motif": "single contact", "questions": ["A geometric hypothesis"], "minimum_separation_A": 0.8,
           "reference": "parent", "reference_map": [1]}
    packet = save(root, "geometry.json", {"schema": "structure-assessment/1", "row": row,
                                         "sources": {"seed": seed["file"], "parent": parent["file"]}})
    refs = [dict(ref, origin="local test fixture") for ref in (packet, seed, parent)]
    first = save(root, "initial.json", dict(kind="scoped_research", text="Pinned inputs",
                                         findings={"path": "met"} if admits_path else {}, sources=refs))
    second = save(root, "later.json", dict(kind="scoped_research", text="Contrary case observation",
                                          findings={"path": "unmet", "contact": "unknown"}, sources=refs))
    hash_value = seed["sha256"] if not wrong_configuration else "0" * 64
    spec = {"question_id": "surface", "observables": {
        "contact": {"scope": "geometry", "description": "Seed separation exceeds the declared limit",
                    "measurement": {"metric": "minimum_adsorbate_lattice_A", "comparison": "at_least",
                                    "threshold": 3.0, "structure_sha256": hash_value}},
        "path": {"scope": "mechanism", "description": "Matched mechanism comparison", "measurement": None},
    }}
    case = save(root, "case.json", dict(kind="scoped_research", goal="Probe competing explanations",
                                      question="Which evidence changes an explanation?", tasks={},
                                      evidence={"initial": first, "later": second}, reasoning=spec,
                                      planning={"requirements": {"path": "Mechanism", "contact": "Geometry"},
                                                "dependencies": {}, "batches": [["initial"], ["later"]]},
                                      director_budget={"parallel_slots": 2, "resource_units": 2}))
    db = root / "reasoning.sqlite"
    session.create(db, root / case["file"], "test")
    send(db, session.read_request("initial"))
    return db


def hypothesis(key, topic, scope, value, *, replaces=None):
    return {"id": key, "description": f"Declared prediction {key}", "scope": scope,
            "predictions": {topic: value}, "falsification_conditions": [topic], "assumptions": ["Fixed scope"],
            "uncertainty": "No calibrated probability", "replaces": replaces}


def study(key, targets, *, topic="contact", method="geometry_review", cost="low", depends_on=(), replaces=None):
    return {"id": key, "observable": topic, "targets": targets, "route": method, "objective": f"Test {key}",
            "cost": cost, "resource_units": 1, "uncertainty": "Comparison under fixed scope",
            "failure_modes": ["Missing compatible inputs"], "requires": [], "depends_on": list(depends_on),
            "evidence": ["initial"], "inputs": {"source": {"evidence": "initial", "artifact": 1}}
            if method == "geometry_review" else {}, "replaces": replaces}


def propose(db, hypotheses, investigations=()):
    return send(db, {"type": "hypothesis_review", "reason": "Competing predictions",
                     "hypotheses": hypotheses, "investigations": list(investigations)})


def reasoning(db):
    return session.inspect(db)["reasoning"]


def geometry_hypotheses():
    return [hypothesis("high", "contact", "geometry", "met"), hypothesis("low", "contact", "geometry", "unmet")]


def test_competition_conflict_scope_and_history(tmp_path):
    db = setup(tmp_path)
    rows = [hypothesis("one", "path", "mechanism", "met"),
            hypothesis("two", "path", "mechanism", "met"),
            hypothesis("alternative", "path", "mechanism", "unmet")]
    propose(db, rows)
    first = reasoning(db)
    h = first["hypotheses"]
    assert h["one"]["status"] == h["two"]["status"] == "supported"
    assert h["alternative"]["status"] == "challenged"
    assert h["one"]["supporting_evidence"]["path"] == h["alternative"]["contradicting_evidence"]["path"]
    send(db, session.read_request("later"))
    next_view = reasoning(db)
    assert all(row["status"] == "contested" and row["version"] == 2 for row in next_view["hypotheses"].values())
    assert all(row["critique"] == "COUNTEREVIDENCE_FOUND" for row in next_view["hypotheses"].values())
    assert next_view["decision"]["distinguishable_by_proposals"] is False
    assert next_view["decision"]["action"] == "request_information"
    checkpoints = session_store.inspect(db)["checkpoints"]
    prior, current = [row["result"] for row in checkpoints if row["action"] == "hypothesis_reassessment"]
    assert prior["hypotheses"]["one"]["status"] == "supported"
    assert current["hypotheses"]["one"]["status"] == "contested"
    updated = hypothesis("one-new", "path", "mechanism", "unmet", replaces="one")
    propose(db, [updated])
    assert reasoning(db)["hypotheses"]["one"]["status"] == "superseded"
    original = session_store.inspect(db)
    propose(db, [updated])
    assert session_store.inspect(db) == original
    with pytest.raises(Blocked, match="new, unique"):
        propose(db, [dict(updated, description="Repurpose an existing identity")])


def test_rank_task_binding_real_result_and_stale_evidence(tmp_path):
    db = setup(tmp_path)
    hypotheses = geometry_hypotheses()
    expect = ["high", "low"]
    propose(db, hypotheses, [
        study("expensive", expect, cost="high"),
        study("best", expect),
        study("later-test", expect, depends_on=["best"]),
        study("same", ["high"]),
    ])
    view = reasoning(db)
    assert view["decision"]["action"] == "run_investigation"
    assert view["decision"]["investigation"] == "best"
    assert view["ranking"][0]["discriminating_pairs"] == [expect]
    assert view["ranking"][0]["falsification_criteria"] == {"high": "unmet", "low": "met"}
    assert view["ranking"][0]["information_gain"] == "qualitative_only"
    assert view["hypotheses"]["high"]["critique"] == "INSUFFICIENT_EVIDENCE"
    with pytest.raises(Blocked, match="prerequisite"):
        send(db, {"type": "investigate", "id": "later-test"})
    request_path = save(tmp_path, "select.json", {"type": "investigate", "id": None})
    returned = cli(db, "step", "--message", str(tmp_path / request_path["file"]))
    assert returned.returncode == 0, returned.stdout + returned.stderr
    binding = session.inspect(db)["tasks"]["best"]["identity"]["method_inputs"]["investigation"]
    assert binding["hypotheses"]["high"]["expected"] == "met"
    execution_engine.run(db, 20)
    view = reasoning(db)
    assert view["hypotheses"]["high"]["status"] == "falsified"
    assert view["hypotheses"]["low"]["status"] == "supported"
    assert view["hypotheses"]["high"]["critique"] == "HYPOTHESIS_FALSIFIED"
    test = next(row["test"] for row in view["ranking"] if row["id"] == "best")
    assert test["observation"]["measurement"]["value"] == 2
    assert test["observation"]["sha256"] == view["decision"]["completed_tasks"]["best"]
    assert send(db, {"type": "investigate", "id": "later-test"})["created"] == ["later-test"]
    child = session.inspect(db)["tasks"]["later-test"]
    assert child["depends_on"] == ["best"]
    (tmp_path / "seed.xyz").write_bytes(b"changed source")
    view = reasoning(db)
    assert view["hypotheses"]["high"]["status"] == "unresolved"
    assert view["decision"]["action"] == "request_current_evidence"
    assert view["stale_evidence"]["initial"]
    assert next(row["test"]["status"] for row in view["ranking"] if row["id"] == "best") == "TEST_STALE"
    assert execution_engine.run(db, 20)[1]["attempts"] == []
    op(db, "resume", {})
    assert reasoning(db)["current_is_recorded"]


def test_new_admitted_evidence_invalidates_prior_basis(tmp_path):
    db = setup(tmp_path)
    targets = ["high", "low"]
    propose(db, geometry_hypotheses(), [
        study("first-check", targets), study("downstream", targets, depends_on=["first-check"]),
    ])
    send(db, {"type": "investigate", "id": "first-check"})
    execution_engine.run(db, 20)
    send(db, {"type": "investigate", "id": "downstream"})
    previous = reasoning(db)
    assert previous["hypotheses"]["high"]["status"] == "falsified"
    send(db, session.read_request("later"))
    state = session.inspect(db)
    assert state["tasks"]["downstream"]["status"] == "blocked"
    assert state["tasks"]["downstream"]["invalidated_dependencies"] == ["first-check"]
    assert state["reasoning"]["hypotheses"]["high"]["status"] == "unresolved"
    assert state["reasoning"]["recorded_version"] > previous["recorded_version"]


def test_single_supported_explanation_stays_scope_bound(tmp_path):
    db = setup(tmp_path)
    propose(db, geometry_hypotheses(), [study("scope", ["high", "low"])])
    send(db, {"type": "investigate", "id": None})
    execution_engine.run(db, 20)
    view = reasoning(db)
    assert view["decision"]["action"] == "review_supported_explanation"
    assert view["hypotheses"]["low"]["status"] == "supported"


def test_wrong_configuration_is_not_falsifying_evidence(tmp_path):
    db = setup(tmp_path, wrong_configuration=True)
    propose(db, geometry_hypotheses(), [study("scope", ["high", "low"])])
    send(db, {"type": "investigate", "id": "scope"})
    execution_engine.run(db, 20)
    view = reasoning(db)
    assert view["ranking"][0]["test"]["measurement_status"] == "OUT_OF_SCOPE"
    assert all(h["status"] == "unresolved" for h in view["hypotheses"].values())


def test_failed_worker_never_falsifies_and_replacement_recovers(tmp_path, monkeypatch):
    db = setup(tmp_path)
    propose(db, geometry_hypotheses(), [study("first-check", ["high", "low"])])
    send(db, {"type": "investigate", "id": None})
    with monkeypatch.context() as patch:
        patch.setattr(execution_engine, "run_worker", lambda *_: (None, "timeout", "Controlled worker timeout"))
        execution_engine.run(db, 20)
    before = reasoning(db)
    assert before["decision"]["action"] == "review_failed_investigation"
    assert before["ranking"][0]["test"]["status"] == "TEST_FAILED"
    assert all(h["status"] == "unresolved" for h in before["hypotheses"].values())
    propose(db, [], [study("replacement", ["high", "low"], replaces="first-check")])
    assert send(db, {"type": "investigate", "id": None})["created"] == ["replacement"]
    execution_engine.run(db, 20)
    state = session.inspect(db)
    assert state["reasoning"]["hypotheses"]["high"]["status"] == "falsified"
    assert state["tasks"]["first-check"]["phase"] == "superseded"
    assert state["tasks"]["first-check"]["attempts"][0]["result"]["failure"]["category"] == "timeout"


def test_pinned_independent_mechanism_observation_and_prompt_injection(tmp_path, monkeypatch):
    db = setup(tmp_path, admits_path=False)
    h = hypothesis("one", "path", "mechanism", "met")
    propose(db, [h])
    original = session_store.inspect(db)
    with pytest.raises(ValueError):
        propose(db, [dict(h, status="falsified", energy_ev=9.8)])
    with pytest.raises(ValueError, match="necessary prediction"):
        propose(db, [hypothesis("wrong", "contact", "mechanism", "met")])
    assert session_store.inspect(db) == original
    evidence = save(tmp_path, "independent.json", {"schema": "sbq123-hypothesis-observation/1",
                    "question_id": "surface", "observable": "path", "value": "unmet"})
    binding = {"kind": "hypothesis_observation", "id": "review", "sha256": evidence["sha256"]}
    with pytest.raises(Blocked, match="independently reviewed"):
        op(db, "link-evidence", binding)
    store = save(tmp_path, "trust.json", {"format": "sbq123-project-trust/1", "project": "fixture",
        "records": [dict(binding, path=evidence["file"], reviewer="independent fixture",
                         reviewed_at="2026-12-05T07:00:00Z", decision="approved")]})
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_STORE", str(tmp_path / store["file"]))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_SHA256", store["sha256"])
    op(db, "link-evidence", binding)
    view = reasoning(db)
    assert view["hypotheses"]["one"]["status"] == "falsified"
    assert view["hypotheses"]["one"]["falsifying_evidence"][0]["sha256"] == evidence["sha256"]
    assert view["decision"]["action"] == "revise_hypotheses"
    (tmp_path / evidence["file"]).write_text("{}")
    assert reasoning(db)["hypotheses"]["one"]["status"] == "unresolved"


def test_production_plan_and_unexecutable_retrieval_request(tmp_path):
    db = setup(tmp_path)
    one, two = [hypothesis("one", "path", "mechanism", "met"),
                hypothesis("two", "path", "mechanism", "unmet")]
    propose(db, [one, two], [
        study("path-plan", ["one", "two"], topic="path", method="transition_state"),
        study("literature", ["one", "two"], topic="path", method="literature_retrieval"),
    ])
    assert reasoning(db)["decision"]["distinguishable_by_proposals"]
    assert not send(db, {"type": "investigate", "id": None})["created"]
    with pytest.raises(Blocked, match="unavailable"):
        send(db, {"type": "investigate", "id": "literature"})
    send(db, {"type": "investigate", "id": "path-plan"})
    state = session.inspect(db)
    assert state["tasks"]["path-plan"]["status"] == "awaiting_approval"
    assert state["reasoning"]["decision"]["action"] == "request_information"
    assert state["reasoning"]["decision"]["recommended_followup"] == "literature"
    assert execution_engine.run(db, 20)[1]["attempts"] == []
    assert "attempts" not in session.inspect(db)["tasks"]["path-plan"]


def test_cycle_and_generic_task_spoof_are_rejected(tmp_path):
    db = setup(tmp_path)
    expected = ["high", "low"]
    with pytest.raises(ValueError, match="cycle"):
        propose(db, geometry_hypotheses(), [
            study("first-check", expected, depends_on=["second-check"]),
            study("second-check", expected, depends_on=["first-check"]),
        ])
    propose(db, geometry_hypotheses(), [study("first-check", expected)])
    with pytest.raises(Blocked, match="Registered investigations"):
        send(db, {"type": "task_plan", "reason": "fake", "tasks": [{"id": "first-check"}]})
    assert not session.inspect(db)["tasks"]
