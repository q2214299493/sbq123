from .contracts import Blocked, message
from . import planning


def initial(case):
    state = {"goal": case.question or case.goal, "tasks": case.tasks, "kind": case.kind,
            "observations": [], "evidence": {}, "plan": [], "judgment": None,
            "hypotheses": [], "open_questions": []}
    if case.planning is not None:
        planning.setup(state, case.planning)
    return state


def observe(state, observation):
    if "id" in observation:
        state["evidence"][observation["id"]] = observation["sha256"]
    if observation not in state["observations"]:
        state["observations"].append(observation)


def apply_final(state, reply):
    rows = reply["plan"]
    if {row["task"] for row in rows} != set(state["tasks"]) or len(rows) != len(state["tasks"]):
        raise ValueError("Each original task must appear exactly once")
    if any(ref not in state["evidence"] for row in rows for ref in row["because"]):
        raise Blocked("Decision refers to evidence the host has not read")
    for key in ("judgment", "hypotheses", "open_questions", "plan"):
        state[key] = reply[key]

def handle_proposal(state, reply):
    """Return None for a tool request, False for a revision, True on completion."""
    if not isinstance(reply, dict):
        raise ValueError("Expected a research message")
    if "protocol" in state and reply.get("type") == "decision":
        return planning.revise(state, reply)
    message(reply)
    if reply["type"] == "final":
        if "protocol" in state:
            raise ValueError("Adaptive plans require a scoped decision")
        apply_final(state, reply)
        return True
    return None


def read_requested(case, state, reply):
    visible = planning.context(state)["visible"] if "protocol" in state else None
    return case.execute(reply, visible)
