"""Regression controls for Director prerequisite integrity and proposal replay."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import json
import subprocess
import sys

import pytest

from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.research_agent import session_commands
from sbq123.common.research_agent.__main__ import main


def put(path, data):
    path.write_text(json.dumps(data) + "\n", encoding="utf8")
    return path


def pin(path):
    return dict(path=str(path), sha256=sha256(path.read_bytes()).hexdigest())


def task(key, *, depends_on=(), evidence=(), requirements=(), replaces=None,
         method="review_evidence", role="mechanism_literature"):
    return dict(id=key, objective=f"Review {key}", method=method, role=role, depends_on=list(depends_on),
                evidence=list(evidence), requirements=list(requirements), outputs=["result"],
                priority=2, resource_units=1, reason=f"Owner-reviewed scope for {key}", replaces=replaces)


def proposal(*tasks):
    return dict(type="task_plan", reason="Assess scoped evidence and dependencies", tasks=list(tasks))


class DirectorCLI:
    def __init__(self, root, monkeypatch, capsys):
        self.root = root
        self.db = root / "session.db"
        self.command = [sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent", "session"]
        self.set_argv = monkeypatch
        self.capture = capsys
        self.index = 0

    def call(self, action, *args, code=0):
        argv = [*self.command, action, "--db", str(self.db), *map(str, args)]
        self.set_argv.setattr(sys, "argv", argv[4:])
        result = main()
        receipt = json.loads(self.capture.readouterr().out)
        assert result == code, (action, result, receipt)
        return receipt

    def save(self, name, data):
        return put(self.root / name, data)

    def apply(self, op, args, code=0):
        self.index += 1
        doc = self.save(f"command-{self.index}.json", dict(op=op, args=args, reason=f"Test {op}", trigger=[]))
        return self.call("apply", "--input", doc, code=code)

    def step(self, reply, code=0):
        self.index += 1
        return self.call("step", "--message", self.save(f"proposal-{self.index}.json", reply), code=code)

    def phase(self, key, to, code=0, calculation_id=None):
        return self.apply("transition", dict(task=key, to=to, calculation_id=calculation_id), code)

    def result(self, key):
        state = self.call("inspect")
        artifact = self.save(f"{key}.result.json", dict(
            kind="sbq123-planning-result/1", task=key, output="result", summary=f"Verified work for {key}"))
        manifest = self.save(f"{key}.outputs.json", dict(
            schema="sbq123-director-outputs/1", session_id=state["session_id"], task=key,
            fingerprint=state["tasks"][key]["fingerprint"],
            outputs={"result": {"file": artifact.name, "sha256": pin(artifact)["sha256"]}}))
        return artifact, pin(manifest)

    def reconcile(self, key, outputs=None, *, status="finished", code=0):
        report = self.save(f"{key}.{status}.json", dict(source_id=f"{key}-owner", subject=key, status=status))
        args = dict(task=key, observation=pin(report))
        if outputs is not None:
            args["outputs"] = outputs
        return self.apply("reconcile", args, code)

    def complete(self, key):
        self.phase(key, "running")
        artifact, outputs = self.result(key)
        self.reconcile(key, outputs)
        self.phase(key, "completed")
        return artifact


def record(case_dir, key, findings):
    raw = case_dir / (key + ".txt")
    raw.write_text(f"Synthetic source for {key}\n", encoding="utf8")
    item = put(case_dir / (key + ".json"), dict(kind="scoped_research", text=f"Audit control {key}",
              findings=findings, sources=[dict(file=raw.name, sha256=pin(raw)["sha256"], origin="audit-control")]))
    return dict(file=item.name, sha256=pin(item)["sha256"])


@pytest.fixture
def director(tmp_path, monkeypatch, capsys):
    runner = DirectorCLI(tmp_path, monkeypatch, capsys)
    case_dir = tmp_path / "case"
    case_dir.mkdir()
    evidence = dict(support=record(case_dir, "support", {"calibration": "met"}),
                    parent=record(case_dir, "parent", {}))
    case = dict(kind="scoped_research", goal="Check evidence and output integrity", question="Which results survive?",
                tasks={}, director_budget={"parallel_slots": 3, "resource_units": 6}, evidence=evidence,
                planning=dict(requirements={"calibration": "Calibration confirmed"}, dependencies={},
                              batches=[list(evidence)]))
    initial = put(case_dir / "initial.json", case)
    case["evidence"]["opposition"] = record(case_dir, "opposition", {"calibration": "unmet"})
    case["planning"]["batches"].append(["opposition"])
    put(case_dir / "extension.json", case)
    runner.call("create", "--case", initial, "--scope", "Deterministic integrity controls")
    for key in ("support", "parent"):
        runner.call("add-evidence", "--id", key)
    return runner


@pytest.mark.parametrize("change,expected", [
    ("artifact", "Planned output changed: result"),
    ("upstream_evidence", "Source artifact changed: parent.txt"),
    ("own_conflict", "calibration=conflict"),
    ("upstream_conflict", "calibration=conflict"),
])
@pytest.mark.parametrize("stage", ["reconcile", "complete"])
def test_p1_checks_every_prerequisite_at_finish(director, change, expected, stage):
    director.step(proposal(
        task("origin", evidence=["parent"], requirements=["calibration"] if change == "upstream_conflict" else []),
        task("intermediate", depends_on=["origin"]),
        task("consumer", depends_on=["intermediate"], requirements=["calibration"] if change == "own_conflict" else [])))
    origin = director.complete("origin")
    director.complete("intermediate")
    director.phase("consumer", "running")
    _, output = director.result("consumer")
    if stage == "complete":
        director.reconcile("consumer", output)
    if change == "artifact":
        origin.write_text("tampered upstream artifact", encoding="utf8")
    elif change == "upstream_evidence":
        (director.root / "case" / "parent.txt").write_text("changed upstream source", encoding="utf8")
    else:
        director.call("add-evidence", "--case", director.root / "case" / "extension.json")
        director.call("add-evidence", "--id", "opposition")
    before = director.call("inspect")
    if stage == "reconcile":
        rejected = director.reconcile("consumer", output, code=2)
    else:
        rejected = director.phase("consumer", "completed", code=2)
    assert expected in rejected["reason"]
    after = director.call("inspect")
    assert after["generation"] == before["generation"]
    assert after["history"] == before["history"]
    assert after["checkpoints"] == before["checkpoints"]
    assert after["tasks"]["consumer"]["phase"] == "running"
    assert after["tasks"]["consumer"]["execution"] == before["tasks"]["consumer"]["execution"]
    assert after["tasks"]["consumer"].get("validated_outputs") == before["tasks"]["consumer"].get("validated_outputs")


def test_valid_execution_recovers_and_completes(director):
    director.step(proposal(task("source", evidence=["parent"]),
                           task("analysis", depends_on=["source"], requirements=["calibration"])))
    director.complete("source")
    director.phase("analysis", "ready")
    director.phase("analysis", "running")
    out, outputs = director.result("analysis")
    recovered = director.call("resume")
    assert recovered["result"]["requires_reconciliation"] == ["analysis"]
    director.reconcile("analysis", outputs)
    director.phase("analysis", "completed")
    state = director.call("inspect")
    assert state["tasks"]["analysis"]["phase"] == "completed"
    assert state["tasks"]["analysis"]["validated_outputs"] == outputs
    assert state["tasks"]["analysis"]["execution"]["source_id"] == "analysis-owner"
    assert pin(out)["sha256"]


@pytest.mark.parametrize("damage", ["modify", "delete"])
def test_p2_resume_blocks_transitive_ready_and_preserves_valid_history(director, damage):
    director.step(proposal(task("source"), task("derived", depends_on=["source"]),
                           task("consumer", depends_on=["derived"]), task("independent")))
    source = director.complete("source")
    director.complete("derived")
    good = director.call("inspect")
    assert "consumer" in good["director_plan"]["parallel_now"]
    saved = source.read_bytes()
    if damage == "modify":
        source.write_bytes(b"incorrect output")
    else:
        source.unlink()
    resumed = director.call("resume")["result"]
    assert "source" in resumed["execution_issues"], resumed
    message = resumed["execution_issues"]["source"]
    assert ("changed: result" if damage == "modify" else source.name) in message
    current = director.call("inspect")
    assert current["tasks"]["source"]["phase"] == "completed"
    assert current["tasks"]["source"]["validated_outputs"] == good["tasks"]["source"]["validated_outputs"]
    assert current["tasks"]["source"]["execution"] == good["tasks"]["source"]["execution"]
    assert current["tasks"]["consumer"]["status"] == "blocked"
    assert current["tasks"]["consumer"]["invalidated_dependencies"] == ["derived"]
    assert current["director_plan"]["parallel_now"] == ["independent"]
    director.phase("consumer", "ready", code=2)
    director.phase("consumer", "running", code=2)
    source.write_bytes(saved)
    assert director.call("resume")["result"]["execution_issues"] == {}
    director.phase("consumer", "ready")


def test_p2_direct_ready_checks_artifacts_without_resume(director):
    director.step(proposal(task("source"), task("consumer", depends_on=["source"])))
    artifact = director.complete("source")
    artifact.write_bytes(b"modified before READY")
    generation = director.call("inspect")["generation"]
    receipt = director.phase("consumer", "ready", code=2)
    assert "Planned output changed: result" in receipt["reason"]
    current = director.call("inspect")
    assert current["generation"] == generation
    assert "consumer" not in current["director_plan"]["parallel_now"]


@pytest.mark.parametrize("damage", ["modify", "delete"])
def test_p2_offline_requirements_only_pins_every_source(director, damage):
    ref = director.root / "case" / "support.txt"
    accepted = director.step(proposal(task("valid", requirements=["calibration"])))
    assert accepted["result"]["ready"] == ["valid"]
    before = director.call("inspect")
    if damage == "modify":
        ref.write_bytes(b"another would-be observation")
    else:
        ref.unlink()
    rejected = director.step(proposal(task("invalid", requirements=["calibration"])), code=2)
    assert "support.txt" in rejected["reason"]
    after = director.call("inspect")
    assert after["generation"] == before["generation"]
    assert "invalid" not in after["tasks"]
    assert after["checkpoints"] == before["checkpoints"]


def test_p2_live_return_rechecks_requirement_evidence_during_turn(director, monkeypatch):
    path = director.root / "case" / "support.txt"
    proposed = proposal(task("untrusted", requirements=["calibration"]))

    @contextmanager
    def transport(*_):
        yield "bounded local wire fixture"

    def turn(channel, body):
        assert channel == "bounded local wire fixture"
        assert body["assessed"]["calibration"]["status"] == "met"
        path.write_bytes(b"changed after preparing the live prompt")
        return json.dumps(proposed), {"input_sha256": sha256_json(body)}

    monkeypatch.setattr(session_commands, "configuration", lambda _path: {})
    monkeypatch.setattr(session_commands, "live_session", transport)
    monkeypatch.setattr(session_commands, "live_turn", turn)
    before = director.call("inspect")
    receipt = director.call("step", "--model-config", director.root / "wire.json", code=2)
    offline = director.step(proposed, code=2)
    assert receipt["reason"] == offline["reason"] == "Source artifact changed: support.txt"
    assert director.call("inspect")["generation"] == before["generation"]


def test_p2_replacement_replay_keeps_edges_identity_and_history(director):
    child = task("child", depends_on=["previous"])
    director.step(proposal(task("previous"), child))
    replacement = task("replacement", replaces="previous")
    update = proposal(replacement, child)
    director.step(update)
    before = director.call("inspect")
    assert before["tasks"]["previous"]["phase"] == "superseded"
    assert before["tasks"]["child"]["depends_on"] == ["replacement"]
    same = director.step(update)
    assert same["result"]["created"] == []
    assert same["generation"] == before["generation"]
    current_edges = proposal(dict(child, depends_on=["replacement"]), replacement)
    assert director.step(current_edges)["generation"] == before["generation"]
    bad = director.step(proposal(replacement, dict(child, depends_on=[])), code=2)
    assert "replacement identity" in bad["reason"]
    after = director.call("inspect")
    assert after["tasks"] == before["tasks"]
    assert after["history"] == before["history"]
    assert after["checkpoints"] == before["checkpoints"]


def test_generation_conflict_is_atomic_across_installed_cli_processes(director):
    generation = director.call("inspect")["generation"]
    sources = [director.save(f"{key}.json", proposal(task(key))) for key in ("first", "second")]

    def run(path):
        proc = subprocess.run([*director.command, "step", "--db", str(director.db), "--message", str(path),
                               "--expected-generation", str(generation)], capture_output=True, text=True, timeout=30)
        return proc.returncode, json.loads(proc.stdout)

    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(run, sources))
    assert sorted(code for code, _ in receipts) == [0, 2]
    assert any("Stale session generation" in receipt["reason"] for code, receipt in receipts if code == 2)
    state = director.call("inspect")
    assert len(state["tasks"]) == 1
    assert state["generation"] == generation + 1


def test_production_gate_keeps_permission_and_execution_separate(director):
    director.step(proposal(task("production", method="calculate_atomistic", role="atomistic_strategy")))
    director.phase("production", "ready", code=2)
    director.phase("production", "running", code=2, calculation_id="outside-job")
    state = director.call("inspect")
    row = state["tasks"]["production"]
    assert row["status"] == "awaiting_approval" and row["authorization_required"]
    assert row["execution"] is None and row["calculation_id"] is None
    assert "production" not in state["director_plan"]["parallel_now"]


def test_p3_failed_replacement_requires_changed_scientific_identity(director):
    original = task("failed_review")
    director.step(proposal(original, task("calibration_review")))
    director.phase("failed_review", "running")
    director.reconcile("failed_review", status="failed")
    director.phase("failed_review", "failed")
    retry = dict(original, id="retry", replaces="failed_review", depends_on=["calibration_review"])
    before = director.call("inspect")
    rejected = director.step(proposal(retry), code=1)
    assert "Duplicate task" in rejected["reason"]
    assert director.call("inspect")["generation"] == before["generation"]
    retry["evidence"] = ["support"]
    director.step(proposal(retry))
    after = director.call("inspect")
    assert after["tasks"]["failed_review"]["phase"] == "superseded"
    assert after["tasks"]["failed_review"]["failure_reason"] == "Test transition"
    assert after["tasks"]["retry"]["depends_on"] == ["calibration_review"]


def test_p3_host_dependency_override_is_recorded_and_not_undone_by_replay(director):
    original = proposal(task("a"), task("b"), task("child", depends_on=["a"]))
    director.step(original)
    director.apply("dependencies", dict(task="child", depends_on=["b"]))
    before = director.call("inspect")
    assert before["tasks"]["child"]["depends_on"] == ["b"]
    assert before["history"][-1]["reason"] == "Test dependencies"
    assert director.step(original)["generation"] == before["generation"]
    assert director.call("inspect")["tasks"] == before["tasks"]


def test_p3_resource_prompt_covers_approval_pending_tasks(director, monkeypatch):
    draft = task("proposal", method="calculate_atomistic", role="atomistic_strategy")
    draft["resource_units"] = 6

    @contextmanager
    def transport(_config, _deadline, instructions):
        assert "integer resource_units from 1 through budget.resource_units inclusive" in instructions
        assert "including a calculation awaiting approval" in instructions
        yield None

    def turn(_channel, payload):
        assert draft["resource_units"] == payload["budget"]["resource_units"]
        return json.dumps(proposal(draft)), {"input_sha256": sha256_json(payload)}

    monkeypatch.setattr(session_commands, "configuration", lambda _path: {})
    monkeypatch.setattr(session_commands, "live_session", transport)
    monkeypatch.setattr(session_commands, "live_turn", turn)
    receipt = director.call("step", "--model-config", director.root / "wire.json")
    assert receipt["result"]["authorization_pending"] == ["proposal"]
    assert receipt["result"]["parallel_now"] == []
    over_budget = dict(draft, id="excess", resource_units=7)
    blocked = director.step(proposal(over_budget), code=1)
    assert "integer from 1 to 6" in blocked["reason"]
