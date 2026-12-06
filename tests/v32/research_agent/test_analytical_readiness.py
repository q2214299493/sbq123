"""Validate source-bound analytical output and observable designs through Research Session."""

from hashlib import sha256

import pytest

from sbq123.common.research_agent import execution_engine, session, session_commands, session_store, specialist_execution
from sbq123.common.research_agent.contracts import Blocked
from test_execution_engine import last, propose, selector, source_workspace, task
from test_reasoning import hypothesis, save, send, study


def analytical_fixture(kind):
    raw = b'{"published_measurements":[3.0,2.0]}\n'
    rate = kind == "kinetic_analysis"
    unit = "site^-1 s^-1" if rate else "nm"
    left = dict(label="comparison", value=3.0, unit=unit, basis="same protocol", reference=1,
                standard_uncertainty=0.4)
    right = dict(left, label="reference", value=2.0, standard_uncertainty=0.3)
    comparison = dict(id="contrast", operation="ratio" if rate else "difference", left=left, right=right,
                      correlation=0.5)
    return {"source.json": raw, "analysis.json": {
        "schema": "sbq123-comparison/1", "kind": kind, "context": "Bounded comparison",
        "references": [{"file": "source.json", "sha256": sha256(raw).hexdigest(), "locator": "Table 1"}],
        "comparisons": [comparison], "limitations": ["Local arithmetic on reported entries."]}}


@pytest.mark.parametrize(("method", "role", "kind", "expected"), [
    ("analyze_evidence", "mechanism_literature", "evidence_analysis", 1.0),
    ("analyze_kinetics", "kinetics_discovery", "kinetic_analysis", 1.5),
])
def test_installed_analysis_binding_and_staleness(tmp_path, method, role, kind, expected):
    files = analytical_fixture(kind)
    db = source_workspace(tmp_path, files)
    propose(db, task("measure", method=method, role=role, inputs=selector(2)),
            task("needs-input", method=method, role=role),
            task("production", method="calculate_kinetics", role="kinetics_discovery"))
    execution_engine.run(db, 20)
    view = session.inspect(db)
    rows = view["tasks"]
    result = last(rows["measure"])
    data = result["data"]
    assert result["kind"] == kind
    assert result["output_validation_status"] == "OUTPUT_VALIDATION_SUCCESS"
    assert result["scientific_validation_status"] == "NOT_EVALUATED"
    assert data["analysis_validation_status"] == "VALIDATED_COMPARISON"
    assert data["findings"][0]["value"] == pytest.approx(expected)
    assert data["findings"][0]["uncertainty"]["standard_uncertainty"] > 0
    assert result["source_hashes"]["source.json"] == sha256(files["source.json"]).hexdigest()
    assert rows["needs-input"]["missing_inputs"] == {"specialist_source": "unknown"}
    assert rows["production"]["status"] == "awaiting_approval"
    assert all(not rows[key].get("attempts") for key in ("needs-input", "production"))
    (tmp_path / "source.json").write_bytes(b"changed")
    _, result = session_commands.apply(db, {"op": "resume", "args": {}, "reason": "check evidence", "trigger": []})
    assert "first" in result["evidence_issues"]
    assert session.inspect(db)["tasks"]["measure"]["stale_evidence"] == ["first"]


@pytest.mark.parametrize("issue", ["unit", "basis", "digest", "no-operands", "zero", "range"])
def test_analysis_refuses_unusable_inputs(issue, tmp_path):
    files = analytical_fixture("kinetic_analysis")
    packet = files["analysis.json"]
    row = packet["comparisons"][0]
    if issue == "unit":
        row["right"]["unit"] = "s^-1"
    if issue == "basis":
        row["right"]["basis"] = "different site denominator"
    if issue == "digest":
        packet["references"][0]["sha256"] = "0" * 64
    if issue == "no-operands":
        packet["comparisons"].clear()
    if issue == "zero":
        row["right"]["value"] = 0
    if issue == "range":
        row["correlation"] = 2
    db = source_workspace(tmp_path, files)
    propose(db, task("measure", method="analyze_kinetics", role="kinetics_discovery", inputs=selector(2)))
    _, result = execution_engine.run(db, 20)
    row = session.inspect(db)["tasks"]["measure"]
    if issue == "digest":
        assert result["dispatch_rejections"]["measure"]["category"] == "missing_evidence"
    else:
        assert last(row)["failure"]["category"] in {"invalid_input", "missing_evidence"}
    assert "validated_outputs" not in row


def test_host_rejects_modified_analytical_output(tmp_path, monkeypatch):
    db = source_workspace(tmp_path, analytical_fixture("evidence_analysis"))
    propose(db, task("measure", method="analyze_evidence", inputs=selector(2)))

    def worker(packet, _deadline, _cancelled):
        response = specialist_execution.execute(packet)
        response["data"]["findings"][0]["value"] = 99.0
        return response, None, None

    monkeypatch.setattr(execution_engine, "run_worker", worker)
    execution_engine.run(db, 20)
    row = session.inspect(db)["tasks"]["measure"]
    assert last(row)["output_validation_status"] == "OUTPUT_VALIDATION_FAILED"
    assert "validated_outputs" not in row


def designs_workspace(root):
    initial = save(root, "initial.json", {"kind": "synthetic", "text": "Initial facts", "findings": {}})
    case = save(root, "case.json", {
        "kind": "scoped_research", "goal": "Design comparisons",
        "question": "Which explanation can be distinguished?", "tasks": {},
        "director_budget": {"parallel_slots": 1, "resource_units": 2},
        "evidence": {"initial": initial},
        "planning": {"requirements": {"instrument": "instrument admitted"}, "dependencies": {},
                     "batches": [["initial"]]},
        "reasoning": {"question_id": "test", "observables": {}, "propose_observables": True},
    })
    db = root / "session.sqlite"
    session.create(db, root / case["file"], "test")
    send(db, session.read_request("initial"))
    return db


def design(key):
    return dict(id=key, scope="mechanism", variable="Measured contrast " + key, contrast="matched panel",
                method="Quantitative measurement with a verified response", controls=["blank", "same condition"],
                criterion={"comparison": "at_least", "threshold": 1.0, "unit": "1"})


def test_host_pairwise_scope_and_measurable_design(tmp_path):
    db = designs_workspace(tmp_path)
    left = hypothesis("left", "shared", "mechanism", "met")
    right = hypothesis("right", "shared", "mechanism", "met")
    plans = [study("equal", ["left", "right"], topic="shared", method="experimental_measurement")]
    send(db, dict(type="hypothesis_review", reason="Compare alternatives",
                  observables=[design("shared")], hypotheses=[left, right], investigations=plans))
    view = session.inspect(db)["reasoning"]
    assert view["hypothesis_pairs"][0]["shared"] == {"shared": "met"}
    assert view["hypothesis_pairs"][0]["opposed"] == {}
    assert not view["all_active_pairs_have_a_study"]
    assert not view["decision"]["distinguishable_by_proposals"]
    fresh = [dict(old, id=old["id"] + "-new", replaces=old["id"], predictions={"shared": "met", "contrast": value},
                  falsification_conditions=["contrast"]) for old, value in [(left, "met"), (right, "unmet")]]
    routes = [study("desk", ["left-new", "right-new"], topic="contrast", method="evidence_review"),
              study("measure", ["left-new", "right-new"], topic="contrast", method="experimental_measurement")]
    send(db, dict(type="hypothesis_review", reason="Add a matched observable",
                  observables=[design("contrast")], hypotheses=fresh, investigations=routes))
    view = session.inspect(db)["reasoning"]
    pair, = view["hypothesis_pairs"]
    assert pair["opposed"] == {"contrast": {"left-new": "met", "right-new": "unmet"}}
    assert pair["investigations"] == pair["current_proposals"] == ["measure"]
    assert pair["ready_local"] == pair["matched_observations"] == []
    assert view["all_active_pairs_have_a_study"]


def test_observable_proposals_cannot_replace_authority_or_mutate_identity(tmp_path):
    db = designs_workspace(tmp_path)
    base = {"type": "hypothesis_review", "reason": "Propose test",
            "observables": [design("signal")], "hypotheses": [hypothesis("h", "signal", "mechanism", "met")],
            "investigations": []}
    send(db, base)
    state = session_store.inspect(db)
    for row in (dict(design("signal"), variable="New meaning"), design("instrument")):
        with pytest.raises(Blocked):
            send(db, dict(base, observables=[row]))
        assert session_store.inspect(db) == state
    assert not session.inspect(db)["reasoning"]["observations"]["signal"]
