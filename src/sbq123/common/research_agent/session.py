"""Durable research sessions built on the adaptive case and decision contracts."""
import copy
from pathlib import Path
from uuid import uuid4

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_bytes, sha256_json
from sbq123.common.evidence.trust import project_document
from . import director_plan, planning, reasoning, session_store, session_tasks
from .contracts import Blocked, decode, fields, identifier, string
from .experimental_evidence import inventory
from .planning_contract import ids
from .state import handle_proposal, initial, observe, read_requested
from .tools import Case, bounded_bytes
from sbq123.common.workflow.provenance_fields import required_text, timestamp


def read_request(key):
    return {"type": "request", "tool": "read", "arguments": {"id": key}}


def case_ref(case):
    return {"path": str(case.path), "sha256": case.digest}


def project_digest(kind, source_id):
    record = project_document(kind, source_id)
    if record is None:
        raise Blocked("Missing independently reviewed project evidence: " + source_id)
    return record[1]


def link_evidence(state, params):
    fields(params, "kind", "id", "sha256")
    kind, source = identifier(params["kind"]), string(params["id"])
    key = f"project/{kind}/{source}"
    digest = require_sha256(params["sha256"], label="project evidence")
    if project_digest(kind, source) != digest or state["evidence"].get(key, digest) != digest:
        raise Blocked("Project evidence digest differs from its binding")
    state["project_sources"][key] = {"kind": kind, "id": source}
    state["evidence"][key] = digest
    return key


def verify_ref(state, case, key):
    src = state["project_sources"].get(key)
    observation = ({"sha256": project_digest(src["kind"], src["id"])} if src
                   else case.execute(read_request(key)))
    if observation["sha256"] != state["evidence"][key]:
        raise Blocked("Changed evidence: " + key)
    return observation


def validate_refs(state, case, keys):
    for key in sorted(set(keys)):
        verify_ref(state, case, key)


def evidence_basis(state, direct, requirements):
    refs = set(direct)
    for requirement in requirements:
        finding = state["assessed"].get(requirement, {})
        for side in ("met", "unmet", "unknown"):
            refs.update(finding.get(side, []))
    return sorted(refs)


def task_evidence(state, key):
    if key not in state["tasks"]:
        raise ValueError("Unknown research task")
    task = state["tasks"][key]
    options = task.get("director", {})
    focus = options.get("inputs", {}).get("focus", [])
    tested = [options["investigation"]["observable"]] if "investigation" in options else []
    return evidence_basis(state, task["identity"]["evidence"], task["requirements"] + focus + tested)


def rows(state, output_issues=None):
    result = {}
    if output_issues is None:
        output_issues = state.get("output_issues", {})
    for key, task in state["tasks"].items():
        row = session_tasks.view(task, state["tasks"])
        for name in ("attempts", "dispatch_rejections"):
            if name in row:
                row[name] = copy.deepcopy(row[name])
        row["evidence_basis"] = {ref: state["evidence"][ref] for ref in task_evidence(state, key)}
        row["stale_evidence"] = sorted(row["evidence_basis"].keys() & state["evidence_issues"].keys())
        if row["stale_evidence"] and row["status"] in ("proposed", "ready"):
            row["status"] = "blocked"
        if "director" in row and key in output_issues:
            row["output_issue"] = output_issues[key]
        if task.get("attempts") and task["attempts"][-1]["result"]:
            handoff = task["attempts"][-1]["result"]
            row["specialist_feedback"] = {name: handoff[name] for name in (
                "execution_id", "kind", "output_validation_status", "scientific_status", "failure", "uncertainty")}
            if handoff["data"] is not None:
                row["specialist_feedback"]["findings"] = handoff["data"]
        elif task.get("dispatch_rejections"):
            row["specialist_feedback"] = task["dispatch_rejections"][-1]
        decision = state["decisions"].get(key)
        if decision:
            row["decision"] = copy.deepcopy(decision)
            for h in row["decision"]["hypotheses"].values():
                review = state["rejections"].get(key, {}).get(h["id"])
                if review:
                    h.update(evidence_status=h["status"], status="rejected", rejection=review)
        result[key] = row
    if state.get("director_budget"):
        director_plan.annotate(state, result)
        reasoning.annotate_retired_tasks(state, result)
    return result


def questions(tasks):
    return [row["decision"]["would_change"] for _, row in sorted(tasks.items())
            if "decision" in row and row["phase"] not in session_tasks.TERMINAL]


def revision(state, before, reason, evidence, details=None):
    after = rows(state)
    state["open_questions"] = questions(after)
    transient_fields = {"attempts", "dispatch_rejections"}
    changed = {k: {field: value for field, value in v.items() if field not in transient_fields}
               for k, v in after.items() if before.get(k) != v}
    if not changed:
        return
    version = state["plan_version"]
    state["plan_version"] += 1
    state["history"].append({"previous_version": version, "new_version": version + 1, "reason": string(reason),
                             "triggering_evidence": evidence, "changed_tasks": sorted(changed),
                             "preserved_tasks": sorted(after.keys() - changed.keys()),
                             "superseded_tasks": [k for k in changed if changed[k]["phase"] == "superseded"
                                                  and before.get(k, {}).get("phase") != "superseded"],
                             "changes": changed, "decision_details": details})


def create(path, filename, scope):
    case = Case(filename)
    if not case.planning:
        raise ValueError("A persistent session requires an adaptive case")
    state = dict(schema_version=session_store.SCHEMA, session_id=str(uuid4()), generation=0, status="active",
                 goal=case.goal, scope=string(scope), case=case_ref(case), case_history=[case_ref(case)],
                 tasks={}, evidence_issues={}, evidence={}, project_sources={}, read_order=[], batch=0, assessed={}, decisions={}, rejections={},
                 plan_version=0, history=[], open_questions=[], limitations=[
                     "Synthetic research planning only. Scientific qualification remains with the owning module."],
                 checkpoints=[])
    if case.director_budget is not None:
        if case.tasks:
            raise ValueError("A Director task-plan case starts with the research objective, not preassigned tasks")
        state["director_budget"] = case.director_budget
        if case.reasoning is not None:
            state["research_question"] = case.reasoning["question_id"]
        state["limitations"] = ["Research planning only. Owning modules retain scientific and execution authority."]
        director_plan.advance_batch(state, case)
    for key, objective in case.tasks.items():
        actual = session_tasks.add(state["tasks"], dict(id=key, objective=objective, method="adaptive_planning",
                                   scope=scope, conditions={}, evidence=[], depends_on=[],
                                   requirements=case.planning["dependencies"][key]), {}, case.planning["requirements"])
        if actual != key:
            raise ValueError("Case contains duplicate research identities")
    revision(state, {}, "Open research tasks for the registered case", {"case": case.digest})
    session_store.create(path, state)
    return state


def inspect(path, version=None):
    state = session_store.inspect(path)
    if version is None:
        if state.get("director_budget"):
            state["output_issues"] = director_output_issues(state)
        effective = rows(state)
        if state.get("research_question"):
            state["reasoning"] = research_snapshot(state)
        del state["decisions"]
        if state.get("director_budget"):
            state["director_plan"] = director_plan.schedule(effective, state["director_budget"])
        return dict(state, tasks=effective)
    tasks = version_tasks(state, version)
    return {"session_id": state["session_id"], "plan_version": version, "tasks": tasks,
            "open_questions": questions(tasks)}


def version_tasks(state, version):
    if type(version) is not int or not 1 <= version <= state["plan_version"]:
        raise ValueError("Unknown plan version")
    tasks = {}
    for change in state["history"][:version]:
        tasks.update(change["changes"])
    return tasks


def restore_plan(state, case, args):
    fields(args, "version", "tasks")
    old = version_tasks(state, args["version"])
    keys = ids(args["tasks"], old)
    if not keys:
        raise ValueError("Specify which research tasks to restore")
    current = rows(state)
    decided = {ref for batch in case.planning["batches"][:state["batch"]] for ref in batch}
    pending = set(state["read_order"]) - decided
    pending_scopes = {scope for ref in pending for scope in case.execute(read_request(ref))["findings"]}
    trigger = {}
    # Check every selected task before changing any dependency edges.
    for key in keys:
        target, now = old[key], current[key]
        if now["phase"] in session_tasks.TERMINAL | {"running"}:
            raise Blocked("Cannot restore a plan over running or closed work")
        if (target["evidence_basis"] != now["evidence_basis"] or now["stale_evidence"]
                or pending_scopes.intersection(now["requirements"])):
            raise Blocked("Historical plan has a different evidence basis")
        validate_refs(state, case, target["evidence_basis"])
        trigger.update(target["evidence_basis"])
        previous = target.get("decision", {}).get("hypotheses", {})
        latest = now.get("decision", {}).get("hypotheses", {})
        if not latest.keys() <= previous.keys() or any(
                h.get("rejection") != previous[k].get("rejection") for k, h in latest.items()):
            raise Blocked("Historical plan would discard a hypothesis or reviewer disposition")
        if any(state["tasks"][dep]["phase"] == "superseded" for dep in target["depends_on"]):
            raise Blocked("Historical prerequisite has been superseded")
    for key in keys:
        target = old[key]
        state["tasks"][key]["depends_on"] = list(target["depends_on"])
        if "decision" in target:
            decision = copy.deepcopy(target["decision"])
            for h in decision["hypotheses"].values():
                if "rejection" in h:
                    del h["rejection"]
                    h["status"] = h.pop("evidence_status")
            state["decisions"][key] = decision
    session_tasks.validate_graph(state["tasks"])
    return trigger


def checked_case(state):
    case = Case(state["case"]["path"])
    if case.digest != state["case"]["sha256"]:
        raise Blocked("Case manifest changed")
    return case


def hydrate(state, case):
    research = initial(case)
    active = {k: t for k, t in state["tasks"].items() if t["requirements"] and t["phase"] not in session_tasks.TERMINAL}
    batch = state["batch"]
    new_tasks = active.keys() - state["decisions"].keys()
    backfill = bool(batch and new_tasks and (case.kind == "synthetic" or batch == len(research["batches"])))
    if backfill:
        # Give new tasks their first assessment using only the last decided evidence window.
        active = {k: active[k] for k in sorted(new_tasks)}
        research["batches"] = research["batches"][:batch]
    visible = {key for group in research["batches"] for key in group}
    for key in state["read_order"]:
        if key in visible:
            obs = case.execute(read_request(key))
            if obs["sha256"] != state["evidence"][key]:
                raise Blocked("Previously observed evidence changed: " + key)
            observe(research, obs)
    research.update(tasks={k: t["identity"]["objective"] for k, t in active.items()},
                    dependencies={k: t["requirements"] for k, t in active.items()},
                    decisions={k: copy.deepcopy(state["decisions"][k]) for k in active if k in state["decisions"]},
                    assessed={} if backfill else copy.deepcopy(state["assessed"]),
                    batch=batch - 1 if backfill else batch, version=state["plan_version"], backfill=backfill)
    return research


def accept_message(state, case, research, reply, reason, transport=None):
    if research["batch"] >= len(research["batches"]):
        raise Blocked("All current evidence batches have decisions")
    before = rows(state)
    if isinstance(reply, dict) and reply.get("type") == "decision":
        for key in planning.context(research)["affected"]:
            validate_refs(state, case, state["tasks"][key]["identity"]["evidence"])
    done = handle_proposal(research, reply)
    if done is None:
        obs = read_requested(case, research, reply)
        key = obs.get("id")
        if key and key not in state["evidence"]:
            state["evidence"][key] = obs["sha256"]
            state["read_order"].append(key)
        result = {"observed": key, "ids": obs.get("ids")}  # Document contents stay at their source.
    else:
        patch = research["revisions"][-1]
        state["decisions"].update(research["decisions"])
        if not research["backfill"]:
            state.update(assessed=research["assessed"], batch=research["batch"])
        else:
            patch["trigger"] = {k: digest for row in patch["changes"].values()
                                for k, digest in row["evidence_sha256"].items()}
        rationale = " ".join(f"{key}: {row['rationale']}" for key, row in patch["changes"].items())
        revision(state, before, reason, patch["trigger"], {"rationale": rationale, **{k: patch[k] for k in
                 ("changed_hypotheses", "invalidated_prerequisites")}})
        result = {"batch": patch["batch"], "changed_tasks": patch["changed_tasks"], "all_batches_decided": state["batch"] == len(case.planning["batches"])}
    state["checkpoints"].append({"action": reply["type"], "result": result, "reason": reason,
                                 "response_sha256": sha256_json(reply), "transport": transport})
    return result


def extend_case(state, case, filename):
    new = Case(filename)
    if (not new.planning or new.goal != case.goal or new.tasks != case.tasks
            or new.director_budget != case.director_budget or new.reasoning != case.reasoning):
        raise ValueError("Case update changes the research goal or initial tasks")
    if case.kind == "scoped_research" and (new.kind != case.kind or new.question != case.question):
        raise ValueError("Case update changes the scoped research question")
    if new.experiment != case.experiment:
        if (not case.experiment or not new.experiment
                or new.experiment["specimen"] != case.experiment["specimen"]):
            raise ValueError("Case update changes the experimental specimen")
        previous = inventory(case.source_path, case.experiment)
        amended_book = inventory(new.source_path, new.experiment)
        if any(amended_book.get(key) != row for key, row in previous.items()):
            raise ValueError("Case update changes a reviewed characterization identity")
    if new.planning["dependencies"] != case.planning["dependencies"]:
        raise ValueError("Case update changes existing research dependencies")
    requirements = case.planning["requirements"]
    amended = new.planning["requirements"]
    if any(amended.get(k) != v for k, v in requirements.items()) or (
            new.kind == "synthetic" and amended != requirements):
        raise ValueError("Case update changes existing research requirements")
    batches = case.planning["batches"]
    if new.planning["batches"][:len(batches)] != batches or len(new.planning["batches"]) <= len(batches):
        raise ValueError("Expected appended evidence batches")
    if any(new.entries.get(k) != v for k, v in case.entries.items()):
        raise ValueError("Existing evidence identity changed")
    # A relocated manifest must resolve all already-consumed IDs to the same bytes.
    validate_refs(state, new, state["read_order"])
    state["case"] = case_ref(new)
    state["case_history"].append(state["case"])
    if state.get("director_budget"):
        director_plan.advance_batch(state, new)


def registry_observation(task, params):
    fields(params, "registry", "job_record_id", "status_event_id")
    calculation_id = required_text(task.get("calculation_id"), "Registry calculation identity")
    path = Path(string(params["registry"])).resolve(strict=True)
    job_id = required_text(params["job_record_id"], "job identity")
    if type(params["status_event_id"]) is not int:
        raise ValueError("Expected integer registry event ID")
    with session_store.connection(path, "ro") as db:
        row = db.execute("""
            SELECT j.calculation_id, h.status_event_id, h.scheduler_status, h.checked_at
            FROM jobs j JOIN job_status_history h ON h.job_record_id=j.job_record_id
            WHERE j.job_record_id=? ORDER BY h.status_event_id DESC LIMIT 1
        """, (job_id,)).fetchone()
    if not row or row[:2] != (calculation_id, params["status_event_id"]):
        raise Blocked("Calculation/job identity or latest registry observation differs")
    timestamp(row[3], "Registry observation")
    status = {"RUN": "running", "RUNNING": "running", "DONE": "finished",
              "EXIT": "failed", "FAILED": "failed", "CANCELLED": "cancelled"}.get(row[2], "unknown")
    return dict(authority="calculation_registry", registry=str(path), job_record_id=job_id, status_event_id=row[1], sha256=sha256_json(list(row)),
                source_id=job_id, status=status)


def execution_observation(task, key, params):
    if not isinstance(params, dict):
        raise ValueError("Expected an execution observation object")
    if "authority" in params:
        expected = "calculation_registry" if "registry" in params else "operator_receipt"
        if params["authority"] != expected:
            raise ValueError("Execution authority does not match its reference")
        params = {k: v for k, v in params.items() if k != "authority"}
    previous = task["execution"]
    if isinstance(previous, dict) and ("registry" in previous or previous.get("authority") == "calculation_registry"):
        if "registry" not in params:
            raise Blocked("Execution observation belongs to another registry job")
        for field in ("registry", "job_record_id"):
            pinned = previous.get(field)
            if isinstance(pinned, str) and pinned.strip():
                value = string(params.get(field))
                same = Path(value).resolve() == Path(pinned) if field == "registry" else value == pinned
                if not same:
                    raise Blocked("Execution observation belongs to another registry job")
    if "registry" in params:
        return registry_observation(task, params)
    fields(params, "path", "sha256")
    path = Path(string(params["path"])).resolve(strict=True)
    data = bounded_bytes(path)
    digest = sha256_bytes(data)
    if digest != require_sha256(params["sha256"], label="execution observation"):
        raise Blocked("Execution observation changed")
    doc = fields(decode(data), "source_id", "subject", "status")
    if doc["subject"] != (task["calculation_id"] or key):
        raise ValueError("Execution observation belongs to another subject")
    if doc["status"] not in ("unknown", "running", "finished", "failed", "cancelled"):
        raise ValueError("Invalid owner-reported execution status")
    return {"authority": "operator_receipt", "path": str(path), "sha256": digest, "source_id": required_text(doc["source_id"], "execution observation"), "status": doc["status"]}


# Persisted schema 1 had two disjoint observation shapes before authority was explicit.
OBSERVATION_KEYS = {"calculation_registry": ("registry", "job_record_id", "status_event_id"),
                    "operator_receipt": ("path", "sha256")}


def observation_authority(task):
    entry = task["execution"]
    if not isinstance(entry, dict):
        raise ValueError("Expected a stored execution observation object")
    for authority, keys in OBSERVATION_KEYS.items():
        if entry.get("authority", authority) == authority and (
            entry.keys() - {"authority"} == {*keys, "source_id", "sha256", "status"}
        ):
            if authority == "calculation_registry":
                required_text(task.get("calculation_id"), "Registry calculation identity")
            return authority
    raise Blocked("Unknown or inconsistent execution authority; reconcile explicitly")


def verify_execution(task, key):
    entry = task["execution"]
    if entry is not None:
        authority = observation_authority(task)
        current = execution_observation(task, key, {k: entry[k] for k in OBSERVATION_KEYS[authority]})
        if current != {**entry, "authority": authority}:
            raise Blocked("Execution observation no longer matches checkpoint")


def validate_proposal_evidence(state, case, drafts):
    validate_refs(state, case, (ref for draft in drafts
                                for ref in evidence_basis(state, draft["evidence"],
                                    draft["requirements"] + draft.get("method_inputs", {}).get("focus", [])
                               + ([draft["method_inputs"]["investigation"]["observable"]]
                                  if "investigation" in draft.get("method_inputs", {}) else []))))


def director_message(state, case, reply, transport=None):
    if not isinstance(reply, dict):
        raise ValueError("Expected a Director message")
    before = rows(state)
    if reply.get("type") in ("hypothesis_review", "investigate"):
        return research_message(state, case, reply, before, transport)
    if reply.get("type") == "task_plan":
        if state.get("research_question"):
            reserved = state["decisions"].get(reasoning.key(state), {}).get("investigations", {})
            if isinstance(reply.get("tasks"), list) and any(isinstance(row, dict) and row.get("id") in reserved
                                                         for row in reply["tasks"]):
                raise Blocked("Registered investigations use the investigation message")
        reason, created = director_plan.proposal(
            state, case, reply, lambda drafts: validate_proposal_evidence(state, case, drafts))
        refs = {ref for key in created for ref in task_evidence(state, key)}
        outcome = {"created": created}
    elif reply.get("type") == "request":
        from .contracts import message
        message(reply)
        if reply["tool"] == "list":
            return {"ids": sorted(state["evidence"])}
        key = reply["arguments"]["id"]
        if key in state["evidence"]:
            validate_refs(state, case, [key])
            return {"observed": key}
        batches = case.planning["batches"]
        visible = batches[state["batch"]] if state["batch"] < len(batches) else ()
        observation = case.execute(reply, visible)
        director_plan.register_observation(state, case, key, observation)
        reason, refs, outcome = "Read registered evidence", {key}, {"observed": key}
    else:
        raise ValueError("Expected a Director task plan or registered evidence read")
    revision(state, before, reason, {ref: state["evidence"][ref] for ref in sorted(refs)})
    checked = director_plan.schedule(rows(state, director_output_issues(state)), state["director_budget"])
    if reply["type"] == "request" or outcome["created"]:
        state["checkpoints"].append({"action": reply["type"], "result": outcome, "reason": reason,
                                     "response_sha256": sha256_json(reply), "transport": transport})
    if state.get("research_question"):
        research_snapshot(state, case, record=True)
    return dict(outcome, **checked)


def research_snapshot(state, case=None, *, record=False, reason="Reassess current question evidence"):
    if not state.get("research_question"):
        return None
    saved = state["decisions"].get(reasoning.key(state))
    if not saved:
        return {"question_id": state["research_question"], "hypotheses": {}, "ranking": [],
                "decision": {"action": "propose_hypotheses"}}

    def check_task(task):
        verify_director_prerequisites(state, case, task)
        verify_director_output(state, task)

    try:
        case = case if case is not None else checked_case(state)
        view = reasoning.snapshot(state, case, lambda ref: verify_ref(state, case, ref), check_task)
    except (Blocked, OSError, ValueError) as exc:
        view = {"question_id": state["research_question"], "state": "evidence_unavailable",
                "decision": {"action": "request_current_evidence", "reason": str(exc)}}
    previous = saved.get("current")
    number = saved.get("version", 0)
    if record and previous != view:
        number += 1
        saved.update(current=view, version=number)
        state["checkpoints"].append({"action": "hypothesis_reassessment", "question_id": view["question_id"],
                                     "version": number, "reason": reason, "result": view,
                                     "plan_version": state["plan_version"]})
    return dict(view, recorded_version=number, current_is_recorded=saved.get("current") == view)


def research_message(state, case, reply, before, transport):
    if not state.get("research_question"):
        raise Blocked("Reasoning messages require an opted-in Director case")
    if reply["type"] == "hypothesis_review":
        reason = reasoning.admit(state, case, reply, lambda refs: validate_refs(state, case, refs))
        created = []
    else:
        fields(reply, "type", "id")
        view = research_snapshot(state, case)
        if "ranking" not in view:
            raise Blocked("Investigations require current question evidence")
        drafts, bindings = reasoning.generate(state, view, reply["id"])
        reason = "Materialize a question-scoped investigation"
        created = []
        if drafts:
            _, created = director_plan.proposal(
                state, case, {"type": "task_plan", "reason": reason, "tasks": drafts},
                lambda rows: validate_proposal_evidence(state, case, rows), bindings)
    evidence = {ref: state["evidence"][ref] for task in created for ref in task_evidence(state, task)}
    revision(state, before, reason, evidence)
    prior = state["decisions"].get(reasoning.key(state), {}).get("version")
    current = research_snapshot(state, case, record=True, reason=reason)
    if created or prior != current.get("recorded_version"):
        state["checkpoints"].append({"action": reply["type"], "reason": reason, "result": created,
                                     "response_sha256": sha256_json(reply), "transport": transport,
                                     "plan_version": state["plan_version"]})
    return {"created": created, "question_id": state["research_question"], "decision": current["decision"]}


def verify_director_output(state, key):
    task = state["tasks"][key]
    if "validated_outputs" not in task:
        raise Blocked(f"Director task {key} lacks validated planned outputs")
    try:
        if task.get("attempts"):
            from .execution_engine import verify_output
            verify_output(state, key)
        else:
            director_plan.output_binding(state["session_id"], task, key, task["validated_outputs"])
    except (OSError, ValueError, Blocked) as exc:
        raise Blocked(f"Director task {key}: {exc}") from exc


def director_output_issues(state):
    issues = {}
    for key, task in state["tasks"].items():
        if "director" in task and task["phase"] == "completed":
            try:
                verify_director_output(state, key)
            except Blocked as exc:
                issues[key] = str(exc)
    return issues


def verify_director_prerequisites(state, case, key):
    """Recheck the current scope and inherited inputs under the session transaction."""
    tasks = state["tasks"]
    unverified, visited, refs = [key], set(), set()
    while unverified:
        dep = unverified.pop()
        if dep in visited:
            continue
        visited.add(dep)
        task = tasks[dep]
        binding = task.get("director", {}).get("investigation")
        if binding:
            reasoning.verify_task_definition(state, task, binding)
        if dep != key and task["phase"] != "completed":
            raise Blocked("Planned prerequisite is incomplete: " + dep)
        missing = director_plan.missing_inputs(state, task)
        if missing:
            blockers = ", ".join(f"{name}={status}" for name, status in sorted(missing.items()))
            raise Blocked(f"Director task {dep} has unresolved requirements: {blockers}")
        refs.update(task_evidence(state, dep))
        if dep != key and "director" in task:
            verify_director_output(state, dep)
        unverified.extend(task["depends_on"])
    validate_refs(state, case, refs)
    stale = sorted(refs.intersection(state["evidence_issues"]))
    if stale:
        raise Blocked("Task sources require reconciliation: " + ", ".join(stale))


def start_director_task(state, case, task, key, target):
    if director_plan.METHODS[task["identity"]["method"]][1]:
        raise Blocked("Planned production task requires existing authorization")
    verify_director_prerequisites(state, case, key)
    if target == "running":
        effective = rows(state, director_output_issues(state))
        wave = director_plan.schedule(effective, state["director_budget"])["parallel_now"]
        if key not in wave:
            raise Blocked("Planned task exceeds the current local resource wave")
        if task["phase"] in ("proposed", "blocked", "awaiting_approval"):
            session_tasks.transition(state["tasks"], key, "ready", None)


def reconcile_task(state, case, task, key, args):
    expected = ("outputs",) if "director" in task and "outputs" in args else ()
    fields(args, "task", "observation", *expected)
    if task["phase"] != "running":
        raise ValueError("Reconciliation requires running work")
    obs = execution_observation(task, key, args["observation"])
    if "director" in task and obs["status"] == "finished":
        if "outputs" not in args:
            raise Blocked("Finished execution needs the expected planned outputs")
        verify_director_prerequisites(state, case, key)
        task["validated_outputs"] = director_plan.output_binding(state["session_id"], task, key, args["outputs"])
    elif expected:
        raise ValueError("Outputs are accepted only with a finished observation")
    else:
        task.pop("validated_outputs", None)
    task.update(execution=obs, reconciliation_required=obs["status"] == "unknown")


def transition_task(state, case, task, key, args, reason):
    fields(args, "task", "to", "calculation_id")
    verify_execution(task, key)
    target = args["to"]
    if "director" in task:
        if args["calculation_id"] is not None:
            raise Blocked("A planning task cannot bind or launch a calculation")
        if target in ("ready", "running"):
            start_director_task(state, case, task, key, target)
        if target == "completed":
            verify_director_prerequisites(state, case, key)
            verify_director_output(state, key)
    session_tasks.transition(state["tasks"], key, target, args["calculation_id"])
    if "director" in task and target == "failed":
        task["failure_reason"] = string(reason)


def task_command(state, op, args, case, reason=None):
    tasks = state["tasks"]
    if op == "add-task":
        if state.get("director_budget"):
            raise Blocked("Use the Director task-plan message for this session")
        return session_tasks.add(tasks, args, state["evidence"], case.planning["requirements"])
    key = identifier(args.get("task"))
    if key not in tasks:
        raise ValueError("Unknown research task")
    task = tasks[key]
    if op in ("transition", "reconcile") and (task.get("attempts") or "inputs" in task.get("director", {})):
        raise Blocked("Local Specialist attempts use the Director execution lifecycle")
    if op == "dependencies":
        fields(args, "task", "depends_on")
        session_tasks.dependencies(tasks, key, args["depends_on"])
    elif op == "transition":
        transition_task(state, case, task, key, args, reason)
    elif op == "supersede":
        fields(args, "task", "replacement")
        replacement = identifier(args["replacement"])
        if replacement not in tasks:
            raise ValueError("Unknown replacement")
        session_tasks.supersede(tasks, key, replacement)
    elif op == "reconcile":
        reconcile_task(state, case, task, key, args)
    elif op == "reject-hypothesis":
        fields(args, "task", "hypothesis", "reviewer", "reason", "evidence")
        hid = identifier(args["hypothesis"])
        hypothesis = state["decisions"].get(key, {}).get("hypotheses", {}).get(hid)
        if not hypothesis:
            raise ValueError("Unknown hypothesis")
        scoped = set(hypothesis["supporting"] + hypothesis["contradicting"])
        refs = ids(args["evidence"], scoped)
        if not refs:
            raise ValueError("A reviewer disposition needs scoped evidence")
        state["rejections"].setdefault(key, {})[hid] = {
            "reviewer": string(args["reviewer"]), "reason": string(args["reason"]),
            "evidence": {ref: state["evidence"][ref] for ref in refs}}
    else:
        raise ValueError("Unknown session operation")
    return key
