from .contracts import Blocked


def initial(case):
    return {"goal": case.goal, "tasks": case.tasks, "kind": "synthetic",
            "observations": [], "evidence": {}, "plan": [], "judgment": None,
            "hypotheses": [], "open_questions": []}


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
