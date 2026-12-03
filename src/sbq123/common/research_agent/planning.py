"""Apply atomic, evidence-scoped revisions to the existing run-local research state."""
from .contracts import Blocked, fields, string
from .planning_contract import CATEGORIES, CRITIQUE, assess, compare, hypothesis, ids

INSTRUCTIONS = """You are the single research Supervisor for a synthetic read-only planning exercise.
Return exactly one JSON object. Use {"type":"request","tool":"read","arguments":{"id":"ID"}} to read
unread IDs in the current evidence update. Use observations already returned. When unread is empty
return {"type":"decision","changes":{"TASK":ROW}}. Include EXACTLY the task IDs in affected.
For an irrelevant update return an empty changes object. Future evidence is unavailable.
Each ROW has exactly these fields:
{"interpretation":"qualified reading, not an accepted scientific result","because":["read document ID"],
"missing":["requirement ID"],"hypotheses":[{"id":"stable_id","description":"testable scientific explanation","about":"requirement ID","expects":"met","reason":"why plausible or challenged"}],
"alternatives":[{"id":"action_id","category":"one allowed category","objective":"...",
"requires":["requirement ID"],"gain":"information gained","limitation":"...","risk":"...",
"authorization":"planning_only","effect":"plan effect","tradeoff":"relative value and cost vs alternatives"}],
"selected":"action_id","rationale":"why preferable, including cheaper existing evidence",
"would_change":"what new observation would change this choice",
"critique":{"alternative_explanation":"...","missing_or_conflicting":"...","assumption":"...",
"prerequisites":"...","necessity":"...","independent_work":"..."}}
Use 2..6 distinct alternatives per affected task. Each hypothesis tests a scoped prerequisite, expects
met or unmet. Reuse each prior hypothesis id, description, about and expects verbatim and revise only its reason. because contains relevant
observed document IDs only; cite both sides of a conflict. missing must contain precisely the
task prerequisites whose assessed status is other than met. An action's requires are prerequisites
for proposing THAT next step; seeking evidence can have empty requires. propose_computation
always requires all task prerequisites. planning_only is a read-only suggestion. external_required
blocks selection. Select null only if all candidates are blocked. Describe known facts using observations.
Put inferences in interpretation; no invented costs, confidence, scientific validation, or executable tools.
Compare effects on independent tasks. The host supplies formal evidence status and known costs."""
PROTOCOL = "adaptive-v0.2"


def instructions_for(kind):
    if kind == "scoped_research":
        return INSTRUCTIONS.replace(
            "synthetic read-only planning exercise",
            "scope-bound real-evidence review. Cite source IDs and separate observation from interpretation",
            1,
        )
    return INSTRUCTIONS


def setup(state, spec):
    del state["plan"], state["hypotheses"]
    state.update(protocol=PROTOCOL, requirements=spec["requirements"], dependencies=spec["dependencies"],
                 batches=spec["batches"], batch=0, version=0, assessed={}, decisions={}, revisions=[])


def context(state):
    batch = state["batch"]
    visible = [key for group in state["batches"][:batch + 1] for key in group]
    assessments = {key: assess(state["observations"], key) for key in state["requirements"]}
    affected = [task for task, deps in state["dependencies"].items()
                if any(assessments[key] != state["assessed"].get(key) for key in deps)]
    return {"visible": visible, "unread": sorted(set(visible) - state["evidence"].keys()),
            "assessment": assessments, "affected": affected}


def model_input(state, tools):
    current = context(state)
    return {"instructions": instructions_for(state["kind"]), "categories": CATEGORIES, "tools": tools, **current,
            "goal": state["goal"], "tasks": state["tasks"], "requirements": state["requirements"],
            "dependencies": state["dependencies"], "observations": state["observations"],
            "prior_decisions": state["decisions"], "plan_version": state["version"]}


def task_decision(row, task, state, assessment):
    fields(row, "interpretation", "because", "missing", "hypotheses", "alternatives", "selected",
           "rationale", "would_change", "critique")
    for key in ("interpretation", "rationale", "would_change"):
        string(row[key])
    fields(row["critique"], *CRITIQUE)
    for item in row["critique"].values():
        string(item)
    deps = state["dependencies"][task]
    missing = set(key for key in deps if assessment[key]["status"] != "met")
    if set(ids(row["missing"], deps)) != missing:
        raise ValueError("Unmet, conflicting and unknown prerequisites must be explicit")
    relevant = {obs["id"] for obs in state["observations"] if set(deps).intersection(obs.get("findings", {}))}
    refs = set(ids(row["because"], relevant))
    conflict = {doc for key in deps if assessment[key]["status"] == "conflict"
                for side in ("met", "unmet") for doc in assessment[key][side]}
    if (not refs and (relevant or not missing)) or not conflict.issubset(refs):
        raise Blocked("Decision needs its observed support and opposing sources")
    for key in deps:
        positive = assessment[key]["met"]
        if positive and not refs.intersection(positive):
            raise Blocked("A satisfied prerequisite has no cited support")
    prior = state["decisions"].get(task, {}).get("hypotheses", {})
    proposals = row["hypotheses"]
    if not isinstance(proposals, list) or not 1 <= len(proposals) <= 8:
        raise ValueError("Expected scoped hypotheses")
    checked = [hypothesis(h, task, deps, assessment, prior) for h in proposals]
    hypotheses = {h["id"]: h for h in checked}
    if len(checked) != len(hypotheses) or not prior.keys() <= hypotheses.keys():
        raise ValueError("Duplicate or dropped hypothesis identity")
    actions = compare(row["alternatives"], row["selected"], task, deps, assessment, state["observations"])
    return dict(row, hypotheses=hypotheses, alternatives=actions,
                evidence_sha256={key: state["evidence"][key] for key in sorted(refs)})


def revise(state, reply):
    fields(reply, "type", "changes")
    current = context(state)
    if current["unread"]:
        raise Blocked("Current evidence update has unread documents")
    changes = fields(reply["changes"], *current["affected"])
    assessment = current["assessment"]
    # Validate the entire proposal before publishing a new version.
    checked = {task: task_decision(row, task, state, assessment) for task, row in changes.items()}
    invalidated = [key for key, val in assessment.items()
                   if state["assessed"].get(key, {}).get("status") == "met" and val["status"] != "met"]
    revised = [f"{task}/{h}" for task, row in checked.items() for h, value in row["hypotheses"].items()
               if value != state["decisions"].get(task, {}).get("hypotheses", {}).get(h)]
    state["version"] += bool(checked)
    state["revisions"].append({"version": state["version"], "batch": state["batch"],
                               "trigger": {k: state["evidence"][k] for k in state["batches"][state["batch"]]},
                               "changed_tasks": sorted(checked), "changed_hypotheses": sorted(revised),
                               "preserved_tasks": sorted(state["tasks"].keys() - checked.keys()),
                               "invalidated_prerequisites": sorted(invalidated), "changes": checked})
    state["assessed"] = assessment
    state["decisions"].update(checked)
    state["batch"] += 1
    state["judgment"] = f"Research plan v{state['version']}."
    state["open_questions"] = [row["would_change"] for row in state["decisions"].values()]
    return state["batch"] == len(state["batches"])
