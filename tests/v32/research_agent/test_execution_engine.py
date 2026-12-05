"""Exercise the Director execution lifecycle, including installed worker processes."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import subprocess
import sys
import threading
import time

import pytest

from sbq123.common.research_agent import execution_engine as engine, session, session_commands, session_store
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.specialist_execution import execute


def save(root, name, item):
    path = root / name
    raw = json.dumps(item).encode()
    path.write_bytes(raw)
    return path, sha256(raw).hexdigest()


@pytest.fixture
def director(tmp_path):
    def observation(name, findings):
        source, digest = save(tmp_path, name + "-source.json", {"private": name})
        return save(tmp_path, name + ".json", {"kind": "scoped_research", "text": name + " text",
                    "findings": findings, "sources": [{"file": source.name, "sha256": digest, "origin": "fixture"}]})

    first, h1 = observation("first", {"scope": "met", "unrelated": "met"})
    second, h2 = observation("second", {"scope": "unmet"})
    manifest = {"kind": "scoped_research", "goal": "Bound the Director engine",
                "question": "Can current evidence guide a local review?", "tasks": {},
                "director_budget": {"parallel_slots": 2, "resource_units": 2},
                "evidence": {"first": {"file": first.name, "sha256": h1},
                             "second": {"file": second.name, "sha256": h2}},
                "planning": {"requirements": {"scope": "Scoped finding", "unrelated": "Unrelated finding"},
                             "dependencies": {}, "batches": [["first"], ["second"]]}}
    path, _ = save(tmp_path, "case.json", manifest)
    db = tmp_path / "session.sqlite"
    session.create(db, path, "test")
    message(db, session.read_request("first"))
    return db


def message(db, payload):
    return session_commands.apply(db, {"op": "message", "args": payload, "reason": "test", "trigger": []})


def task(key, *, dependencies=(), method="review_evidence", role="mechanism_literature",
         evidence=("first",), requirements=(), units=1, inputs=None):
    row = dict(id=key, objective="Review " + key, method=method, role=role, depends_on=list(dependencies),
               evidence=list(evidence), requirements=list(requirements), outputs=["report"],
               priority=1, resource_units=units, reason="Test dispatch", replaces=None)
    if inputs is not None:
        row["inputs"] = inputs
    return row


def propose(db, *rows):
    return message(db, {"type": "task_plan", "reason": "test", "tasks": list(rows)})


def cli(db, action, *args):
    return subprocess.run([sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent", "session", action,
                           "--db", str(db), *args], cwd=db.parent, capture_output=True, text=True, timeout=30)


def last(row):
    return row["attempts"][-1]["result"]


def applied(db, op, **args):
    return session_commands.apply(db, {"op": op, "args": args, "reason": "test", "trigger": []})


def test_installed_dispatch_parallel_dependency_and_production(director):
    propose(director, task("a", inputs={"focus": ["scope"]}), task("b", inputs={"focus": ["scope"]}),
            task("c", dependencies=("a", "b"), units=2),
            task("prod", method="calculate_atomistic", role="atomistic_strategy"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: cli(director, "run", "--timeout-seconds", "20"), range(2)))
    assert all(result.returncode == 0 for result in responses), [(r.stdout, r.stderr) for r in responses]
    view = session.inspect(director)
    a, b, c, prod = [view["tasks"][key] for key in ("a", "b", "c", "prod")]
    assert prod["status"] == "awaiting_approval" and "attempts" not in prod
    assert {last(row)["specialist_id"] for row in (a, b, c)} == {"mechanism_literature"}
    assert all(row["phase"] == "completed" and len(row["attempts"]) == 1 for row in (a, b, c))
    assert a["attempts"][0]["revision"] == b["attempts"][0]["revision"]
    assert set(last(c)["dependencies"]) == {"a", "b"}
    assert last(a)["data"]["assessments"].keys() == {"scope"}
    assert last(a)["output_validation_status"] == "OUTPUT_VALIDATION_SUCCESS"
    assert last(a)["scientific_validation_status"] == "NOT_EVALUATED"
    assert last(a)["worker_window"]["end_epoch"] <= last(c)["worker_window"]["start_epoch"]
    assert last(b)["worker_window"]["end_epoch"] <= last(c)["worker_window"]["start_epoch"]
    assert engine.run(director, 10)[1]["attempts"] == []


def test_real_parallel_process_overlap(director, monkeypatch):
    propose(director, task("first"), task("second"), task("last", dependencies=("first", "second")))
    popen = subprocess.Popen
    control = (
        "import json,sys,time; "
        "from sbq123.common.research_agent.specialist_execution import execute; "
        "packet=json.load(sys.stdin); start=time.time(); time.sleep(0.65); "
        "result=execute(packet); result['worker_window']={'start_epoch':start,'end_epoch':time.time()}; "
        "json.dump(result,sys.stdout)"
    )

    def install_control(command, **kwargs):
        return popen([sys.executable, "-I", "-B", "-c", control], **kwargs)

    monkeypatch.setattr(engine.subprocess, "Popen", install_control)
    engine.run(director, 15)
    rows = session.inspect(director)["tasks"]
    intervals = [last(rows[key])["worker_window"] for key in ("first", "second")]
    assert max(window["start_epoch"] for window in intervals) < min(window["end_epoch"] for window in intervals)
    assert max(window["end_epoch"] for window in intervals) <= last(rows["last"])["worker_window"]["start_epoch"]


def test_role_mismatch_selected_sources_and_production_rejection(director):
    with pytest.raises(ValueError, match="incompatible"):
        propose(director, task("bad", role="atomistic_strategy"))
    propose(director, task("forbidden", inputs={"source": {"evidence": "second", "artifact": 1}}),
            task("production", method="calculate_atomistic", role="atomistic_strategy"))
    with pytest.raises(Blocked, match="authorization"):
        applied(director, "transition", task="production", to="running", calculation_id=None)
    state, outcome = engine.run(director, 10)
    assert outcome["dispatch_rejections"]["forbidden"]["category"] == "authorization_rejection"
    assert outcome["schedule"]["authorization_pending"] == ["production"]
    assert all("attempts" not in row for row in state["tasks"].values())


def test_retry_is_bounded_and_failure_isolated(director, monkeypatch):
    propose(director, task("flaky"), task("permanent"), task("after", dependencies=("flaky",)),
            task("blocked", dependencies=("permanent",)))
    counts = {}

    def run(packet, deadline, cancelled):
        key = packet["binding"]["task_id"]
        counts[key] = counts.get(key, 0) + 1
        if key == "permanent" or (key == "flaky" and counts[key] == 1):
            return None, "transient_tool_failure", "controlled worker exit"
        return execute(packet), None, None

    monkeypatch.setattr(engine, "run_worker", run)
    engine.run(director, 10)
    rows = session.inspect(director)["tasks"]
    assert counts == {"flaky": 2, "permanent": 2, "after": 1}
    assert last(rows["permanent"])["failure"]["action"] == "revise_task"
    assert rows["blocked"]["status"] == "blocked"
    assert rows["after"]["phase"] == "completed"
    history = rows["flaky"]["attempts"]
    assert history[0]["result"]["failure"]["action"] == "retry"
    assert history[0]["input_fingerprint"] == history[1]["input_fingerprint"]
    assert history[0]["execution_id"] != history[1]["execution_id"]


def test_forged_or_incomplete_specialist_output_never_completes(director, monkeypatch):
    propose(director, task("forged", inputs={}), task("incomplete"), task("downstream", dependencies=("forged",)))

    def run(packet, deadline, cancelled):
        result = execute(packet)
        if packet["binding"]["task_id"] == "forged":
            result["binding"] = dict(result["binding"], execution_id="other")
        else:
            del result["data"]["assessments"]
        return result, None, None

    monkeypatch.setattr(engine, "run_worker", run)
    engine.run(director, 10)
    rows = session.inspect(director)["tasks"]
    for key in ("forged", "incomplete"):
        assert rows[key]["phase"] == "failed"
        assert last(rows[key])["failure"]["category"] == "invalid_output"
        assert last(rows[key])["execution_status"] == "EXECUTION_SUCCESS"
        assert last(rows[key])["output_validation_status"] == "OUTPUT_VALIDATION_FAILED"
    assert rows["downstream"]["status"] == "blocked"
    with pytest.raises(Blocked, match="Director execution lifecycle"):
        applied(director, "reconcile", task="forged", observation={})


def test_invalid_evidence_rejects_dispatch_without_worker(director, monkeypatch):
    propose(director, task("review"), task("child", dependencies=("review",)))
    (director.parent / "first-source.json").write_text("changed")
    monkeypatch.setattr(engine, "run_worker", lambda *_: pytest.fail("stale evidence was dispatched"))
    rejected = engine.run(director, 10)[1]["dispatch_rejections"]["review"]
    assert rejected["category"] == "missing_evidence"
    assert session.inspect(director)["tasks"]["child"]["status"] == "blocked"
    generation = session_store.inspect(director)["generation"]
    engine.run(director, 10)
    assert session_store.inspect(director)["generation"] == generation


def test_evidence_change_during_work_and_conflicting_findings(director, monkeypatch):
    propose(director, task("review", requirements=("scope",)), task("child", dependencies=("review",)))
    ran = False

    def run(packet, deadline, cancelled):
        nonlocal ran
        if not ran:
            ran = True
            message(director, session.read_request("second"))
        return execute(packet), None, None

    monkeypatch.setattr(engine, "run_worker", run)
    engine.run(director, 10)
    rows = session.inspect(director)["tasks"]
    assert last(rows["review"])["failure"]["category"] == "missing_evidence"
    assert last(rows["review"])["output_validation_status"] == "OUTPUT_VALIDATION_SUCCESS"
    assert rows["child"]["status"] == "blocked"
    propose(director, task("conflict", evidence=("first", "second"), inputs={"focus": ["scope"]}))
    engine.run(director, 10)
    result = last(session.inspect(director)["tasks"]["conflict"])
    assert result["failure"]["category"] == "conflicting_results"
    assert result["data"]["assessments"]["scope"]["status"] == "conflict"


def test_accepted_handoff_tampering_blocks_dispatch(director, monkeypatch):
    propose(director, task("review", requirements=("scope",)))
    monkeypatch.setattr(engine, "run_worker", lambda packet, *_: (execute(packet), None, None))
    engine.run(director, 10)
    propose(director, task("child", dependencies=("review",)))

    def corrupt(state):
        last(state["tasks"]["review"])["data"]["observations"] = ["fake"]

    session_store.update(director, corrupt)
    view = session.inspect(director)
    assert "no longer match" in view["tasks"]["review"]["output_issue"]
    assert view["tasks"]["child"]["invalidated_dependencies"] == ["review"]
    assert engine.run(director, 10)[1]["attempts"] == []


def test_expired_attempt_recover_and_stale_result_fence(director, monkeypatch):
    propose(director, task("recover"), task("after", dependencies=("recover",)))
    _, (claimed, _) = session_store.update(director, lambda state: engine.claim(state, -4, 1, set()))
    old, deadline = claimed[0]
    resumed = cli(director, "resume")
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    attempt = json.loads(resumed.stdout)["result"]["recovered_attempts"][0]
    assert attempt["failure"]["category"] == "interrupted"
    captured = []

    def run(packet, until, cancelled):
        if cancelled():
            captured.append(packet["binding"]["execution_id"])
        return execute(packet), None, None

    monkeypatch.setattr(engine, "run_worker", run)
    assert engine.finish_worker(director, old, deadline) is None
    assert captured == [old["binding"]["execution_id"]]
    engine.run(director, 10)
    rows = session.inspect(director)["tasks"]
    assert rows["after"]["phase"] == "completed"
    assert len(rows["recover"]["attempts"]) == 2
    assert rows["recover"]["attempts"][0]["result"]["evidence"]


def test_cancellation_records_owner_request_and_releases_slot(director, monkeypatch):
    propose(director, task("running"), task("pending", dependencies=("running",)))
    launched = threading.Event()

    def run(packet, deadline, cancelled):
        launched.set()
        while not cancelled() and time.time() < deadline:
            time.sleep(0.025)
        return execute(packet), None, None

    monkeypatch.setattr(engine, "run_worker", run)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(engine.run, director, 12)
        assert launched.wait(5)
        assert cli(director, "pause").returncode == 0
        cancelled = cli(director, "cancel", "--task", "running")
        assert cancelled.returncode == 0, cancelled.stdout + cancelled.stderr
        assert json.loads(cancelled.stdout)["result"]["status"] == "cancellation_requested"
        result.result(timeout=15)
    rows = session.inspect(director)["tasks"]
    assert rows["running"]["phase"] == "cancelled" and last(rows["running"])["failure"]["category"] == "cancelled"
    assert rows["pending"]["status"] == "blocked"
    assert cli(director, "cancel", "--task", "pending").returncode == 0


def test_real_process_timeout_reaps_worker(director, monkeypatch):
    propose(director, task("slow"), task("after", dependencies=("slow",)))
    real_popen = subprocess.Popen
    processes = []

    def sleep_worker(command, **kwargs):
        child = real_popen([sys.executable, "-I", "-c", "import time; time.sleep(20)"], **kwargs)
        processes.append(child)
        return child

    monkeypatch.setattr(engine.subprocess, "Popen", sleep_worker)
    engine.run(director, 1)
    rows = session.inspect(director)["tasks"]
    assert rows["after"]["status"] == "blocked"
    assert len(processes) == 1 and processes[0].poll() is not None
    assert last(rows["slow"])["failure"]["category"] == "timeout"


def test_resource_budget_starts_serial_workers(director, monkeypatch):
    propose(director, task("heavy", units=2), task("light"))
    started = []

    def run(packet, deadline, cancelled):
        running = [key for key, row in session_store.inspect(director)["tasks"].items()
                   if row["phase"] == "running"]
        started.append(running)
        return execute(packet), None, None

    monkeypatch.setattr(engine, "run_worker", run)
    engine.run(director, 10)
    assert started == [["heavy"], ["light"]]
