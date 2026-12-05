"""Planning acceptance through the public Research Director session entry point."""
import hashlib
import json
import subprocess
import sys
from contextlib import contextmanager

import pytest

from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.research_agent import session, session_commands


def store(path, value):
    path.write_text(json.dumps(value) + "\n", encoding="utf8")
    return path


def pin(path):
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def task(key, *, objective=None, method="review_evidence", role="mechanism_literature",
         dependencies=(), evidence=(), requirements=(), priority=2, units=1, replaces=None):
    return dict(id=key, objective=objective or key, method=method, role=role, depends_on=list(dependencies),
                evidence=list(evidence), requirements=list(requirements), outputs=["review"],
                priority=priority, resource_units=units, reason=f"Scope for {key}", replaces=replaces)


@pytest.fixture
def workspace(tmp_path):
    input_dir = tmp_path / "case"
    input_dir.mkdir()
    source = input_dir / "source.txt"
    source.write_text("Manufactured planning test. No scientific observation.", encoding="utf8")
    roles = {"initial": ("unknown", "Unresolved observation"),
             "update": ("met", "Independent support present in this fixture")}
    evidence = {}
    for key, (status, description) in roles.items():
        path = store(input_dir / (key + ".json"), dict(kind="scoped_research", text=description,
                     findings={"observation": status}, sources=[
                         {"file": source.name, "sha256": pin(source)["sha256"], "origin": "fixture"}]))
        evidence[key] = {"file": path.name, "sha256": pin(path)["sha256"]}
    case = dict(kind="scoped_research", goal="Compare two surfaces and mechanisms", question="Which merits review?",
                tasks={}, director_budget={"parallel_slots": 2, "resource_units": 3},
                evidence={"initial": evidence["initial"]}, planning=dict(requirements={"observation": "Calibration"},
                dependencies={}, batches=[["initial"]]))
    old = store(input_dir / "case.json", case)
    case["evidence"]["update"] = evidence["update"]
    case["planning"]["batches"].append(["update"])
    new = store(input_dir / "amended.json", case)
    return tmp_path, old, new


@pytest.fixture
def cli(workspace):
    root, old, _ = workspace
    db = root / "case.db"
    cmd = [sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent", "session"]

    def invoke(action, *args, exit_code=0):
        response = subprocess.run([*cmd, action, "--db", str(db), *map(str, args)],
                                  cwd=root, capture_output=True, text=True, timeout=30)
        assert response.returncode == exit_code, (response.stdout, response.stderr)
        return json.loads(response.stdout)

    invoke("create", "--case", old, "--scope", "read-only planning fixture")
    return invoke


def submit(workspace, cli, *tasks, exit_code=0, expected=None):
    root, _, _ = workspace
    file = store(root / "plan.json", dict(type="task_plan", tasks=list(tasks), reason="Prepare bounded evidence reviews"))
    args = ["--message", file]
    if expected is not None:
        args.extend(["--expected-generation", expected])
    return cli("step", *args, exit_code=exit_code)


def apply(workspace, cli, op, args, exit_code=0, reason="Owner test observation"):
    root, _, _ = workspace
    file = store(root / "command.json", dict(op=op, args=args, reason=reason, trigger=[]))
    return cli("apply", "--input", file, exit_code=exit_code)


def transition(workspace, cli, key, phase, *, exit_code=0, identifier=None):
    return apply(workspace, cli, "transition", dict(task=key, to=phase, calculation_id=identifier), exit_code)


def observation(workspace, key, status):
    root, _, _ = workspace
    return pin(store(root / "observation.json", dict(source_id="owner-receipt", subject=key, status=status)))


def reconcile(workspace, cli, key, status, exit_code=0, **kwargs):
    params = dict(task=key, observation=observation(workspace, key, status), **kwargs)
    return apply(workspace, cli, "reconcile", params, exit_code)


def test_parallel_sequential_resource_and_execution_boundaries(workspace, cli):
    cli("add-evidence", "--id", "initial")
    output = submit(workspace, cli,
                    task("primary", evidence=["initial"], priority=1, units=2),
                    task("alongside", method="review_geometry", role="atomistic_strategy", units=1),
                    task("oversubscribed", priority=3, units=2),
                    task("later", method="review_kinetics", role="kinetics_discovery",
                         dependencies=["primary"], requirements=["observation"]),
                    task("production", method="calculate_atomistic", role="atomistic_strategy",
                         dependencies=["later"]))
    assert output["result"]["parallel_now"] == ["primary", "alongside"]
    assert output["result"]["waiting_for_budget"] == ["oversubscribed"]
    assert output["result"]["status"] == "NEEDS_INPUT"
    assert output["result"]["missing"] == {"later": {"observation": "unknown"}}
    assert output["result"]["authorization_pending"] == ["production"]
    assert cli("inspect")["tasks"]["later"]["blocked_by"] == ["primary"]
    transition(workspace, cli, "production", "running", exit_code=2)
    transition(workspace, cli, "oversubscribed", "running", exit_code=2)
    transition(workspace, cli, "primary", "running", exit_code=2, identifier="unknown-job")
    transition(workspace, cli, "primary", "running")
    transition(workspace, cli, "alongside", "running")
    assert cli("inspect")["director_plan"]["parallel_now"] == []
    result = cli("resume")["result"]
    assert set(result["requires_reconciliation"]) == {"primary", "alongside"}
    transition(workspace, cli, "primary", "running", exit_code=2)
    transition(workspace, cli, "primary", "completed", exit_code=2)


def test_atomic_validation_and_generation(workspace, cli):
    bad = [
        ([task("bad", role="phantom")], "Specialist"),
        ([task("edge", dependencies=["absent"])], "unregistered"),
        ([task("a", dependencies=["b"]), task("b", dependencies=["a"])], "cycle"),
        ([task("a"), task("a")], "Duplicate"),
        ([task("overbudget", units=4)], "resource"),
        ([task("evidence", evidence=["initial"])], "unregistered"),
        ([dict(task("bad"), approved=True)], "Expected fields"),
    ]
    for drafts, message in bad:
        assert message in submit(workspace, cli, *drafts, exit_code=1)["reason"]
        assert not cli("inspect")["tasks"]
    start = cli("inspect")["generation"]
    reply = submit(workspace, cli, task("accepted"), expected=start)
    submit(workspace, cli, task("other"), expected=start, exit_code=2)
    same = submit(workspace, cli, task("accepted"))
    assert same["generation"] == reply["generation"]
    assert same["result"]["created"] == []


def test_recovery_result_validation_failed_retry_and_new_evidence(workspace, cli):
    root, _, amended = workspace
    cli("add-evidence", "--id", "initial")
    submit(workspace, cli, task("review", evidence=["initial"]),
           task("followup", dependencies=["review"], requirements=["observation"]))
    transition(workspace, cli, "review", "running")
    assert cli("resume")["result"]["requires_reconciliation"] == ["review"]
    reconcile(workspace, cli, "review", "unknown")
    transition(workspace, cli, "review", "failed", exit_code=2)
    reconcile(workspace, cli, "review", "failed")
    transition(workspace, cli, "review", "failed")
    assert cli("inspect")["tasks"]["review"]["failure_reason"] == "Owner test observation"
    cli("add-evidence", "--case", amended)
    cli("add-evidence", "--id", "update")
    before = cli("inspect")
    assert before["tasks"]["followup"]["missing_inputs"] == {}
    submit(workspace, cli, task("retry", objective="Use new calibration", evidence=["update"], replaces="review"))
    current = cli("inspect")
    assert current["tasks"]["review"]["phase"] == "superseded"
    assert current["tasks"]["followup"]["depends_on"] == ["retry"]
    assert cli("inspect", "--version", before["plan_version"])["tasks"]["review"]["phase"] == "failed"
    transition(workspace, cli, "retry", "running")
    reconcile(workspace, cli, "retry", "finished", exit_code=2)
    bad_artifact = store(root / "review.json", {"summary": "unchecked"})
    fingerprint = current["tasks"]["retry"]["fingerprint"]

    def output_ref():
        return pin(store(root / "outputs.json", dict(schema="sbq123-director-outputs/1", task="retry",
                          session_id=current["session_id"], fingerprint=fingerprint,
                          outputs={"review": {"file": bad_artifact.name,
                          "sha256": pin(bad_artifact)["sha256"]}})))

    reconcile(workspace, cli, "retry", "finished", exit_code=1, outputs=output_ref())
    valid = dict(kind="sbq123-planning-result/1", task="retry", output="review", summary="Review recorded")
    store(bad_artifact, valid)
    reconcile(workspace, cli, "retry", "finished", outputs=output_ref())
    store(bad_artifact, dict(valid, summary="Altered after independent check"))
    transition(workspace, cli, "retry", "completed", exit_code=2)
    store(bad_artifact, valid)
    transition(workspace, cli, "retry", "completed")
    assert cli("inspect")["tasks"]["followup"]["status"] == "ready"
    store(bad_artifact, dict(valid, summary="Changed after terminal checkpoint"))
    transition(workspace, cli, "followup", "running", exit_code=2)
    store(bad_artifact, valid)
    evidence_packet = root / "case" / "update.json"
    original = evidence_packet.read_bytes()
    evidence_packet.write_bytes(b"changed")
    cli("resume")
    row = cli("inspect")["tasks"]["followup"]
    assert row["status"] == "blocked" and row["invalidated_dependencies"] == ["retry"]
    evidence_packet.write_bytes(original)
    cli("resume")
    assert cli("inspect")["tasks"]["followup"]["status"] == "ready"
    transition(workspace, cli, "followup", "cancelled")
    assert cli("inspect")["tasks"]["followup"]["status"] == "cancelled"


def test_live_turn_uses_same_host_contract_and_filters_source_paths(workspace, monkeypatch):
    root, old, _ = workspace
    db = root / "local.db"
    session.create(db, old, "bounded scope")
    read = dict(op="message", args=session.read_request("initial"), reason="review", trigger=[])
    session_commands.apply(db, read)
    monkeypatch.setattr(session_commands, "configuration", lambda path: "stub")
    reply = dict(type="task_plan", reason="Interpret", tasks=[task("new", evidence=["initial"])])

    @contextmanager
    def fake_model(settings, deadline, instructions):
        assert "Research Director" in instructions
        yield "existing-model-transport-fixture"

    def frame(channel, payload):
        assert channel == "existing-model-transport-fixture"
        assert payload["objective"] == "Compare two surfaces and mechanisms"
        assert payload["findings"][0]["id"] == "initial"
        assert "sources" not in payload["findings"][0]
        return json.dumps(reply), {"input_sha256": sha256_json(payload), "mode": "transport-fixture"}

    monkeypatch.setattr(session_commands, "live_session", fake_model)
    monkeypatch.setattr(session_commands, "live_turn", frame)
    _, outcome = session_commands.model_step(db, "fixture", 10)
    assert outcome["created"] == ["new"]
    assert session.inspect(db)["checkpoints"][-1]["transport"]["mode"] == "transport-fixture"
