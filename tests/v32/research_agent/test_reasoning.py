"""Question-scoped decisions through the actual Research Session and Specialist engine."""
from hashlib import sha256
import json
from contextlib import contextmanager

import pytest

from sbq123.common.artifacts.artifact_io import sha256_json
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


def ranked(view, name):
    return next(row for row in view["ranking"] if row["id"] == name)


def investigate(db, name):
    return send(db, {"type": "investigate", "id": name})["created"]


def test_live_director_prompt_explains_registered_falsification_conditions(tmp_path, monkeypatch):
    db = setup(tmp_path)
    snapshots = []

    @contextmanager
    def channel(settings, deadline, instructions):
        snapshots.append(instructions)
        yield None

    def reply(_, payload):
        observable = payload["reasoning_case"]["observables"]["contact"]
        assert observable["scope"] == "geometry"
        assert 'predictions maps observable IDs to "met" or "unmet"' in snapshots[0]
        assert "array of those prediction IDs in the hypothesis scope" in snapshots[0]
        assert "assumptions and failure_modes are arrays of text strings" in snapshots[0]
        assert "inputs.focus is an array of requirement IDs" in snapshots[0]
        assert "at most 64 ASCII letters, digits" in snapshots[0]
        if not payload["reasoning"]["hypotheses"]:
            proposal = {"type": "hypothesis_review", "reason": "Test the registered contact observable",
                        "hypotheses": geometry_hypotheses(),
                        "investigations": [study("compare-contact", ["high", "low"])]}
        else:
            proposal = {"type": "task_plan", "reason": "Record an independent evidence inventory",
                        "tasks": [{"id": "evidence-inventory", "objective": "Review scoped evidence",
                                   "method": "review_evidence", "role": "mechanism_literature",
                                   "depends_on": [], "evidence": ["initial"], "requirements": [],
                                   "outputs": ["evidence_report"], "priority": 1, "resource_units": 1,
                                   "reason": "Document the current evidence", "replaces": None}]}
        return json.dumps(proposal), {"input_sha256": sha256_json(payload)}

    monkeypatch.setattr(session_commands, "configuration", lambda _: None)
    monkeypatch.setattr(session_commands, "live_session", channel)
    monkeypatch.setattr(session_commands, "live_turn", reply)
    state, result = session_commands.model_step(db, None, 10)
    assert result["decision"]["investigation"] == "compare-contact"
    assert state["checkpoints"][-1]["transport"]["input_sha256"]
    state, result = session_commands.model_step(db, None, 10)
    assert result["created"] == ["evidence-inventory"]
    assert state["checkpoints"][-1]["transport"]["input_sha256"]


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


@pytest.mark.parametrize("scope", ["geometry", "mechanism"])
def test_completed_observation_survives_hypothesis_supersession(tmp_path, scope):
    db = setup(tmp_path, admits_path=False)
    h1 = hypothesis("H1", "contact" if scope == "geometry" else "path", scope, "met")
    h2 = hypothesis("H2", "contact" if scope == "geometry" else "path", scope, "unmet")
    h1["predictions"]["contact"], h2["predictions"]["contact"] = "met", "unmet"
    propose(db, [h1, h2], [
        study("original", ["H1", "H2"]),
        study("unrelated", ["H2"]),
        study("literature", ["H2"], topic=h2["falsification_conditions"][0], method="literature_retrieval"),
    ])
    assert investigate(db, "original") == ["original"]
    assert investigate(db, "unrelated") == ["unrelated"]
    execution_engine.run(db, 20)
    saved = session_store.inspect(db)
    old_view = reasoning(db)
    old_test = ranked(old_view, "original")["test"]
    other_test = ranked(old_view, "unrelated")["test"]
    recorded_checks = [row for row in saved["checkpoints"] if row["action"] == "hypothesis_reassessment"]
    versions = saved["tasks"]["original"]["director"]["investigation"]["hypotheses"]

    h1_v2 = dict(h1, id="H1_v2", replaces="H1")
    propose(db, [h1_v2])
    revised = reasoning(db)
    assert ranked(revised, "original")["test"] == old_test, ranked(revised, "original")["test"]
    assert ranked(revised, "unrelated")["test"] == other_test
    assert revised["hypotheses"]["H1"]["status"] == "superseded"
    assert revised["hypotheses"]["H2"] == old_view["hypotheses"]["H2"]
    relation = "out_of_scope_mismatches" if scope == "mechanism" else "contradicting_evidence"
    assert old_test["observation"] in revised["hypotheses"]["H1_v2"][relation]["contact"]
    current = session_store.inspect(db)
    assert current["tasks"]["original"] == saved["tasks"]["original"]
    current_checks = [row for row in current["checkpoints"] if row["action"] == "hypothesis_reassessment"]
    assert current_checks[:len(recorded_checks)] == recorded_checks
    assert current["tasks"]["original"]["director"]["investigation"]["hypotheses"] == versions
    if scope == "mechanism":
        assert revised["decision"]["recommended_followup"] == "literature"

    propose(db, [], [study("fresh", ["H1_v2", "H2"], depends_on=["original"])])
    assert investigate(db, "fresh") == ["fresh"]
    execution_engine.run(db, 20)
    final = reasoning(db)
    assert ranked(final, "fresh")["test"]["status"] == "TEST_EXECUTED"
    assert ranked(final, "original")["test"] == old_test
    assert ranked(final, "unrelated")["test"] == other_test
    if scope == "mechanism":
        assert final["decision"]["action"] == "request_information"
        assert final["decision"]["recommended_followup"] == "literature"
    else:
        assert final["decision"]["action"] == "review_supported_explanation"

    seed = tmp_path / "seed.xyz"
    original_bytes = seed.read_bytes()
    seed.write_bytes(b"tampered geometry")
    stale = reasoning(db)
    assert ranked(stale, "original")["test"]["status"] == "TEST_STALE"
    assert ranked(stale, "fresh")["test"]["status"] == "TEST_STALE"
    assert stale["observations"]["contact"] == []
    assert stale["decision"]["action"] == "request_current_evidence"
    seed.write_bytes(original_bytes)
    op(db, "resume", {})
    assert ranked(reasoning(db), "original")["test"] == old_test


def test_critique_uses_only_hypothesis_scope(tmp_path):
    db = setup(tmp_path)
    mechanism = hypothesis("mechanism", "path", "mechanism", "met")
    mechanism["predictions"]["contact"] = "met"
    geometry = hypothesis("geometry", "contact", "geometry", "unmet")
    geometry["predictions"]["path"] = "unmet"
    propose(db, [mechanism, geometry], [study("scope-review", ["mechanism", "geometry"])])
    investigate(db, "scope-review")
    execution_engine.run(db, 20)
    view = reasoning(db)
    for target, topic, source in (("mechanism", "contact", "scope-review"), ("geometry", "path", "initial")):
        row = view["hypotheses"][target]
        assert row["status"] == "supported"
        assert row["critique"] == "NO_COUNTEREVIDENCE_FOUND", row["critique"]
        assert not row["falsifying_evidence"] and not any(row["contradicting_evidence"].values())
        assert row["out_of_scope_mismatches"][topic][0]["source"] == source
    assert all(not refs["contradicts"] for refs in view["decision"]["evidence_references"].values())
    send(db, session.read_request("later"))
    row = reasoning(db)["hypotheses"]["mechanism"]
    assert row["status"] == "contested" and row["critique"] == "COUNTEREVIDENCE_FOUND"
    assert row["contradicting_evidence"]["path"][0]["source"] == "later"


def test_executed_nonmeasuring_study_exhausts_discriminating_proposals(tmp_path):
    db = setup(tmp_path, admits_path=False)
    propose(db, [hypothesis("H1", "path", "mechanism", "met"), hypothesis("H2", "path", "mechanism", "unmet")],
            [study("review", ["H1", "H2"], topic="path", method="evidence_review")])
    initial = reasoning(db)
    assert initial["decision"]["distinguishable_by_proposals"]
    assert initial["decision"]["other_investigations"] == ["review"]
    investigate(db, "review")
    execution_engine.run(db, 20)
    final = reasoning(db)
    test = ranked(final, "review")["test"]
    assert test["status"] == "TEST_EXECUTED" and "observation" not in test
    assert all(row["status"] == "unresolved" for row in final["hypotheses"].values())
    assert not final["decision"]["distinguishable_by_proposals"], final["decision"]
    assert final["decision"]["other_investigations"] == []
    assert final["decision"]["reason"] == "The declared tests do not separate the remaining predictions."


def test_queued_cancellation_persists_reassessment_and_allows_replacement(tmp_path):
    db = setup(tmp_path)
    targets = ["high", "low"]
    propose(db, geometry_hypotheses(), [study("queued", targets)])
    investigate(db, "queued")
    before = reasoning(db)
    response = cli(db, "cancel", "--task", "queued")
    assert response.returncode == 0, response.stdout + response.stderr
    after = reasoning(db)
    assert ranked(after, "queued")["test"]["status"] == "TEST_CANCELLED"
    assert after["current_is_recorded"], (before["recorded_version"], after["recorded_version"], after["decision"])
    assert after["recorded_version"] == before["recorded_version"] + 1
    assert not after["decision"]["distinguishable_by_proposals"]
    durable = session_store.inspect(db)
    assert [entry["action"] for entry in durable["checkpoints"][-2:]] == ["cancel-local", "hypothesis_reassessment"]
    assert cli(db, "cancel", "--task", "queued").returncode == 0
    assert cli(db, "cancel", "--task", "unknown").returncode != 0
    assert session_store.inspect(db) == durable

    propose(db, [], [study("replacement", targets, replaces="queued")])
    assert investigate(db, "replacement") == ["replacement"]
    execution_engine.run(db, 20)
    final = reasoning(db)
    assert ranked(final, "queued")["test"]["status"] == "TEST_SUPERSEDED"
    assert ranked(final, "replacement")["test"]["status"] == "TEST_EXECUTED"
    assert final["decision"]["action"] == "review_supported_explanation"


def test_retired_targets_block_unstarted_work_but_keep_mixed_study(tmp_path):
    db = setup(tmp_path)
    propose(db, geometry_hypotheses(), [study("obsolete", ["high"]), study("mixed", ["high", "low"])])
    investigate(db, "obsolete")
    investigate(db, "mixed")
    propose(db, [hypothesis("high-v2", "contact", "geometry", "met", replaces="high")])
    state = session.inspect(db)
    assert state["tasks"]["obsolete"]["phase"] == "proposed"
    assert ranked(state["reasoning"], "obsolete")["test"]["status"] == "TEST_SUPERSEDED"
    assert state["director_plan"]["parallel_now"] == ["mixed"]
    _, result = execution_engine.run(db, 20)
    assert [row["task"] for row in result["attempts"]] == ["mixed"]
    assert not result["dispatch_rejections"]
    assert ranked(reasoning(db), "mixed")["test"]["status"] == "TEST_EXECUTED"


def test_running_study_can_finish_after_all_targets_retire(tmp_path):
    db = setup(tmp_path)
    propose(db, geometry_hypotheses(), [study("claimed", ["high"])])
    investigate(db, "claimed")
    _, (claims, failures) = session_store.update(db, lambda state: execution_engine.claim(state, 25, 1, set()))
    assert not failures and len(claims) == 1
    packet, deadline = claims[0]
    original_targets = packet["investigation"]["hypotheses"]
    propose(db, [hypothesis("high-v2", "contact", "geometry", "met", replaces="high")])
    outcome = execution_engine.finish_worker(db, packet, deadline)
    state = session.inspect(db)
    assert outcome["phase"] == "completed"
    assert state["tasks"]["claimed"]["director"]["investigation"]["hypotheses"] == original_targets
    assert state["reasoning"]["hypotheses"]["high-v2"]["status"] == "falsified"
    assert ranked(state["reasoning"], "claimed")["test"]["status"] == "TEST_EXECUTED"


def test_corrupted_handoff_remains_stale_but_new_measurement_allows_progress(tmp_path):
    db = setup(tmp_path, admits_path=False)
    targets = ["H1", "H2"]
    hypotheses = [dict(hypothesis(name, "path", "mechanism", value), predictions={"path": value, "contact": value})
                  for name, value in zip(targets, ("met", "unmet"), strict=True)]
    propose(db, hypotheses, [
        study("original", targets), study("literature", targets, topic="path", method="literature_retrieval"),
    ])
    investigate(db, "original")
    execution_engine.run(db, 20)
    saved = reasoning(db)
    assert saved["decision"]["recommended_followup"] == "literature"
    session_store.update(db, lambda state: state["tasks"]["original"].pop("validated_outputs"))
    damaged = reasoning(db)
    assert ranked(damaged, "original")["test"]["status"] == "TEST_STALE"
    assert damaged["decision"]["action"] == "request_current_evidence"
    assert not damaged["observations"]["contact"]
    propose(db, [], [study("fresh", targets)])
    assert investigate(db, "fresh") == ["fresh"]
    execution_engine.run(db, 20)
    final = reasoning(db)
    assert ranked(final, "original")["test"]["status"] == "TEST_STALE"
    assert ranked(final, "fresh")["test"]["status"] == "TEST_EXECUTED"
    assert final["decision"]["recommended_followup"] == "literature"
    assert [ref["source"] for ref in final["observations"]["contact"]] == ["fresh"]


def test_blocked_discriminating_studies_do_not_count_as_available(tmp_path):
    db = setup(tmp_path, admits_path=False)
    targets = ["H1", "H2"]
    propose(db, [hypothesis("H1", "path", "mechanism", "met"), hypothesis("H2", "path", "mechanism", "unmet")], [
        dict(study("blocked", targets, topic="path", method="literature_retrieval"), requires=["contact"]),
    ])
    view = reasoning(db)
    assert ranked(view, "blocked")["discriminating_pairs"] == [targets]
    assert not ranked(view, "blocked")["proposal_available"]
    assert not view["decision"]["distinguishable_by_proposals"]
    assert view["decision"]["recommended_followup"] is None


def test_running_cancellation_reassessment_survives_expired_lease(tmp_path):
    db = setup(tmp_path)
    targets = ["high", "low"]
    propose(db, geometry_hypotheses(), [study("running", targets)])
    investigate(db, "running")
    _, (claims, failures) = session_store.update(db, lambda state: execution_engine.claim(state, -4, 1, set()))
    assert len(claims) == 1 and not failures
    execution_id = claims[0][0]["binding"]["execution_id"]
    response = cli(db, "cancel", "--task", "running")
    assert response.returncode == 0, response.stdout + response.stderr
    requested = reasoning(db)
    pending = ranked(requested, "running")["test"]
    assert pending["status"] == "TEST_CANCELLATION_REQUESTED" and pending["execution_id"] == execution_id
    assert requested["current_is_recorded"]
    persisted = session_store.inspect(db)
    assert cli(db, "cancel", "--task", "running").returncode == 0
    assert session_store.inspect(db) == persisted
    resumed = cli(db, "resume")
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    receipt, = json.loads(resumed.stdout)["result"]["recovered_attempts"]
    assert receipt["phase"] == "cancelled" and receipt["execution_id"] == execution_id
    final = reasoning(db)
    assert final["current_is_recorded"] and final["recorded_version"] == requested["recorded_version"] + 1
    assert ranked(final, "running")["test"]["status"] == "TEST_CANCELLED"
    assert not final["observations"]["contact"]


def test_cancellation_records_unavailable_case_without_using_old_evidence(tmp_path):
    db = setup(tmp_path)
    propose(db, geometry_hypotheses(), [study("queued", ["high", "low"])])
    investigate(db, "queued")
    (tmp_path / "case.json").write_text("{}")
    assert cli(db, "cancel", "--task", "queued").returncode == 0
    view = reasoning(db)
    assert view["current_is_recorded"] and view["state"] == "evidence_unavailable"
    assert view["decision"]["action"] == "request_current_evidence"
    assert session.inspect(db)["tasks"]["queued"]["phase"] == "cancelled"
