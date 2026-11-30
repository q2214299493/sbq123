"""Write-once runs and deterministic checks against their registered sources."""
import json
import time
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_file, sha256_json, write_json_exclusive
from .contracts import Blocked, decode
from .model_adapter import prompt
from .state import handle_proposal, initial, observe, read_requested
from .tools import Case, TOOLS

ARTIFACTS = ("journal.jsonl", "research_state.json", "final.md")


def source_id():
    return {p.name: sha256_file(p) for p in sorted(Path(__file__).parent.glob("*.py"))}


class Journal:
    def __init__(self, out):
        self.out = Path(out).absolute()
        self.out.mkdir(parents=True, exist_ok=False)
        (self.out / "journal.jsonl").touch(exist_ok=False)

    def add(self, event, **data):
        with (self.out / "journal.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": event, **data}, ensure_ascii=False, allow_nan=False) + "\n")


def summary(state, status, reason):
    lines = [f"# {status}", "", state.get("judgment") or reason, ""]
    for row in state.get("plan", []):
        lines.append(f"- {row['task']} ({row['status']}) — {row['next_step']} [{', '.join(row['because'])}]")
    for task, decision in state.get("decisions", {}).items():
        lines.extend([f"## {task}", "", decision["interpretation"], "",
                      f"Selected: {decision['selected'] or 'no feasible action'}. {decision['rationale']}", ""])
        lines.extend(f"- {a['id']} ({a['category']}) — {a['tradeoff']}; blockers: {a['blockers']}"
                     for a in decision["alternatives"])
    for question in state.get("open_questions", []):
        lines.append("- Open question — " + question)
    return "\n".join(lines) + "\n"


def finish(journal, receipt, state, status, reason):
    journal.add("exit", status=status, reason=reason)
    write_json_exclusive(journal.out / "research_state.json", state)
    (journal.out / "final.md").write_text(summary(state, status, reason), encoding="utf-8")
    receipt.update(status=status, reason=reason, ended_at=time.time(),
                   artifacts={n: sha256_file(journal.out / n) for n in ARTIFACTS})
    write_json_exclusive(journal.out / "run_receipt.json", receipt)
    return receipt


def reconstruct(receipt, events, expected):
    case = Case(receipt["case"])
    if case.digest != receipt["case_sha256"]:
        raise ValueError("Case identity changed")
    state = initial(case)
    index = rounds = actions = 0
    final = False
    identities = set()
    while index < len(events):
        row = events[index]
        digest = sha256_json(prompt(state, case.entries))
        if final or row["event"] != "response" or row["input_sha256"] != digest:
            raise ValueError("Model input or event order mismatch")
        transport = row["transport"]
        if expected == "live":
            identity = (transport["thread"], transport["turn"])
            if (not all(identity) or identity in identities or transport["input_sha256"] != digest or
                    transport["model"] != receipt["model"]):
                raise ValueError("Model transport identity mismatch")
            identities.add(identity)
        elif transport is not None:
            raise ValueError("Scripted run contains live identity")
        reply = decode(row["raw"])
        rounds += 1
        index += 1
        done = handle_proposal(state, reply)
        final = done is True
        if done is None:
            observation = read_requested(case, state, reply)
            if index == len(events) or events[index] != {"event": "observation", "request": reply,
                                                      "result": observation}:
                raise ValueError("Host observation or source mismatch")
            observe(state, observation)
            index += 1
            actions += 1
    if (not final or actions != receipt["host_tool_executions"] or rounds != receipt["rounds"] or
            receipt["model_round_trips"] != (rounds if expected == "live" else 0) or
            rounds > receipt["budgets"]["turns"] or actions > receipt["budgets"]["actions"]):
        raise ValueError("Incomplete or inconsistent transcript")
    return state


def verified(directory, expected):
    root = Path(directory).resolve(strict=True)
    receipt = decode((root / "run_receipt.json").read_bytes())
    if receipt["status"] not in ("COMPLETED", "BLOCKED", "FAILED"):
        raise ValueError("Unknown receipt status")
    if receipt["backend"] != expected or receipt["artifacts"] != {n: sha256_file(root / n) for n in ARTIFACTS}:
        raise ValueError("Backend or artifact digest mismatch")
    if receipt["source"] != source_id() or receipt["tools"] != sha256_json(TOOLS):
        raise ValueError("Source or tool identity changed")
    events = [decode(line) for line in (root / "journal.jsonl").read_bytes().splitlines()]
    if not events or events.pop() != {"event": "exit", "status": receipt["status"], "reason": receipt["reason"]}:
        raise ValueError("Missing terminal journal event")
    if expected == "replay":
        origin = Path(receipt["original"])
        if receipt["original_receipt_sha256"] != sha256_file(origin / "run_receipt.json"):
            raise ValueError("Replay origin changed")
        backend = receipt["original_backend"]
        if backend not in ("scripted", "live"):
            raise ValueError("Expected an original model run")
        original, state, records = verified(origin, backend)
        if (events != records or receipt["status"] != original["status"] or
                receipt["case_sha256"] != original["case_sha256"] or receipt["case"] != original["case"] or
                receipt["host_tool_executions"] != 0 or receipt["model_round_trips"] != 0):
            raise ValueError("Replay diverged from original")
    else:
        if receipt["status"] != "COMPLETED":
            if not events or events[-1]["event"] != "rejected":
                raise ValueError("Missing failure event")
            # Failure records can outlive missing inputs. Verify their artifact integrity separately.
            return receipt, decode((root / "research_state.json").read_bytes()), events
        state = reconstruct(receipt, events, expected)
    if (state != decode((root / "research_state.json").read_bytes()) or
            summary(state, receipt["status"], receipt["reason"]) != (root / "final.md").read_text(encoding="utf-8")):
        raise ValueError("Derived state or final differs from verified observations")
    return receipt, state, events


def replay(directory, out):
    root = Path(directory).resolve(strict=True)
    original = decode((root / "run_receipt.json").read_bytes())
    if original["backend"] not in ("live", "scripted") or original["status"] != "COMPLETED":
        raise Blocked("Replay requires a completed original run")
    receipt, state, events = verified(root, original["backend"])
    journal = Journal(out)
    for event in events:
        journal.add(**event)
    copy = dict(receipt, backend="replay", original=str(root), original_backend=receipt["backend"],
                original_receipt_sha256=sha256_file(root / "run_receipt.json"), started_at=time.time(),
                model_round_trips=0, host_tool_executions=0, rounds=0, model=None)
    return finish(journal, copy, state, receipt["status"], receipt["reason"])
