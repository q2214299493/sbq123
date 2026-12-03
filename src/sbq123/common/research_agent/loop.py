"""Budgeted request, observation, final cycle."""
import json
import time
from contextlib import nullcontext
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_file, sha256_json
from .contracts import Blocked, decode
from .planning import instructions_for
from .model_adapter import configuration, live_session, live_turn, prompt, scripted_turn
from .recording import Journal, finish, source_id
from .state import handle_proposal, initial, observe, read_requested
from .tools import Case, TOOLS


def script_messages(script, case, backend, receipt):
    answers = None
    if script is not None:
        if not case.planning or backend != "scripted":
            raise ValueError("An external script is only for adaptive scripted tests")
        with Path(script).open("rb") as stream:
            raw_script = stream.read(1048577)
        if len(raw_script) > 1048576:
            raise ValueError("Script exceeds 1 MiB")
        receipt["script_sha256"] = sha256_bytes(raw_script)
        parsed = decode(raw_script)
        if not isinstance(parsed, list) or len(parsed) > 128:
            raise ValueError("Script must be a bounded list of model messages (maximum 128)")
        answers = iter(parsed)
    elif case.planning and backend == "scripted":
        raise Blocked("Adaptive scripted testing requires --script")
    return answers


def session_context(backend, case, config, deadline, receipt):
    settings = None
    if backend == "live":
        settings = configuration(config)
        receipt.update(model=settings[0]["model"], config_sha256=sha256_file(Path(config)),
                       executable_sha256=sha256_file(Path(settings[0]["executable"])),
                       transport=settings[0]["transport"])
    context = nullcontext()
    if settings:
        context = live_session(settings, deadline, instructions_for(case.kind)) if case.planning else live_session(settings, deadline)
    return settings, context


def run(filename, backend, out, turns, actions, seconds, config=None, script=None):
    if Path(out).resolve().is_relative_to(Path(filename).resolve().parent):
        raise ValueError("Output must be outside the case directory")
    journal = Journal(out)
    deadline = time.monotonic() + seconds
    receipt = dict(backend=backend, started_at=time.time(), case=str(Path(filename).resolve()),
                   case_sha256=None, source=source_id(), tools=sha256_json(TOOLS),
                   budgets=dict(turns=turns, actions=actions, seconds=seconds), model=None,
                   model_round_trips=0, host_tool_executions=0, rounds=0, cost=None)
    state = {}
    try:
        if backend not in ("scripted", "live"):
            raise ValueError("Unknown backend")
        if min(turns, seconds) < 1 or actions < 0:
            raise ValueError("Invalid budget")
        case = Case(filename)
        state = initial(case)
        receipt["case_sha256"] = case.digest
        answers = script_messages(script, case, backend, receipt)
        settings, context = session_context(backend, case, config, deadline, receipt)
        with context as session:
            for _ in range(turns):
                if time.monotonic() >= deadline:
                    raise Blocked("Elapsed time budget exhausted")
                payload = prompt(state, case.entries)
                if settings is None:
                    answer = scripted_turn(payload) if answers is None else next(answers, None)
                    if answer is None:
                        raise Blocked("Script exhausted")
                    raw, binding = json.dumps(answer), None
                else:
                    raw, binding = live_turn(session, payload)
                    receipt["model_round_trips"] += 1
                receipt["rounds"] += 1
                journal.add("response", input_sha256=sha256_json(payload), raw=raw, transport=binding)
                if time.monotonic() >= deadline:
                    raise Blocked("Elapsed time budget exhausted")
                reply = decode(raw)
                done = handle_proposal(state, reply)
                if done:
                    return finish(journal, receipt, state, "COMPLETED", "Research plan recorded")
                if done is False:
                    continue
                if receipt["host_tool_executions"] >= actions:
                    raise Blocked("Host action budget exhausted")
                result = read_requested(case, state, reply)
                receipt["host_tool_executions"] += 1
                journal.add("observation", request=reply, result=result)
                observe(state, result)
        raise Blocked("Model turn budget exhausted")
    except (Blocked, FileNotFoundError, PermissionError, ConnectionError) as exc:
        status, reason = "BLOCKED", str(exc)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        status, reason = "FAILED", str(exc)
    journal.add("rejected", reason=reason)
    return finish(journal, receipt, state, status, reason)
