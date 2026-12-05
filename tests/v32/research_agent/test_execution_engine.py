"""Exercise the Director execution lifecycle, including installed worker processes."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import subprocess
import sys
import threading
import time

import pytest

from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.research_agent import execution_engine as engine, session, session_commands, session_store
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.specialist_execution import MAX_MESSAGE, execute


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
        "from sbq123.common.research_agent.specialist_execution import MAX_MESSAGE, execute; "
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
    release = threading.Event()

    def run(packet, deadline, cancelled):
        launched.set()
        assert release.wait(max(0, deadline - time.time()))
        assert cancelled()
        return execute(packet), None, None

    monkeypatch.setattr(engine, "run_worker", run)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(engine.run, director, 20)
        assert launched.wait(5)
        assert cli(director, "pause").returncode == 0
        cancelled = cli(director, "cancel", "--task", "running")
        assert cancelled.returncode == 0, cancelled.stdout + cancelled.stderr
        assert json.loads(cancelled.stdout)["result"]["status"] == "cancellation_requested"
        requested_state = session_store.inspect(director)
        assert cli(director, "cancel", "--task", "running").returncode == 0
        assert session_store.inspect(director) == requested_state
        release.set()
        result.result(timeout=15)
    persisted = session.inspect(director)
    rows = persisted["tasks"]
    request, = [item for item in persisted["checkpoints"] if item["action"] == "cancel-local"]
    outcome, = [item for item in persisted["checkpoints"] if item["action"] == "specialist_result"]
    assert request["result"]["status"] == "cancellation_requested"
    assert request["result"]["execution_id"] == outcome["execution_id"]
    assert request["task"] == outcome["task"] == "running"
    assert request["plan_version"] < outcome["plan_version"]
    assert outcome["phase"] == "cancelled"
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

def test_pending_cancel_checkpoint_is_durable_and_idempotent(director):
    propose(director, task("pending"))
    before = session_store.inspect(director)
    assert cli(director, "cancel", "--task", "missing").returncode != 0
    assert session_store.inspect(director) == before
    response = cli(director, "cancel", "--task", "pending")
    assert response.returncode == 0, response.stdout + response.stderr
    cancelled = session_store.inspect(director)
    checkpoint = cancelled["checkpoints"][-1]
    assert checkpoint == {"action": "cancel-local", "task": "pending", "plan_version": cancelled["plan_version"],
                          "result": {"task": "pending", "status": "cancelled"}}
    assert len(cancelled["checkpoints"]) == len(before["checkpoints"]) + 1
    assert len(cancelled["history"]) == len(before["history"]) + 1
    assert cli(director, "cancel", "--task", "pending").returncode == 0
    assert session_store.inspect(director) == cancelled


@pytest.mark.parametrize("category", ["invalid_input", "authorization_rejection", "missing_evidence"])
def test_structured_worker_failure_envelope_validates_separately(director, monkeypatch, category):
    propose(director, task("rejected"), task("dependent", dependencies=("rejected",)))
    monkeypatch.setattr(engine, "run_worker", lambda packet, *_: (
        {"binding": packet["binding"], "failure": category, "reason": "Controlled worker domain failure"}, None, None))
    engine.run(director, 15)
    rows = session.inspect(director)["tasks"]
    result = last(rows["rejected"])
    assert rows["rejected"]["phase"] == "failed"
    assert result["execution_status"] == "EXECUTION_SUCCESS"
    assert result["output_validation_status"] == "NOT_EVALUATED"
    assert result["scientific_validation_status"] == "NOT_EVALUATED"
    assert result["failure"]["category"] == category
    assert not result["artifacts"] and "validated_outputs" not in rows["rejected"]
    assert rows["dependent"]["status"] == "blocked"


def test_malformed_worker_stream_is_invalid_output(director, monkeypatch):
    propose(director, task("malformed"))
    popen = subprocess.Popen

    def malformed_worker(command, **kwargs):
        return popen([sys.executable, "-I", "-c", "print('not valid JSON')"], **kwargs)

    monkeypatch.setattr(engine.subprocess, "Popen", malformed_worker)
    engine.run(director, 15)
    row = session.inspect(director)["tasks"]["malformed"]
    result = last(row)
    assert result["execution_status"] == "EXECUTION_SUCCESS"
    assert result["output_validation_status"] == "OUTPUT_VALIDATION_FAILED"
    assert result["failure"]["category"] == "invalid_output"
    assert row["phase"] == "failed" and "validated_outputs" not in row


def source_workspace(root, files):
    refs = []
    for name, data in files.items():
        if isinstance(data, bytes):
            (root / name).write_bytes(data)
            digest = sha256(data).hexdigest()
        else:
            _, digest = save(root, name, data)
        refs.append({"file": name, "sha256": digest, "origin": "local contract fixture"})
    path, digest = save(root, "observation.json", {
        "kind": "scoped_research", "text": "Source-bound local contract fixtures",
        "findings": {"fixture": "met"}, "sources": refs})
    case, _ = save(root, "source-case.json", {
        "kind": "scoped_research", "goal": "Validate source-bound Specialist operations",
        "question": "Does the task preserve its evidence and output contract?", "tasks": {},
        "director_budget": {"parallel_slots": 2, "resource_units": 2},
        "evidence": {"first": {"file": path.name, "sha256": digest}},
        "planning": {"requirements": {"fixture": "Fixture available"},
                     "dependencies": {}, "batches": [["first"]]}})
    db = root / "source.sqlite"
    session.create(db, case, "local contract fixture")
    message(db, session.read_request("first"))
    return db


def selector(index=1):
    return {"source": {"evidence": "first", "artifact": index}}


def geometry_files(separation, extra=None):
    row = {"id": "configuration", "motif": "test geometry", "structure": "seed", "format": "xyz",
           "pbc": [False, False, False], "structure_kind": "test", "representation": "coordinates",
           "support": [1], "adsorbate": [2], "minimum_separation_A": 0.8,
           "questions": ["Unrelaxed geometry test fixture."]}
    sources = {"seed": "structure.xyz"}
    files = {"structure.xyz": f"2\nfixture\nCu 0.0 0.0 0.0\nC 0.0 0.0 {separation}\n".encode()}
    if extra:
        row["evidence"] = []
        for index, (name, raw) in enumerate(extra.items()):
            key = f"receipt{index}"
            sources[key] = name
            row["evidence"].append({"kind": "geometry_hypothesis", "source": key, "note": "Bound receipt"})
            if raw is not None:
                files[name] = raw
    return {"geometry.json": {"schema": "structure-assessment/1", "row": row, "sources": sources}, **files}


def geometry_task(key="geometry"):
    return task(key, method="review_geometry", role="atomistic_strategy", inputs=selector())


def preparation_task(key="prepare", depends_on=("geometry",)):
    return task(key, method="prepare_atomistic", role="atomistic_strategy",
                dependencies=depends_on, inputs={"operation": "adsorption"})


def test_real_geometry_and_preparation_success_and_missing_handoff(tmp_path):
    db = source_workspace(tmp_path, geometry_files(2))
    propose(db, geometry_task(), preparation_task(), preparation_task("missing", depends_on=()))
    engine.run(db, 20)
    rows = session.inspect(db)["tasks"]
    geometry = last(rows["geometry"])
    preparation = last(rows["prepare"])
    assert geometry["data"]["minimum_adsorbate_lattice_A"] == pytest.approx(2)
    assert geometry["data"]["overlap_count"] == 0
    assert rows["geometry"]["phase"] == rows["prepare"]["phase"] == "completed"
    assert preparation["data"]["geometry_inputs"] == {"geometry": geometry["data"]["structure_sha256"]}
    assert preparation["dependencies"] == {"geometry": rows["geometry"]["validated_outputs"]["sha256"]}
    assert preparation["data"]["production_status"] == "AWAITING_APPROVAL"
    missing = last(rows["missing"])
    assert rows["missing"]["phase"] == "failed" and missing["failure"]["category"] == "missing_evidence"
    assert missing["output_validation_status"] == "NOT_EVALUATED"


def test_real_geometry_scientific_rejection_blocks_preparation(tmp_path):
    db = source_workspace(tmp_path, geometry_files(0.3))
    propose(db, geometry_task(), preparation_task())
    engine.run(db, 20)
    rows = session.inspect(db)["tasks"]
    geometry = last(rows["geometry"])
    assert geometry["data"]["overlap_count"] == 1
    assert geometry["failure"]["category"] == "scientific_rejection"
    assert geometry["execution_status"] == "EXECUTION_SUCCESS"
    assert geometry["output_validation_status"] == "OUTPUT_VALIDATION_SUCCESS"
    assert geometry["scientific_validation_status"] == "SCIENTIFIC_VALIDATION_REJECTED"
    assert rows["geometry"]["phase"] == "failed" and "validated_outputs" not in rows["geometry"]
    assert rows["prepare"]["status"] == "blocked" and "attempts" not in rows["prepare"]


@pytest.mark.parametrize("tamper", ["dependency_identity", "artifact_hash"])
def test_preparation_rejects_rebound_geometry_artifact(tmp_path, tamper):
    db = source_workspace(tmp_path, geometry_files(2))
    propose(db, geometry_task())
    engine.run(db, 20)
    propose(db, preparation_task())

    def corrupt(state):
        upstream = state["tasks"]["geometry"]
        result = last(upstream)
        if tamper == "dependency_identity":
            result["task_id"] = "different"
        else:
            result["artifacts"]["report"]["sha256"] = "0" * 64
        digest = sha256_json(result)
        upstream["validated_outputs"]["sha256"] = digest
        upstream["execution"]["sha256"] = digest

    session_store.update(db, corrupt)
    assert engine.run(db, 20)[1]["attempts"] == []
    rows = session.inspect(db)["tasks"]
    assert "no longer match" in rows["geometry"]["output_issue"]
    assert rows["prepare"]["invalidated_dependencies"] == ["geometry"]
    assert rows["prepare"]["status"] == "blocked"


@pytest.mark.parametrize("size", [65536, 74642, 256 * 1024])
def test_selected_source_limit_admits_bounded_base64(tmp_path, monkeypatch, size):
    raw = b"x" * size
    db = source_workspace(tmp_path, geometry_files(2, {"receipt.dat": raw}))
    propose(db, geometry_task())
    worker = engine.run_worker
    packet_sizes = []

    def observe(packet, deadline, cancelled):
        encoded = packet["source"]["sources"]["receipt0"]
        assert len(encoded) == 4 * ((size + 2) // 3)
        packet_sizes.append(len(engine.canonical_json(packet)))
        return worker(packet, deadline, cancelled)

    monkeypatch.setattr(engine, "run_worker", observe)
    engine.run(db, 20)
    assert len(packet_sizes) == 1 and packet_sizes[0] <= MAX_MESSAGE
    row = session.inspect(db)["tasks"]["geometry"]
    assert row["phase"] == "completed" and last(row)["output_validation_status"] == "OUTPUT_VALIDATION_SUCCESS"
    assert last(row)["source_hashes"]["receipt.dat"] == sha256(raw).hexdigest()


@pytest.mark.parametrize(("case", "category", "reason"), [
    ("file", "resource_exhaustion", "256 KiB"),
    ("packet", "resource_exhaustion", "context exceeds"),
    ("hash", "missing_evidence", "changed"),
    ("path", "authorization_rejection", "outside"),
])
def test_selected_source_limits_and_scope_fail_before_dispatch(tmp_path, monkeypatch, case, category, reason):
    extras = {"receipt.dat": b"x"}
    if case == "file":
        extras["receipt.dat"] = b"x" * (256 * 1024 + 1)
    elif case == "packet":
        extras = {f"receipt{i}.dat": b"x" * (256 * 1024) for i in range(3)}
    elif case == "path":
        extras = {"../not-admitted.dat": None}
    db = source_workspace(tmp_path, geometry_files(2, extras))
    propose(db, geometry_task())
    if case == "hash":
        (tmp_path / "receipt.dat").write_bytes(b"changed")
    monkeypatch.setattr(engine, "run_worker", lambda *_: pytest.fail("Rejected source reached a worker"))
    rejection = engine.run(db, 20)[1]["dispatch_rejections"]["geometry"]
    assert rejection["category"] == category and reason in rejection["reason"]
    assert "attempts" not in session.inspect(db)["tasks"]["geometry"]


def kinetic_record(state, kind, value):
    return dict(id=f"{state}-{kind}", state=state, kind=kind, mode="FULL_VALIDATION", value=value,
                validation=dict(validation_status="validated", validated_properties=[kind],
                                validation_method="intake validator fixture", compatibility_status="compatible",
                                limitations=[]), acceptance={"acceptance_status": "pending"})


def kinetic_fixture():
    conditions = [
        ("temperature", {"kelvin": 500}), ("pressure", {"pascal": 1e5}),
        ("standard_state", {"convention": "fixture convention"}),
        ("site_mapping", {"occupancies": [{"species": "A", "site_type": "top", "multiplicity": 1}],
                          "sites_consumed": [], "sites_released": [], "interface_assignment": "test interface",
                          "reaction_classification": "test reaction"}),
        ("forward_rate", {"rate_law": "fixture unimolecular", "value": 3.0, "unit": "s^-1", "conditions": "500 K"}),
    ]
    records = [kinetic_record("reaction", kind, value) for kind, value in conditions]
    for index, state in enumerate(("IS", "TS", "FS")):
        records.extend([
            kinetic_record(state, "structure", {"identity": state, "reference": f"fixture/{state}"}),
            kinetic_record(state, "electronic_energy", {"value_ev": -10.0 + index, "energy_reference": "fixture",
                                                       "structure_identity": state}),
            kinetic_record(state, "corrections", {"zpe_ev": 0.1, "thermal_enthalpy_ev": 0.2,
                "entropy_ev_per_k": 0.0002, "gibbs_correction_ev": 0.1, "temperature_k": 500,
                "standard_state": "fixture convention", "structure_identity": state, "thermal_basis": "fixture harmonic"}),
        ])
    return {"schema_version": 1, "reaction_id": "fixture", "reversible": False, "records": records}


def test_real_kinetics_complete_incomplete_conflict_and_unregistered_selector(tmp_path):
    valid = kinetic_fixture()
    alternate = kinetic_record("reaction", "temperature", {"kelvin": 600})
    alternate["id"] = "alternate-temperature"
    db = source_workspace(tmp_path, {"valid.json": valid, "incomplete.json": dict(valid, records=[]),
         "conflict.json": dict(valid, records=[*valid["records"], alternate])})
    propose(db, *(task(key, method="review_kinetics", role="kinetics_discovery", inputs=selector(index))
                  for index, key in enumerate(("valid", "incomplete", "conflict", "unregistered"), 1)))
    outcome = engine.run(db, 20)[1]
    rows = session.inspect(db)["tasks"]
    assert last(rows["valid"])["data"]["inputs_complete"] is True
    assert last(rows["valid"])["data"]["execution_authorized"] is False
    assert last(rows["incomplete"])["data"]["mkm_status"] == "blocked"
    assert last(rows["incomplete"])["data"]["unresolved_fields"]
    assert rows["valid"]["phase"] == rows["incomplete"]["phase"] == "completed"
    assert rows["conflict"]["phase"] == "failed" and "validated_outputs" not in rows["conflict"]
    assert last(rows["conflict"])["failure"]["category"] == "conflicting_results"
    assert last(rows["conflict"])["data"]["fields"]["reaction.temperature"]["evidence_status"] == "INCOMPATIBLE"
    assert outcome["dispatch_rejections"]["unregistered"]["category"] == "authorization_rejection"


def test_real_retrieval_whitelist_schema_and_evidence_integrity(tmp_path):
    record = {"id": "local-fixture", "source_id": "catalysis-hub", "source_url": "https://catalysis-hub.org/",
              "source_access_verified": True, "title": "Validator fixture", "summary": "No scientific claim",
              "retrieved_at": "2026-12-05T08:00:00Z", "data_types": []}
    invalid = {key: value for key, value in record.items() if key != "summary"}
    db = source_workspace(tmp_path, {"allowed.json": {"records": [record]},
        "invalid.json": {"records": [invalid]}, "unapproved.json": {"records": [dict(record, source_id="unapproved")]}})
    propose(db, *(task(key, inputs=selector(index))
                  for index, key in enumerate(("allowed", "invalid", "unapproved"), 1)))
    engine.run(db, 20)
    rows = session.inspect(db)["tasks"]
    assert rows["allowed"]["phase"] == "completed"
    assert last(rows["allowed"])["data"]["retrieval_record_sha256"] == [sha256_json(record)]
    for key in ("invalid", "unapproved"):
        assert last(rows[key])["failure"]["category"] == "invalid_input"
        assert last(rows[key])["output_validation_status"] == "NOT_EVALUATED"
        assert "validated_outputs" not in rows[key]
    propose(db, task("modified", inputs=selector()))
    (tmp_path / "allowed.json").write_bytes(b"{}")
    assert engine.run(db, 20)[1]["dispatch_rejections"]["modified"]["category"] == "missing_evidence"
