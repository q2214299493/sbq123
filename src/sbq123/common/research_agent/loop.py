"""Budgeted request, observation, final cycle."""
import json
import time
from contextlib import nullcontext
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_file, sha256_json
from .contracts import Blocked, decode, message
from .model_adapter import configuration, live_session, live_turn, prompt, scripted_turn
from .recording import Journal, finish, source_id
from .state import apply_final, initial, observe
from .tools import Case, TOOLS


def run(filename, backend, out, turns, actions, seconds, config=None):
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
        settings = None
        if backend == "live":
            settings = configuration(config)
            receipt.update(model=settings[0]["model"], config_sha256=sha256_file(Path(config)),
                           executable_sha256=sha256_file(Path(settings[0]["executable"])),
                           transport=settings[0]["transport"])
        context = live_session(settings, deadline) if settings else nullcontext()
        with context as session:
            for _ in range(turns):
                if time.monotonic() >= deadline:
                    raise Blocked("Elapsed time budget exhausted")
                payload = prompt(state, case.entries)
                if settings is None:
                    raw, binding = json.dumps(scripted_turn(payload)), None
                else:
                    raw, binding = live_turn(session, payload)
                    receipt["model_round_trips"] += 1
                receipt["rounds"] += 1
                journal.add("response", input_sha256=sha256_json(payload), raw=raw, transport=binding)
                if time.monotonic() >= deadline:
                    raise Blocked("Elapsed time budget exhausted")
                reply = message(decode(raw))
                if reply["type"] == "final":
                    apply_final(state, reply)
                    return finish(journal, receipt, state, "COMPLETED", "Research plan recorded")
                if receipt["host_tool_executions"] >= actions:
                    raise Blocked("Host action budget exhausted")
                result = case.execute(reply)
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
