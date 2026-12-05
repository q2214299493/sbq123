"""Small host-owned contracts for synthetic observations and proposed actions."""
from .contracts import Blocked, fields, identifier, string, strings

CATEGORIES = ("inspect_existing_evidence", "validate_prerequisite", "compare_methods",
              "acquire_additional_evidence", "propose_computation", "revise_plan",
              "wait_for_external_input", "stop_with_limitations")
CRITIQUE = ("alternative_explanation", "missing_or_conflicting", "assumption", "prerequisites",
            "necessity", "independent_work")


def ids(items, allowed):
    values = strings(items)
    if len(set(values)) != len(values) or not set(values) <= set(allowed):
        raise ValueError("Duplicate or unregistered reference: " + repr(values)[:160])
    return values


def planning_case(spec, tasks, entries):
    fields(spec, "requirements", "dependencies", "batches")
    requirements = spec["requirements"]
    if not isinstance(requirements, dict) or not 1 <= len(requirements) <= 32:
        raise ValueError("Expected 1..32 named prerequisites")
    for key, description in requirements.items():
        identifier(key)
        string(description)
    fields(spec["dependencies"], *tasks)
    for requires in spec["dependencies"].values():
        if not ids(requires, requirements):
            raise ValueError("Each adaptive task needs a declared evidence dependency")
    batches = spec["batches"]
    if not isinstance(batches, list) or not 1 <= len(batches) <= 16:
        raise ValueError("Expected 1..16 evidence updates")
    flattened = [key for batch in batches for key in ids(batch, entries)]
    if sorted(flattened) != sorted(entries):
        raise ValueError("Each registered document must arrive exactly once")
    return spec


def findings(document, requirements):
    values = document["findings"]
    if not isinstance(values, dict) or not set(values) <= set(requirements):
        raise ValueError("Unknown observation scope")
    if any(value not in ("met", "unmet", "unknown") for value in values.values()):
        raise ValueError("Invalid observation value")
    return values


def assess(observations, requirement):
    by_value = {"met": [], "unmet": [], "unknown": []}
    for obs in observations:
        value = obs.get("findings", {}).get(requirement)
        if value:
            by_value[value].append(obs["id"])
    if by_value["met"] and by_value["unmet"]:
        status = "conflict"
    elif by_value["met"]:
        status = "met"
    elif by_value["unmet"]:
        status = "unmet"
    else:
        status = "unknown"
    return {"status": status, **by_value}


def candidate(row, task, dependencies, assessment, observations):
    fields(row, "id", "category", "objective", "requires", "gain", "limitation", "risk",
           "authorization", "effect", "tradeoff")
    identifier(row["id"])
    category = row["category"]
    if category not in CATEGORIES or row["authorization"] not in ("planning_only", "external_required"):
        raise ValueError("Unknown action category or authorization requirement")
    for key in ("objective", "gain", "limitation", "risk", "effect", "tradeoff"):
        string(row[key])
    requires = ids(row["requires"], dependencies)
    # A computation proposal must disclose every target-task prerequisite.
    if category == "propose_computation":
        requires = sorted(set(requires).union(dependencies))
    blockers = [key for key in requires if assessment[key]["status"] != "met"]
    if row["authorization"] == "external_required":
        blockers.append("external_authorization")
    estimates = {obs["id"]: obs["resource_notes"][category] for obs in observations
                 if category in obs.get("resource_notes", {}) and set(obs["findings"]).intersection(dependencies)}
    return dict(row, target=task, requires=requires, blockers=blockers, resource_estimate=estimates or None)


def compare(rows, selected, task, dependencies, assessment, observations):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 6:
        raise ValueError("Compare 2..6 candidate actions")
    actions = [candidate(item, task, dependencies, assessment, observations) for item in rows]
    by_id = {a["id"]: a for a in actions}
    if len(by_id) != len(rows):
        raise ValueError("Duplicate action ID")
    feasible = [a for a in actions if not a["blockers"]]
    if selected is None:
        if feasible:
            raise ValueError("A feasible alternative needs a selection")
    elif identifier(selected) not in by_id or by_id[selected]["blockers"]:
        raise Blocked("Selected action is unavailable")
    return actions


def hypothesis_status(support, contrary):
    if support and contrary:
        return "contested"
    if support:
        return "supported"
    return "challenged" if contrary else "unresolved"


def hypothesis(row, task, dependencies, assessment, previous):
    fields(row, "id", "description", "about", "expects", "reason")
    about, expects = row["about"], row["expects"]
    if about not in dependencies or expects not in ("met", "unmet"):
        raise ValueError("Hypothesis must address a scoped prerequisite")
    reason = string(row["reason"])
    found = assessment[about]
    support = found[expects]
    contrary = found["unmet" if expects == "met" else "met"]
    status = hypothesis_status(support, contrary)
    stable_id = identifier(row["id"])
    result = dict(id=stable_id, scope=task, description=string(row["description"]), about=about, expects=expects,
                  supporting=support, contradicting=contrary, unresolved=[] if status == "supported" else [about],
                  status=status, last_revision_reason=reason)
    old = previous.get(stable_id)
    if old and any(old[key] != result[key] for key in ("description", "about", "expects")):
        raise ValueError("An existing hypothesis changed identity")
    if old and all(old[key] == value for key, value in result.items() if key != "last_revision_reason"):
        return old
    return result
