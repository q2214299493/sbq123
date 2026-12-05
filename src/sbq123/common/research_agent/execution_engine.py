"""Run local Specialist work through the existing Director DAG and session checkpoint."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryFile
import time
from uuid import uuid4

from sbq123.common.artifacts.artifact_io import canonical_json, sha256_json
from . import director_plan, reasoning, session, session_store, session_tasks, specialist_execution as specialist
from .contracts import Blocked, decode, identifier

AUTHORITY = "director_specialist"
MAX_ATTEMPTS = 2
POLL = 0.1
LEASE_GRACE = 2


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def active_attempt(task):
    attempts = task.get("attempts")
    if task["phase"] == "running" and attempts and attempts[-1]["finished_at"] is None:
        return attempts[-1]
    return None


def result_of(task):
    attempts = task.get("attempts")
    return attempts[-1]["result"] if attempts else None


def input_stamp(state, key):
    task = state["tasks"][key]
    refs = session.task_evidence(state, key)
    options = task["director"]
    scope = set(task["requirements"]) | set(options.get("inputs", {}).get("focus", []))
    if "investigation" in options:
        scope.add(options["investigation"]["observable"])
    return {
        "task_fingerprint": task["fingerprint"],
        "inputs": task["director"].get("inputs", {}),
        "requirements": {name: state["assessed"].get(name) for name in scope},
        "evidence": {ref: state["evidence"][ref] for ref in refs},
        "dependencies": {dep: state["tasks"][dep].get("validated_outputs") for dep in task["depends_on"]},
    }


def output_artifacts(key, execution_id, outputs, kind, data):
    digest = sha256_json(data)
    artifacts = {}
    for output in outputs:
        identity = dict(task_id=key, execution_id=execution_id, output=output, kind=kind, data_sha256=digest)
        artifacts[output] = dict(identity, sha256=sha256_json(identity))
    return artifacts


def verify_output(state, key):
    task = state["tasks"][key]
    attempt = task["attempts"][-1]
    result = result_of(task)
    if (not isinstance(result, dict) or result.get("output_validation_status") != "OUTPUT_VALIDATION_SUCCESS"
            or result.get("failure") is not None or result.get("execution_status") != "EXECUTION_SUCCESS"
            or result.get("task_id") != key or result.get("specialist_id") != task["director"]["role"]
            or result.get("kind") != specialist.CAPABILITIES[task["identity"]["method"]]
            or result.get("execution_id") != attempt["execution_id"]
            or result.get("input_fingerprint") != attempt["input_fingerprint"]
            or not isinstance(result.get("data"), dict)
            or task["validated_outputs"] != {"authority": AUTHORITY, "sha256": sha256_json(result)}
            or attempt["stamp_sha256"] != sha256_json(input_stamp(state, key))):
        raise Blocked("Specialist output or its scoped inputs no longer match the accepted result")
    artifacts = output_artifacts(key, attempt["execution_id"], task["director"]["outputs"],
                                 result["kind"], result["data"])
    if result.get("artifacts") != artifacts:
        raise Blocked("Specialist artifact binding no longer matches the accepted result")


def build_context(state, case, key, execution_id):
    task = state["tasks"][key]
    method = task["identity"]["method"]
    role, production = director_plan.METHODS[method]
    if production:
        raise specialist.SpecialistFailure("authorization_rejection", "Production requires the owning module's gate")
    if method not in specialist.CAPABILITIES or task["director"]["role"] != role:
        raise specialist.SpecialistFailure("invalid_input", "Specialist capability does not match the Director task")
    investigation = task["director"].get("investigation")
    if investigation and reasoning.targets_retired(investigation["hypotheses"], reasoning.retired_hypotheses(state)):
        raise Blocked("All targeted hypotheses were superseded")
    session.verify_director_prerequisites(state, case, key)
    stamp = input_stamp(state, key)
    inputs = task["director"].get("inputs", {})
    observations = {ref: session.verify_ref(state, case, ref) for ref in stamp["evidence"]}
    source, source_hashes = specialist.selected_source(case, observations, method, inputs)
    scope = set(task["requirements"]) | set(inputs.get("focus", []))
    summary = []
    if method in ("review_evidence", "compare_mechanisms"):
        summary = [{"id": ref, "sha256": obs["sha256"],
                    "findings": {k: v for k, v in obs.get("findings", {}).items() if k in scope}}
                   for ref, obs in observations.items()]
    dependencies = {}
    for dependency in task["depends_on"]:
        upstream = state["tasks"][dependency]
        result = result_of(upstream)
        if not result:
            raise specialist.SpecialistFailure("missing_evidence", "Dependency needs a validated Specialist handoff: " + dependency)
        dependencies[dependency] = {
            "execution_id": result["execution_id"], "kind": result["kind"],
            "sha256": upstream["validated_outputs"]["sha256"],
            "data": {"structure_sha256": result["data"]["structure_sha256"]} if result["kind"] == "geometry_review" else {},
        }
    packet = dict(method=method, specialist_id=role, objective=task["identity"]["objective"],
                  conditions=task["identity"]["conditions"], inputs=inputs, outputs=task["director"]["outputs"],
                  evidence=stamp["evidence"], source=source, source_hashes=source_hashes,
                  observations=summary, dependencies=dependencies)
    if investigation:
        packet["investigation"] = investigation
    fingerprint = sha256_json(packet)
    packet["binding"] = dict(session_id=state["session_id"], task_id=key, execution_id=execution_id,
                             input_fingerprint=fingerprint)
    if len(canonical_json(packet)) > specialist.MAX_MESSAGE:
        raise specialist.SpecialistFailure("resource_exhaustion", "Specialist context exceeds its byte budget")
    return packet, sha256_json(stamp)


def rejected(state, key, execution_id, category, reason):
    task = state["tasks"][key]
    dispatch = dict(execution_id=execution_id, timestamp=timestamp(), category=category, reason=str(reason)[:1500],
                    action=specialist.FAILURES[category], plan_version=state["plan_version"])
    failures = task.setdefault("dispatch_rejections", [])
    if failures and all(failures[-1][name] == dispatch[name] for name in ("category", "reason", "plan_version")):
        return failures[-1]
    failures.append(dispatch)
    state["checkpoints"].append({"action": "specialist_dispatch_rejected", "task": key, **dispatch})
    return dispatch


def claim(state, seconds, capacity, excluded):
    if state["status"] != "active":
        return [], {}
    if not state.get("director_budget"):
        raise Blocked("Execution requires a Director session")
    case = session.checked_case(state)
    before = session.rows(state, session.director_output_issues(state))
    # Omit rejected candidates while allowing independent lower-priority work to consume the budget.
    available_rows = {key: row for key, row in before.items() if key not in excluded}
    selected = director_plan.schedule(available_rows, state["director_budget"])["parallel_now"][:capacity]
    claimed, failures = [], {}
    for key in selected:
        task = state["tasks"][key]
        execution_id = str(uuid4())
        try:
            packet, stamp = build_context(state, case, key, execution_id)
        except specialist.SpecialistFailure as exc:
            failures[key] = rejected(state, key, execution_id, exc.category, exc)
            continue
        except (Blocked, OSError) as exc:
            failures[key] = rejected(state, key, execution_id, "missing_evidence", exc)
            continue
        except (ValueError, TypeError, KeyError) as exc:
            failures[key] = rejected(state, key, execution_id, "invalid_input", exc)
            continue
        attempts = task.setdefault("attempts", [])
        fingerprint = packet["binding"]["input_fingerprint"]
        if attempts and attempts[-1]["input_fingerprint"] != fingerprint:
            failures[key] = rejected(state, key, execution_id, "invalid_input",
                                     "Inputs changed after the earlier attempt; propose replacement work")
            continue
        if task["phase"] != "ready":
            session_tasks.transition(state["tasks"], key, "ready", None)
        session_tasks.transition(state["tasks"], key, "running", None)
        attempt = dict(execution_id=execution_id, input_fingerprint=fingerprint, stamp_sha256=stamp,
                       started_at=timestamp(), deadline=time.time() + seconds, finished_at=None,
                       specialist_id=packet["specialist_id"], cancel_requested_at=None, result=None,
                       evidence=packet["evidence"], source_hashes=packet["source_hashes"],
                       dependencies={dep: item["sha256"] for dep, item in packet["dependencies"].items()},
                       revision={"case_sha256": case.digest, "plan_version": state["plan_version"],
                                 "generation": state["generation"]})
        attempts.append(attempt)
        claimed.append((packet, attempt["deadline"]))
    if claimed:
        session.revision(state, before, "Dispatch scoped Specialist tasks", {},
                         {"execution_ids": [packet["binding"]["execution_id"] for packet, _ in claimed]})
        state["checkpoints"].append({"action": "specialist_dispatch", "tasks": [
            packet["binding"] for packet, _ in claimed], "plan_version": state["plan_version"]})
    return claimed, failures


def complete(state, key, attempt, packet=None, response=None, category=None, reason=None):
    task = state["tasks"][key]
    before = session.rows(state)
    output_status = "NOT_EVALUATED"
    data = worker_window = None
    kind = specialist.CAPABILITIES[task["identity"]["method"]]
    if attempt["cancel_requested_at"] is not None:
        category, reason = "cancelled", "Cancellation requested for this local Specialist attempt"
    elif category == "invalid_output":
        output_status = "OUTPUT_VALIDATION_FAILED"
    elif category is None:
        try:
            category, reason, data = specialist.validate(packet, response)
        except (ValueError, TypeError, AttributeError, KeyError, specialist.SpecialistFailure) as exc:
            category, reason = "invalid_output", str(exc)
            output_status = "OUTPUT_VALIDATION_FAILED"
        else:
            worker_window = response.get("worker_window")
            if data is not None:
                output_status = "OUTPUT_VALIDATION_SUCCESS"
        if category is None:
            try:
                session.verify_director_prerequisites(state, session.checked_case(state), key)
                if sha256_json(input_stamp(state, key)) != attempt["stamp_sha256"]:
                    raise Blocked("Evidence or prerequisite outputs changed during Specialist execution")
            except (Blocked, OSError, ValueError) as exc:
                category, reason = "missing_evidence", str(exc)
    # Bind every declared output ID to the typed, inline result artifact.
    artifacts = (output_artifacts(key, attempt["execution_id"], task["director"]["outputs"], kind, data)
                 if data is not None else {})
    retry = category in {"transient_tool_failure", "interrupted"} and len(task["attempts"]) < MAX_ATTEMPTS
    action = "revise_task" if category and specialist.FAILURES[category] == "retry" and not retry else (
        specialist.FAILURES[category] if category else None)
    finished_at = timestamp()
    failure = dict(category=category, reason=reason, action=action) if category else None
    evidence = attempt["evidence"]
    scientific_status = "REJECTED" if category == "scientific_rejection" else "NOT_EVALUATED"
    uncertainty = ["Local review scope only. Scientific acceptance remains with the owning module."]
    if data is not None and kind == "geometry_review":
        uncertainty.extend(data["dimensions"]["scientific_uncertainty"])
    if data is not None and kind == "kinetic_readiness":
        uncertainty.extend(data["unresolved_fields"])
    result = dict(schema="sbq123-specialist-result/1", task_id=key, execution_id=attempt["execution_id"],
                  specialist_id=attempt["specialist_id"], input_fingerprint=attempt["input_fingerprint"],
                  revision=attempt["revision"], started_at=attempt["started_at"], timestamp=finished_at,
                  evidence=evidence, source_hashes=attempt["source_hashes"], dependencies=attempt["dependencies"],
                  artifacts=artifacts, kind=kind, data=data,
                  worker_window=worker_window,
                  execution_status="EXECUTION_SUCCESS" if response is not None else "EXECUTION_FAILED",
                  output_validation_status=output_status,
                  scientific_validation_status="SCIENTIFIC_VALIDATION_REJECTED" if scientific_status == "REJECTED"
                  else "NOT_EVALUATED", scientific_status=scientific_status, uncertainty=uncertainty, failure=failure)
    attempt.update(finished_at=finished_at, result=result)
    phase = "completed" if category is None else ("cancelled" if category == "cancelled" else "failed")
    observation = {"authority": AUTHORITY, "source_id": attempt["execution_id"], "sha256": sha256_json(result),
                   "status": {"completed": "finished", "failed": "failed", "cancelled": "cancelled"}[phase]}
    session_tasks.close_specialist_attempt(state["tasks"], key, phase, observation, retry)
    if phase == "completed":
        task.pop("failure_reason", None)
        task["validated_outputs"] = {"authority": AUTHORITY, "sha256": observation["sha256"]}
    else:
        task["failure_reason"] = reason
    session.revision(state, before, "Record Specialist attempt: " + (category or "validated output"), evidence,
                     {"execution_id": attempt["execution_id"], "result_sha256": observation["sha256"]})
    state["checkpoints"].append({"action": "specialist_result", "task": key, "execution_id": attempt["execution_id"],
                                 "sha256": observation["sha256"], "phase": phase, "plan_version": state["plan_version"]})
    if "investigation" in task["director"]:
        session.research_snapshot(state, record=True, reason="Reassess validated Specialist attempt")
    return {"task": key, "execution_id": attempt["execution_id"], "phase": task["phase"], "failure": failure}


def recover(state):
    outcomes = []
    now = time.time()
    for key, task in state["tasks"].items():
        attempt = active_attempt(task)
        if attempt and now >= attempt["deadline"] + LEASE_GRACE:
            outcomes.append(complete(state, key, attempt, category="interrupted",
                                     reason="Execution lease expired without a committed result"))
    return outcomes


def run_worker(packet, deadline, cancelled):
    flags = ["-I"] if sys.flags.isolated else (["-P"] if sys.flags.safe_path else [])
    command = [sys.executable, *flags, "-B", "-m", specialist.__name__, str(deadline)]
    allowed_environment = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE"}
    if not sys.flags.isolated:
        allowed_environment.add("PYTHONPATH")
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed_environment}
    env["ASE_CONFIG_PATH"] = os.devnull  # ASE can locate the home directory without loading its private configuration.
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[name] = "1"
    if cancelled():
        return None, "cancelled", "Cancelled before worker launch"
    if time.time() >= deadline:
        return None, "timeout", "Execution deadline expired before worker launch"
    try:
        with TemporaryFile() as input_file, TemporaryFile() as output_file:
            input_file.write(canonical_json(packet))
            input_file.seek(0)
            with subprocess.Popen(command, stdin=input_file, stdout=output_file, stderr=subprocess.DEVNULL, env=env) as worker:
                category, reason = wait_worker(worker, deadline, cancelled)
            if category:
                return None, category, reason
            output_file.seek(0)
            output = output_file.read(specialist.MAX_MESSAGE + 1)
            if len(output) > specialist.MAX_MESSAGE:
                return {}, "invalid_output", "Worker result exceeds the output byte budget"
            try:
                response = decode(output)
                return (response, None, None) if isinstance(response, dict) else ({}, "invalid_output", "Expected worker result JSON object")
            except ValueError as exc:
                return {}, "invalid_output", str(exc)[:1500]
    except OSError as exc:
        return None, "transient_tool_failure", str(exc)[:1500]
    except MemoryError:
        return None, "resource_exhaustion", "Worker I/O exceeded available memory"


def wait_worker(worker, deadline, cancelled):
    try:
        while worker.poll() is None:
            if cancelled():
                return "cancelled", "Local worker terminated after cancellation"
            remaining = deadline - time.time()
            if remaining <= 0:
                return "timeout", "Local Specialist exceeded its execution deadline"
            try:
                worker.wait(timeout=min(remaining, POLL))
            except subprocess.TimeoutExpired:
                continue
        if worker.returncode == 124 or time.time() >= deadline:
            return "timeout", "Local Specialist exceeded its execution deadline"
        if worker.returncode:
            return "transient_tool_failure", f"Specialist process exited with code {worker.returncode}"
        return None, None
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait()


def finish_worker(path, packet, deadline):
    binding = packet["binding"]
    key, execution_id = binding["task_id"], binding["execution_id"]

    def owned(state):
        if state["session_id"] != binding["session_id"]:
            return None
        attempt = active_attempt(state["tasks"][key])
        return attempt if attempt and attempt["execution_id"] == execution_id else None

    def cancelled():
        attempt = owned(session_store.inspect(path))
        return attempt is None or attempt["cancel_requested_at"] is not None

    response, category, reason = run_worker(packet, deadline, cancelled)

    def commit(state):
        attempt = owned(state)
        if attempt is None:
            return None
        return complete(state, key, attempt, packet, response, category, reason)

    return session_store.update(path, commit)[1]


def run(path, seconds, expected=None):
    director_plan.integer(seconds, 3600, "Specialist timeout")
    initial, recovered = session_store.update(path, recover, expected)
    if not initial.get("director_budget") or initial["status"] != "active":
        raise Blocked("Execution requires an active Director session")
    path = Path(path).resolve(strict=True)
    slots = initial["director_budget"]["parallel_slots"]
    outcomes, rejected_tasks, pending = list(recovered), {}, set()
    with ThreadPoolExecutor(max_workers=slots) as pool:
        while True:
            capacity = slots - len(pending)
            if capacity:
                required_generation = initial["generation"] if expected is not None else None
                _, (claimed, rejected_now) = session_store.update(
                    path, lambda state: claim(state, seconds, capacity, rejected_tasks), required_generation)
                expected = None
                rejected_tasks.update(rejected_now)
                for packet, deadline in claimed:
                    pending.add(pool.submit(finish_worker, path, packet, deadline))
                if rejected_now:
                    continue
            if not pending:
                break
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            outcomes.extend(outcome for future in done if (outcome := future.result()) is not None)
    state = session_store.inspect(path)
    rows = session.rows(state, session.director_output_issues(state))
    return state, {"attempts": outcomes, "dispatch_rejections": rejected_tasks,
                   "schedule": director_plan.schedule(rows, state["director_budget"])}


def record_cancellation(state, task, before, outcome, reason):
    session.revision(state, before, reason, {})
    state["checkpoints"].append({"action": "cancel-local", "task": outcome["task"], "result": outcome,
                                 "plan_version": state["plan_version"]})
    if "investigation" in task["director"]:
        session.research_snapshot(state, record=True, reason=reason)


def cancel(state, key):
    if not state.get("director_budget"):
        raise Blocked("Cancellation here is for local Director work")
    task = state["tasks"][identifier(key)]
    if "director" not in task:
        raise Blocked("Expected a Director task")
    attempt = active_attempt(task)
    before = session.rows(state)
    if attempt:
        outcome = {"task": key, "execution_id": attempt["execution_id"], "status": "cancellation_requested"}
        if attempt["cancel_requested_at"] is None:
            attempt["cancel_requested_at"] = timestamp()
            record_cancellation(state, task, before, outcome, "Request local Specialist cancellation")
        return outcome
    if task["phase"] == "cancelled":
        return {"task": key, "status": "cancelled"}
    if task["phase"] in session_tasks.TERMINAL or task["phase"] == "running":
        raise Blocked("Task is terminal or running under another execution authority")
    if director_plan.METHODS[task["identity"]["method"]][1]:
        raise Blocked("Production intentions remain under the owning approval workflow")
    session_tasks.transition(state["tasks"], key, "cancelled", None)
    outcome = {"task": key, "status": "cancelled"}
    record_cancellation(state, task, before, outcome, "Cancel pending local Director task")
    return outcome
