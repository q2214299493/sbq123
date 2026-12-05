"""Host commands for local sessions; only the message path accepts model output."""
import sqlite3
import time
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_json
from . import director_plan, execution_engine, planning, reasoning, session, session_store
from .contracts import Blocked, decode, fields, identifier, string
from .model_adapter import configuration, live_session, live_turn, prompt
from .planning_contract import ids
from .tools import bounded_bytes


def resume(state, case):
    issues = {}
    for key in state["evidence"]:
        try:
            session.validate_refs(state, case, [key])
        except (OSError, ValueError, Blocked) as exc:
            issues[key] = str(exc)
    state["evidence_issues"] = issues
    output_issues = session.director_output_issues(state)
    if state.get("director_budget"):
        state["output_issues"] = output_issues
    execution_issues, legacy_authorities = dict(output_issues), {}
    for key, task in state["tasks"].items():
        if task.get("attempts"):
            continue  # Durable local attempts are reconciled using their own lease.
        running = task["phase"] == "running"
        if running:
            task["reconciliation_required"] = True
        entry = task["execution"]
        if entry is not None:
            try:
                authority = session.observation_authority(task)
                if running:
                    session.verify_execution(task, key)
                if "authority" not in entry:
                    legacy_authorities[key] = authority
            except (OSError, ValueError, Blocked, sqlite3.Error) as exc:
                execution_issues.setdefault(key, str(exc))
    state["status"] = "active"
    return {"evidence_issues": issues, "execution_issues": execution_issues,
            "legacy_authorities": legacy_authorities, "requires_reconciliation": [
        k for k, t in state["tasks"].items() if t["reconciliation_required"]]}


def dispatch(state, command):
    fields(command, "op", "args", "reason", "trigger")
    op, args = string(command["op"]), command["args"]
    if not isinstance(args, dict):
        raise ValueError("Expected session command arguments")
    reason = string(command["reason"])
    if op == "cancel-local":
        fields(args, "task")
        ids(command["trigger"], ())
        return execution_engine.cancel(state, args["task"])
    if state["status"] == "paused" and op not in ("resume", "pause"):
        raise Blocked("Session is paused")
    case = session.checked_case(state)
    recovered = execution_engine.recover(state) if op == "resume" else []
    before = session.rows(state)
    refs = ids(command["trigger"], state["evidence"])
    session.validate_refs(state, case, refs)
    trigger = {k: state["evidence"][k] for k in refs}
    details = None
    if op == "restore-plan":
        trigger.update(session.restore_plan(state, case, args))
        details = {"restored_from_version": args["version"], "selected_tasks": args["tasks"]}
        result = details
    elif op in ("pause", "resume"):
        fields(args)
        prior_issues = set(state["evidence_issues"])
        result = resume(state, case) if op == "resume" else None
        if result is not None and state.get("director_budget"):
            result["recovered_attempts"] = recovered
        for key in prior_issues.symmetric_difference(state["evidence_issues"]):
            trigger[key] = state["evidence"][key]
        if op == "pause":
            state["status"] = "paused"
    elif op == "link-evidence":
        result = session.link_evidence(state, args)
        trigger[result] = state["evidence"][result]
    elif op == "extend-case":
        fields(args, "path")
        session.extend_case(state, case, args["path"])
        result = state["case"]
    elif op == "message":
        if state.get("director_budget"):
            return session.director_message(state, case, args)
        return session.accept_message(state, case, session.hydrate(state, case), args, reason)
    else:
        keys = mutation_evidence(state, case, op, args)
        trigger.update({k: state["evidence"][k] for k in keys})
        result = session.task_command(state, op, args, case, reason)
        if op in ("reconcile", "transition") and state["tasks"][result]["execution"]:
            trigger["execution_observation"] = state["tasks"][result]["execution"]["sha256"]
    session.revision(state, before, reason, trigger, details)
    session.research_snapshot(state, case, record=True)
    # Repeating an identical task declaration returns its existing ID without another checkpoint.
    if op != "add-task" or result not in before:
        state["checkpoints"].append({"action": op, "reason": reason, "result": result,
                                     "plan_version": state["plan_version"], "trigger": trigger})
    return result


def mutation_evidence(state, case, op, args):
    keys = args.get("evidence", [])
    if op == "transition" and args.get("to") in ("ready", "running", "completed"):
        key = identifier(args.get("task"))
        keys = session.task_evidence(state, key)
        if "director" in state["tasks"][key]:
            return keys  # The shared lifecycle check reads these plus inherited inputs.
        if set(keys).intersection(state.get("evidence_issues", {})):
            raise Blocked("Task source requires reconciliation; restore the evidence and resume")
    session.validate_refs(state, case, ids(keys, state["evidence"]))
    return keys


def apply(path, command, expected=None):
    return session_store.update(path, lambda state: dispatch(state, command), expected)


def model_step(path, config, seconds, expected=None):
    if seconds <= 0:
        raise ValueError("Positive model timeout required")
    start = session_store.inspect(path)
    if expected is not None and start["generation"] != expected:
        raise Blocked("Stale session generation")
    if start["status"] != "active":
        raise Blocked("Session is paused")
    case = session.checked_case(start)
    director = bool(start.get("director_budget"))
    payload = director_payload(start, case) if director else adaptive_payload(start, case)
    instructions = director_plan.INSTRUCTIONS if director else planning.instructions_for(case.kind)
    if case.reasoning is not None:
        instructions += reasoning.INSTRUCTIONS
    deadline = time.monotonic() + seconds
    with live_session(configuration(config), deadline, instructions) as channel:
        raw, binding = live_turn(channel, payload)
    if time.monotonic() >= deadline:
        raise Blocked("Session step deadline exceeded")
    if binding["input_sha256"] != sha256_json(payload):
        raise ValueError("Model input binding mismatch")

    def accept(state):
        if state["session_id"] != start["session_id"]:
            raise Blocked("Session identity changed during model turn")
        current = session.checked_case(state)
        if director:
            return session.director_message(state, current, decode(raw), binding)
        return session.accept_message(state, current, session.hydrate(state, current), decode(raw),
                                      "Supervisor response to verified session evidence", binding)
    return session_store.update(path, accept, start["generation"])


def director_payload(state, case):
    observations = [session.verify_ref(state, case, key) for key in state["read_order"]]
    effective = session.rows(state, session.director_output_issues(state))
    payload = director_plan.review_snapshot(state, case, effective, observations)
    if case.reasoning is not None:
        payload.update(reasoning_contract=reasoning.contract(), reasoning_case=case.reasoning,
                       reasoning=session.research_snapshot(state, case))
    return payload


def adaptive_payload(start, case):
    research = session.hydrate(start, case)
    if research["batch"] >= len(research["batches"]):
        raise Blocked("No pending evidence update")
    payload = prompt(research, case.entries)
    payload["session"] = {"id": start["session_id"], "scope": start["scope"],
                          "tasks": {k: {"status": t["status"], "blocked_by": t["blocked_by"]}
                                    for k, t in session.rows(start).items()},
                          "reviewed_rejections": start["rejections"], "limitations": start["limitations"]}
    return payload


def arguments(commands):
    parser = commands.add_parser("session", help="Persistent local research sessions")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("create", "inspect", "pause", "resume", "add-evidence", "apply", "step", "run", "cancel"):
        entry = sub.add_parser(name)
        entry.add_argument("--db", required=True, type=Path)
        if name not in ("create", "inspect"):
            entry.add_argument("--expected-generation", type=int)
        if name == "create":
            entry.add_argument("--case", required=True, type=Path)
            entry.add_argument("--scope", required=True)
        elif name == "inspect":
            entry.add_argument("--version", type=int)
        elif name == "apply":
            entry.add_argument("--input", required=True, type=Path, help="Host command JSON")
        elif name == "add-evidence":
            choice = entry.add_mutually_exclusive_group(required=True)
            choice.add_argument("--id", help="Read a registered document in the visible batch")
            choice.add_argument("--case", type=Path, help="Bind an append-only extension of the case")
        elif name == "run":
            entry.add_argument("--timeout-seconds", type=int, default=120, help="Deadline per local Specialist attempt")
        elif name == "cancel":
            entry.add_argument("--task", required=True, help="Pending or running local Director task")
        elif name == "step":
            choice = entry.add_mutually_exclusive_group(required=True)
            choice.add_argument("--message", type=Path, help="One recorded Supervisor request or decision")
            choice.add_argument("--model-config", type=Path, help="One real, bounded model round trip")
            entry.add_argument("--timeout-seconds", type=int, default=120)


def cli(args):
    import json
    try:
        if args.action == "inspect":
            result = session.inspect(args.db, args.version)
        elif args.action == "create":
            result = session.create(args.db, args.case, args.scope)
        else:
            state, outcome = mutate(args)
            result = {k: state[k] for k in ("session_id", "generation", "status", "plan_version")}
            result["result"] = outcome
        if args.action == "create":
            result = {k: result[k] for k in ("session_id", "generation", "status", "plan_version")}
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except sqlite3.Error as exc:
        raise ValueError(f"Research checkpoint unavailable: {exc}") from exc


def mutate(args):
    if args.action == "run":
        return execution_engine.run(args.db, args.timeout_seconds, args.expected_generation)
    if args.action == "step" and args.model_config:
        return model_step(args.db, args.model_config, args.timeout_seconds, args.expected_generation)
    op, params = args.action, {}
    if op == "cancel":
        op, params = "cancel-local", {"task": args.task}
    if op == "apply":
        return apply(args.db, decode(bounded_bytes(args.input)), args.expected_generation)
    if op == "step":
        op, params = "message", decode(bounded_bytes(args.message))
    elif op == "add-evidence":
        if args.case:
            op, params = "extend-case", {"path": str(args.case)}
        else:
            op, params = "message", session.read_request(identifier(args.id))
    command = {"op": op, "args": params, "reason": f"Requested session {args.action}", "trigger": []}
    return apply(args.db, command, args.expected_generation)
