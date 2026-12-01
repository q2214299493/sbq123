"""One Director delegation to one bounded atomistic Specialist."""
import copy
import json
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json
from . import session, session_commands, session_store
from .atomistic_contract import MODEL_FIELDS, assignment, source_bytes, validate_spec
from .contracts import Blocked, decode, fields, identifier, string, strings
from .model_adapter import configuration, live_session, live_turn
from .planning_contract import ids
from .tools import bounded_bytes

INSTRUCTIONS = """You are the single delegated Atomistic Strategy Specialist. Respond with a single JSON object.
Perform the assigned research task using the host tools. Only send one message per turn.
Read one or more cards: {"action":"read","ids":["card_id"]}. Generate and validate the approved batch:
{"action":"generate"}. These calls need no Director round trip. No paths or coordinates are accepted.
When evidence is available propose {"action":"propose","spec":SPEC,"plan":["action and rationale"],
"discoveries":["qualified finding"]}. SPEC has version "CatalystModelSpec/1", model (an object
with ALL listed model_fields), supporting_evidence and contradicting_evidence (ALL respective card IDs),
unresolved_fields (ALL non-documented model field names), candidate_models (one {"id":"exact host id",
"comparison":"comparison with an alternative"} for each returned candidate). Each model field is
{"status":"documented","value":"exact attested string","basis":["card_id"]}, or
{"status":"hypothesis","value":"qualified inference","basis":["card_id"]}, or
{"status":"unknown","value":null,"basis":[]}. Keep active-site hypotheses explicitly qualified.
Use documented identity, slab reference, provenance, adsorbates and purpose. Distinguish assumed from measured.
In critic phase return {"action":"critique","assumption":"...","alternative":"...","missing":"...",
"failure_pattern":"...","verdict":"return" or "revise"}. Challenge the proposal, including unsupported
assignments and known geometry failure modes. A geometry pass cannot establish a stable minimum or barrier.
When blocked return {"action":"request","missing":["..."],"authorization":["..."]}."""


def save(path, value):
    with path.open("x", encoding="utf8", newline="\n") as file:
        json.dump(value, file, ensure_ascii=True, indent=2, allow_nan=False)
        file.write("\n")
    return sha256_bytes(path.read_bytes())


@contextmanager
def responder(script, model_config, deadline, instructions=INSTRUCTIONS):
    if script is not None:
        messages = decode(bounded_bytes(script))
        if not isinstance(messages, list):
            raise ValueError("Expected a scripted message array")
        replies = iter(messages)

        def answer(payload):
            try:
                return json.dumps(next(replies)), None
            except StopIteration as exc:
                raise Blocked("Script exhausted") from exc
        yield answer
    else:
        with live_session(configuration(model_config), deadline, instructions) as channel:
            yield lambda payload: live_turn(channel, payload)


def geometry(snapshot, out, deadline):
    failure = out / "geometry-error.json"
    if failure.exists():
        raise ValueError(decode(failure.read_bytes())["reason"])
    worker = [sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent.atomistic_geometry",
              str(snapshot), str(out / "geometry")]
    proc = subprocess.run(worker, capture_output=True, text=True, timeout=max(0.01, deadline-time.monotonic()))
    if proc.returncode:
        reason = "The approved geometry batch failed its host checks; request owner review of geometry-error.json"
        save(failure, {"reason": reason, "diagnostic": (proc.stdout or proc.stderr)[-1200:]})
        raise ValueError(reason)
    return decode((out / "geometry/result.json").read_bytes())


def check_critique(msg):
    fields(msg, "action", "assumption", "alternative", "missing", "failure_pattern", "verdict")
    if msg["action"] != "critique" or msg["verdict"] not in ("return", "revise"):
        raise ValueError("Expected bounded critique")
    for key in ("assumption", "alternative", "missing", "failure_pattern"):
        string(msg[key])


def checked_result(candidate, critique, doc, seen, candidates, out):
    validate_spec(candidate["spec"], doc["cards"], set(seen), candidates)
    model = candidate["spec"]["model"]
    slab = model["crystal_structure_reference"]
    if (slab["value"] != doc["recipe"]["slab"] or
            not any(doc["cards"][k]["source"] == slab["value"] for k in slab["basis"])):
        raise ValueError("Specification must identify the actual input slab")
    for ref in candidates.values():
        if model["adsorbates"]["value"] != ref["adsorbate"]:
            raise ValueError("Specification differs from the generated adsorbate")
        source_bytes(out, ref)
    return dict(status="completed", spec=candidate["spec"], discoveries=candidate["discoveries"],
                plan=candidate["plan"], critic=critique, candidates=candidates,
                missing=candidate["spec"]["unresolved_fields"], authorization=[])


def parse_reply(raw):
    if len(raw.encode("utf8")) > 65536:
        raise ValueError("Specialist response exceeds the bounded message size")
    msg = decode(raw)
    if not isinstance(msg, dict):
        raise ValueError("Expected one specialist message object")
    return msg


def request_result(msg, candidates):
    fields(msg, "action", "missing", "authorization")
    missing, auth = strings(msg["missing"]), strings(msg["authorization"])
    if not missing and not auth:
        raise ValueError("Empty request")
    return dict(status="authorization_required" if auth else "missing_prerequisites",
                missing=missing, authorization=auth, candidates=candidates)


def use_tool(msg, doc, seen, candidates, snapshot, out, deadline):
    if msg["action"] == "read":
        fields(msg, "action", "ids")
        for key in ids(msg["ids"], doc["cards"]):
            seen[key] = doc["cards"][key]
    else:
        fields(msg, "action")
        if not seen:
            raise ValueError("Inspect evidence before generating")
        if not candidates:
            candidates = geometry(snapshot, out, deadline)
    return candidates


def decision_loop(answer, doc, task_view, snapshot, out, deadline, turns, actions, journal):
    seen, candidates = {}, {}
    proposal, critique, feedback = None, None, None
    actions_used = 0
    base = {"goal": task_view, "model_fields": MODEL_FIELDS, "card_ids": sorted(doc["cards"]),
            "capabilities": {"read": "assigned evidence cards by ID", "generate": "reviewed initial geometry batch"}}
    for _ in range(turns):
        if time.monotonic() >= deadline:
            break
        payload = dict(base, phase="critic" if proposal else "proposer", observations=seen,
                       candidates={k: {"site": v["site"], "geometry": v["geometry"]} for k, v in candidates.items()},
                       proposal=proposal, feedback=feedback, actions_remaining=actions-actions_used)
        raw, binding = answer(payload)
        if binding and binding["input_sha256"] != sha256_json(payload):
            raise Blocked("Model input digest mismatch")
        event = {"phase": payload["phase"], "input_sha256": sha256_json(payload), "transport": binding,
                 "input": copy.deepcopy(payload), "response": raw, "actions_used": actions_used}
        journal.append(event)
        if time.monotonic() >= deadline:
            break
        try:
            msg = parse_reply(raw)
            action = msg.get("action")
            if proposal is not None:
                check_critique(msg)
                critique = msg
                candidate = proposal
                proposal = None
                feedback = critique
                if msg["verdict"] == "revise":
                    continue
                return checked_result(candidate, critique, doc, seen, candidates, out)
            if action in ("read", "generate"):
                if actions_used >= actions:
                    break
                actions_used += 1
                event["actions_used"] = actions_used
                candidates = use_tool(msg, doc, seen, candidates, snapshot, out, deadline)
                feedback = None
            elif action == "propose":
                fields(msg, "action", "spec", "plan", "discoveries")
                if not strings(msg["plan"]):
                    raise ValueError("Missing action plan")
                strings(msg["discoveries"])
                proposal, feedback = msg, None
            elif action == "request":
                return request_result(msg, candidates)
            else:
                raise ValueError("Unsupported Specialist action")
        except (ValueError, KeyError, TypeError) as exc:
            feedback = {"gate_error": str(exc)[:500], "critic": critique}
            event["rejected"] = feedback["gate_error"]
    return dict(status="budget_exhausted", missing=["Further reviewed Specialist work"], authorization=[],
                last_feedback=feedback, candidates=candidates)


def command(op, args, reason):
    return {"op": op, "args": args, "reason": reason, "trigger": []}


def run(args):
    if not (1 <= args.max_turns <= 16 and 1 <= args.max_actions <= 8 and 1 <= args.timeout_seconds <= 600):
        raise ValueError("Invalid delegation budget")
    building = getattr(args, "command", None) == "construct-atomistic"
    if building:
        from .construction_geometry import activate_construction_runtime
        activate_construction_runtime()
    path, key, out = args.db, identifier(args.task), args.out.resolve()
    state = session_store.inspect(path)
    task_rows = session.rows(state)
    row = task_rows.get(key)
    if row is None or row["status"] != "ready" or state["status"] != "active":
        raise Blocked("Delegate an active session task in ready state")
    if row["identity"]["method"] != "atomistic_strategy":
        raise Blocked("Task does not declare the atomistic capability")
    if building:
        from .construction import INSTRUCTIONS as instructions, decision_loop as loop
    else:
        instructions, loop = INSTRUCTIONS, decision_loop
    doc = assignment(args.assignment, args.sha256, state, key, construction=building)
    original_root = args.assignment.resolve().parent
    out.mkdir(parents=True, exist_ok=False)
    inputs = out / "inputs"
    inputs.mkdir()
    snapshot = dict(doc, sources={})
    for name, ref in doc["sources"].items():
        data = source_bytes(original_root, ref)
        (inputs / (name + ".source")).write_bytes(data)
        snapshot["sources"][name] = dict(ref, path=name + ".source")
    snapshot_path = inputs / "assignment.json"
    save(snapshot_path, snapshot)
    reason = "Director delegated bounded atomistic strategy for assignment " + args.sha256
    started, _ = session_commands.apply(path, command("transition", dict(task=key, to="running", calculation_id=None),
                                                      reason), state["generation"])
    journal = []
    deadline = time.monotonic() + args.timeout_seconds
    try:
        with responder(args.script, args.model_config, deadline, instructions) as answer:
            task_view = {"objective": row["identity"]["objective"], "scope": row["identity"]["scope"],
                         "conditions": row["identity"]["conditions"], "plan_version": state["plan_version"],
                         "task": key, "prerequisites": row["depends_on"], "decision": row.get("decision"),
                         "session_goal": state["goal"], "evidence_ids": sorted(row["evidence_basis"])}
            if building:
                task_view.update(open_questions=state["open_questions"], limitations=state["limitations"],
                                 requirement_assessments=state["assessed"],
                                 hypotheses={k: task["decision"]["hypotheses"] for k, task in task_rows.items()
                                             if task.get("decision", {}).get("hypotheses")})
            result = loop(answer, snapshot if building else doc, task_view, snapshot_path, out, deadline, args.max_turns,
                                   args.max_actions, journal)
        for ref in doc["sources"].values():
            source_bytes(original_root, ref)
    except (Blocked, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        result = {"status": "budget_exhausted" if time.monotonic() >= deadline else "blocked",
                  "missing": [str(exc)], "authorization": []}
    journal_hash = save(out / "turns.json", journal)
    result.setdefault("discoveries", [])
    result["budget"] = {"max_turns": args.max_turns, "max_actions": args.max_actions, "seconds": args.timeout_seconds,
                        "actions_used": max((event["actions_used"] for event in journal), default=0)}
    result.update(session_id=state["session_id"], task=key, assignment_sha256=args.sha256, generation=started["generation"],
                  backend="scripted" if args.script else "live", turns=len(journal), turns_sha256=journal_hash,
                  conflicting_evidence=[k for k, c in doc["cards"].items() if c["polarity"] == "contradict"],
                  sources={k: v["sha256"] for k, v in doc["sources"].items()}, scientific_status="unqualified")
    result_hash = save(out / "result.json", result)
    finished = result["status"] == "completed"
    receipt = out / "receipt.json"
    receipt_hash = save(receipt, {"subject": key, "source_id": "atomistic/" + result_hash,
                                  "status": "finished" if finished else "failed"})

    def close(current):
        session_commands.dispatch(current, command("reconcile", {"task": key, "observation": {
            "path": str(receipt), "sha256": receipt_hash}}, "Host checked delegated result " + result_hash))
        session_commands.dispatch(current, command("transition", dict(task=key, to="completed" if finished else "failed",
                                        calculation_id=None), "Return Specialist result: " + result["status"]))
    closed, _ = session_store.update(path, close, started["generation"])
    handoff = {"task": key, "status": result["status"], "result_sha256": result_hash, "generation": closed["generation"]}
    save(out / "director.json", handoff)
    return handoff


def arguments(commands, name="delegate-atomistic"):
    parser = commands.add_parser(name, help="Delegate one ready atomistic strategy task")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--task", required=True)
    parser.add_argument("--assignment", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--script", type=Path)
    group.add_argument("--model-config", type=Path)
    parser.add_argument("--max-turns", default=10, type=int)
    parser.add_argument("--max-actions", default=5, type=int)
    parser.add_argument("--timeout-seconds", default=360, type=int)
