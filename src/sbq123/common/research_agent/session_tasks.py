"""Research work items and their local dependencies. No solver or scheduler operations."""
from graphlib import CycleError, TopologicalSorter
from math import isfinite

from sbq123.common.artifacts.artifact_io import sha256_json
from .contracts import Blocked, fields, identifier, string
from .planning_contract import ids

TRANSITIONS = {
    "proposed": {"ready", "blocked", "awaiting_approval", "cancelled"},
    "ready": {"running", "blocked", "awaiting_approval", "cancelled"},
    "blocked": {"ready", "awaiting_approval", "cancelled"},
    "awaiting_approval": {"ready", "blocked", "cancelled"},
    "running": {"completed", "failed", "cancelled"},
    "completed": set(), "failed": set(), "cancelled": set(), "superseded": set(),
}
TERMINAL = {"completed", "failed", "cancelled", "superseded"}


def conditions(values):
    if not isinstance(values, dict) or len(values) > 64:
        raise ValueError("Expected named physical conditions")
    result = {}
    for name, item in values.items():
        identifier(name)
        fields(item, "value", "unit")
        value = item["value"]
        if isinstance(value, str) and not value.strip():
            raise ValueError("Condition value must be nonempty")
        if isinstance(value, float):
            if not isfinite(value):
                raise ValueError("Condition must be finite")
            if value.is_integer():
                value = int(value)
        if type(value) not in (str, int, float):
            raise ValueError("Condition requires numeric or categorical value")
        result[name] = {"value": value, "unit": string(item["unit"]).strip()}
    return result


def validate_graph(tasks):
    for task in tasks.values():
        if not set(task["depends_on"]) <= tasks.keys():
            raise ValueError("Unknown dependency")
    try:
        return tuple(TopologicalSorter({key: t["depends_on"] for key, t in tasks.items()}).static_order())
    except CycleError as exc:
        raise ValueError("Research tasks would form a dependency cycle") from exc


def prerequisites(task, tasks):
    return sorted(key for key in task["depends_on"] if tasks[key]["phase"] != "completed")


def view(task, tasks):
    blockers = [] if task["phase"] in TERMINAL else prerequisites(task, tasks)
    status = "blocked" if blockers and task["phase"] in {"proposed", "ready"} else task["phase"]
    return dict(task, status=status, blocked_by=blockers)


def add(tasks, params, evidence, requirements):
    fields(params, "id", "objective", "method", "conditions", "scope", "evidence", "depends_on", "requirements",
           *(["method_inputs"] if "method_inputs" in params else []))
    key = identifier(params["id"])
    identity = {k: string(params[k]).strip() for k in ("objective", "method", "scope")}
    identity["conditions"] = conditions(params["conditions"])
    identity["evidence"] = {k: evidence[k] for k in sorted(ids(params["evidence"], evidence))}
    if "method_inputs" in params:
        identity["method_inputs"] = params["method_inputs"]
    fingerprint = sha256_json(identity)
    scoped = sorted(ids(params["requirements"], requirements))
    dependencies = sorted(ids(params["depends_on"], tasks))
    if any(tasks[k]["phase"] == "superseded" for k in dependencies):
        raise ValueError("Dependency has already been superseded")
    if key in tasks and tasks[key]["fingerprint"] != fingerprint:
        raise ValueError("Task ID already identifies different work")
    for existing, task in tasks.items():
        if task["fingerprint"] == fingerprint:
            if dependencies != task["depends_on"] or scoped != task["requirements"]:
                raise ValueError("Duplicate task has different dependencies; update the existing task")
            return existing
    tasks[key] = dict(identity=identity, fingerprint=fingerprint, requirements=scoped, depends_on=dependencies, phase="proposed",
                      calculation_id=None, reconciliation_required=False, execution=None, superseded_by=None)
    return key


def dependencies(tasks, key, requires):
    task = tasks[key]
    if task["phase"] in TERMINAL | {"running"}:
        raise ValueError("Cannot change dependencies of running or closed work")
    proposed = sorted(ids(requires, tasks))
    if any(tasks[k]["phase"] == "superseded" for k in proposed):
        raise ValueError("Dependency has already been superseded")
    task["depends_on"] = proposed
    validate_graph(tasks)


def supersede(tasks, key, replacement):
    task = tasks[key]
    if key == replacement or task["phase"] in ("running", "completed", "superseded") or tasks[replacement]["phase"] in TERMINAL:
        raise ValueError("Invalid replacement or task state")
    for item in tasks.values():
        if key in item["depends_on"] and item["phase"] not in TERMINAL:
            if item["phase"] == "running":
                raise Blocked("Cannot rewire a running dependent")
            item["depends_on"] = sorted((set(item["depends_on"]) - {key}) | {replacement})
    task.update(phase="superseded", superseded_by=replacement)
    validate_graph(tasks)


def transition(tasks, key, target, calculation_id):
    task = tasks[key]
    if target not in TRANSITIONS[task["phase"]]:
        raise ValueError(f"Illegal research transition from {task['phase']} to {target}")
    if target in {"ready", "running", "completed"} and prerequisites(task, tasks):
        raise Blocked("Task prerequisites are incomplete")
    if calculation_id is not None:
        if target != "running":
            raise ValueError("Bind an existing calculation only when recording running work")
        task["calculation_id"] = string(calculation_id)
    if task["phase"] == "running":
        observed = (task["execution"] or {}).get("status")
        allowed = {"completed": {"finished"}, "failed": {"failed"}, "cancelled": {"cancelled"}}
        if task["reconciliation_required"] or observed not in allowed[target]:
            raise Blocked("Running work needs a matching terminal observation")
    if target == "running":
        task["reconciliation_required"] = True
    task["phase"] = target


def close_specialist_attempt(tasks, key, phase, observation, retry):
    task = tasks[key]
    task.update(execution=observation, reconciliation_required=False)
    transition(tasks, key, phase, None)
    if retry:
        if phase != "failed":
            raise ValueError("Only a failed Specialist attempt can release a retry")
        task["phase"] = "ready"
