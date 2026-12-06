"""Question-scoped competition in the existing Research Session decision map."""
from itertools import combinations
from math import isfinite

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_json
from sbq123.common.evidence.trust import project_document
from . import director_plan, session_tasks, specialist_execution
from .contracts import Blocked, fields, identifier, string, strings
from .planning_contract import hypothesis_status, ids

INSTRUCTIONS = """
A reasoning-enabled Director case accepts {"type":"hypothesis_review","reason":...,
"hypotheses":[...],"investigations":[...]} and {"type":"investigate","id":null}.
Use all hypothesis_fields and investigation_fields exactly once for each row. Use
"replaces": null for a new row. assumptions and failure_modes are arrays of text strings.
Use reasoning_contract and reasoning_case.observables for the remaining field values. In each hypothesis,
predictions maps observable IDs to "met" or "unmet". falsification_conditions is a nonempty
array of those prediction IDs in the hypothesis scope. Explain scientific counterexamples
in the description, assumptions or uncertainty fields. An investigation targets only
hypotheses that predict its observable. See execution_inputs for Specialist input fields.
For an evidence review, inputs.focus is an array of requirement IDs. For an external
request, give empty inputs and never use the request as an executable dependency.
Observations, decisions, versions and authority are host-owned.
If reasoning_case.propose_observables is true, declare new observable designs in a top-level
"observables" array on hypothesis_review. Use all observable_fields and exact format in
observable_design. Examples and measurements in the designs are prospective. Reuse an ID only
if its definition is unchanged. Use a new ID for a different method, control or contrast.
Use a new ID and replaces to revise an identity. Do not infer mechanism from coordinates.
Null investigate selects the highest-ranked ready local test. A named production test
only adds an awaiting-approval intention. External routes are requests, not executable tools.
"""
HYPOTHESIS_FIELDS = ("id", "description", "scope", "assumptions", "predictions",
                     "falsification_conditions", "uncertainty", "replaces")
STUDY_FIELDS = ("id", "observable", "targets", "route", "objective", "requires", "depends_on",
                "evidence", "inputs", "cost", "resource_units", "uncertainty", "failure_modes", "replaces")
SCOPES = ("geometry", "mechanism", "kinetics", "sample")
OUTCOMES = ("met", "unmet")
COST = ("low", "medium", "high")
ROUTES = {
    "geometry_review": "review_geometry", "evidence_review": "review_evidence", "kinetic_intake": "review_kinetics",
    "evidence_analysis": "analyze_evidence", "kinetic_analysis": "analyze_kinetics",
    "adsorption": "calculate_atomistic", "transition_state": "calculate_atomistic",
    "charge_transfer": "calculate_atomistic", "mkm": "calculate_kinetics", "kmc": "calculate_kinetics",
    "literature_retrieval": None, "characterization": None, "experimental_measurement": None,
}
METRICS = ("minimum_adsorbate_lattice_A", "single_declared_angle_deg")
OBSERVABLE_FIELDS = ("id", "scope", "variable", "contrast", "method", "controls", "criterion")


def observable_design(row):
    fields(row, *OBSERVABLE_FIELDS)
    identifier(row["id"])
    if row["scope"] not in SCOPES:
        raise ValueError("Unknown observable scope")
    for name in ("variable", "contrast", "method"):
        string(row[name])
    if not 1 <= len(strings(row["controls"])) <= 8:
        raise ValueError("State one to eight scientific controls")
    criterion = fields(row["criterion"], "comparison", "threshold", "unit")
    if (criterion["comparison"] not in ("at_most", "at_least")
            or type(criterion["threshold"]) not in (int, float)
            or not -1e100 <= criterion["threshold"] <= 1e100):
        raise ValueError("Declare a bounded numerical comparison criterion")
    string(criterion["unit"])
    return row


def manifest(spec, requirements):
    fields(spec, "question_id", "observables", *(["propose_observables"] if "propose_observables" in spec else []))
    identifier(spec["question_id"])
    proposals = spec.get("propose_observables", False)
    if type(proposals) is not bool:
        raise ValueError("Expected a Boolean observable design option")
    catalog = spec["observables"]
    if not isinstance(catalog, dict) or not int(not proposals) <= len(catalog) <= 32 or not catalog.keys() <= requirements.keys():
        raise ValueError("Reasoning observables must use case requirement IDs")
    for rule in catalog.values():
        fields(rule, "scope", "description", "measurement")
        string(rule["description"])
        if rule["scope"] not in SCOPES:
            raise ValueError("Unknown observable scope")
        measurement = rule["measurement"]
        if measurement is not None:
            fields(measurement, "metric", "comparison", "threshold", "structure_sha256")
            require_sha256(measurement["structure_sha256"], label="observable configuration")
            limit = measurement["threshold"]
            if (rule["scope"] != "geometry" or measurement["metric"] not in METRICS
                    or measurement["comparison"] not in ("at_most", "at_least")
                    or type(limit) not in (int, float) or not isfinite(limit) or limit < 0
                    or (measurement["metric"] == "single_declared_angle_deg" and limit > 180)):
                raise ValueError("Invalid geometry measurement criterion")
    return spec


def contract():
    return {"hypothesis_fields": HYPOTHESIS_FIELDS, "investigation_fields": STUDY_FIELDS,
            "scopes": SCOPES, "routes": ROUTES, "predictions": "Map observable IDs to met or unmet",
            "cost": list(COST), "replaces": "Prior ID or null", "inputs": "Existing Specialist method inputs",
            "observable_fields": OBSERVABLE_FIELDS, "observable_design": {
                "scope": "Same scope as a hypothesis if this is its necessary prediction",
                "variable": "Measurable quantity", "contrast": "Conditions and comparator",
                "method": "How the measurement would be made", "controls": "Array of one to eight strings",
                "criterion": {"comparison": "at_most or at_least", "threshold": "finite number", "unit": "unit string"},
            }}


def key(state):
    return "question/" + state["research_question"]


def observable_catalog(case, proposed):
    owned = case.reasoning["observables"]
    return {**owned, **{
        name: {"scope": item["scope"], "description": item["variable"], "measurement": None, "design": item}
        for name, item in proposed.items()
    }}


def admit_observables(case, reply, saved):
    designs = dict(saved.get("observable_designs", {}))
    seen = set()
    for row in bounded_rows(reply.get("observables", []), 16):
        design = observable_design(row)
        name = design["id"]
        if (name in seen or name in case.planning["requirements"] or
                (name in designs and designs[name] != design)):
            raise Blocked("A changed observable design requires a new identity")
        designs[name] = design
        seen.add(name)
    if len(designs) + len(case.reasoning["observables"]) > 32:
        raise ValueError("Question observable budget exceeded")
    return designs


def bounded_rows(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"Expected up to {maximum} proposals")
    return value


def admit_hypothesis(row, spec):
    fields(row, *HYPOTHESIS_FIELDS)
    identifier(row["id"])
    string(row["description"])
    strings(row["assumptions"])
    string(row["uncertainty"])
    if row["scope"] not in SCOPES:
        raise ValueError("Unknown hypothesis scope")
    catalog = spec["observables"]
    predictions = row["predictions"]
    if not isinstance(predictions, dict) or not predictions or not predictions.keys() <= catalog.keys():
        raise ValueError("Predictions must address registered observables")
    if any(value not in OUTCOMES for value in predictions.values()):
        raise ValueError("Predictions must select a declared outcome")
    for condition in ids(row["falsification_conditions"], predictions):
        if catalog[condition]["scope"] != row["scope"]:
            raise ValueError("Falsification requires a necessary prediction in the hypothesis scope")
    if not row["falsification_conditions"]:
        raise ValueError("Declare at least one necessary prediction")
    if row["replaces"] is not None:
        identifier(row["replaces"])
    return row


def admit_study(row, state, case, hypotheses, catalog):
    fields(row, *STUDY_FIELDS)
    identifier(row["id"])
    string(row["objective"])
    string(row["uncertainty"])
    strings(row["failure_modes"])
    observable = row["observable"]
    targets = ids(row["targets"], hypotheses)
    if not targets or any(observable not in hypotheses[target]["predictions"] for target in targets):
        raise ValueError("Each investigation target needs a prediction on its observable")
    if row["route"] not in ROUTES or row["cost"] not in COST:
        raise ValueError("Unknown investigation route or qualitative cost")
    method = ROUTES[row["route"]]
    rule = catalog[observable]
    if method == "review_geometry" and rule["measurement"] is None:
        raise ValueError("Geometry review requires a case-defined measurement")
    inputs = specialist_execution.dispatch_inputs(method, row["inputs"])
    refs = ids(row["evidence"], state["evidence"])
    if "source" in inputs and inputs["source"]["evidence"] not in refs:
        raise Blocked("Study source must be bound by its declared evidence")
    ids(inputs.get("focus", []), case.planning["requirements"])
    ids(row["requires"], case.planning["requirements"])
    director_plan.integer(row["resource_units"], state["director_budget"]["resource_units"], "Investigation resource units")
    if row["replaces"] is not None:
        identifier(row["replaces"])
    return row


def immutable_proposals(existing, proposals, limit):
    result = dict(existing)
    seen = set()
    for proposal in proposals:
        name = proposal["id"]
        if name in seen or (name in existing and existing[name] != proposal):
            raise Blocked("A changed definition requires a new, unique identity")
        result[name] = proposal
        seen.add(name)
    replaced = {}
    for name, proposal in result.items():
        old = proposal["replaces"]
        if old is None:
            continue
        if old not in existing or name == old or old in replaced:
            raise Blocked("Replacement must refer to one established identity")
        if existing[old].get("scope") != proposal.get("scope"):
            raise Blocked("A replacement must preserve scientific scope")
        replaced[old] = name
    if len(result) > limit:
        raise ValueError("Question proposal budget exceeded")
    return result


def admit(state, case, reply, verify_refs):
    proposed = case.reasoning.get("propose_observables")
    fields(reply, "type", "reason", "hypotheses", "investigations",
           *(["observables"] if proposed and "observables" in reply else []))
    reason = string(reply["reason"])
    saved = state["decisions"].get(key(state), {})
    designs = admit_observables(case, reply, saved) if proposed else {}
    catalog = observable_catalog(case, designs)
    hypotheses = immutable_proposals(saved.get("hypotheses", {}), [
        admit_hypothesis(row, {"observables": catalog}) for row in bounded_rows(reply["hypotheses"], 16)], 24)
    if not hypotheses:
        raise ValueError("Register at least one hypothesis")
    studies = immutable_proposals(saved.get("investigations", {}), [
        admit_study(row, state, case, hypotheses, catalog) for row in bounded_rows(reply["investigations"], 24)], 32)
    verify_refs({ref for study in studies.values() for ref in study["evidence"]})
    validate_study_graph(state["tasks"], studies, saved.get("investigations", {}))
    state["decisions"][key(state)] = dict(saved, hypotheses=hypotheses, investigations=studies)
    if proposed:
        state["decisions"][key(state)]["observable_designs"] = designs
    return reason


def validate_study_graph(tasks, studies, existing):
    catalog = tasks.keys() | studies.keys()
    for name, study in studies.items():
        if name in tasks and name not in existing:
            raise Blocked("Investigation ID is already used by another research task")
        deps = ids(study["depends_on"], catalog)
        if any(dep in studies and ROUTES[studies[dep]["route"]] is None for dep in deps):
            raise ValueError("An external request cannot act as an executable prerequisite")
        old = study["replaces"]
        if old and name not in existing and old in tasks and tasks[old]["phase"] in ("running", "completed", "superseded"):
            raise Blocked("A running, accepted or already replaced investigation is protected")
    edges = {**{name: row["depends_on"] for name, row in studies.items()},
             **{name: row["depends_on"] for name, row in tasks.items()}}
    session_tasks.validate_graph({name: {"depends_on": deps} for name, deps in edges.items()})


def verify_task_definition(state, task, binding):
    saved = state["decisions"].get(key(state), {})
    studies = saved.get("investigations", {})
    study = studies.get(binding["study_id"])
    if study is None or sha256_json(study) != binding["investigation_sha256"]:
        raise Blocked("Investigation definition is no longer bound to its task")
    effective = director_plan.dependency_ids(state["tasks"], study["depends_on"])
    if effective != sorted(task["depends_on"]):
        raise Blocked("Investigation dependencies differ from the admitted test")


def retired_hypotheses(state):
    if not state.get("research_question"):
        return set()
    definitions = state["decisions"].get(key(state), {}).get("hypotheses", {})
    return {row["replaces"] for row in definitions.values() if row["replaces"]}


def targets_retired(targets, retired):
    return bool(targets) and retired.issuperset(targets)


def annotate_retired_tasks(state, rows):
    retired = retired_hypotheses(state)
    if not retired:
        return
    for row in rows.values():
        binding = row.get("director", {}).get("investigation", {})
        if row["status"] == "ready" and targets_retired(binding.get("hypotheses"), retired):
            row.update(status="blocked", investigation_issue="All targeted hypotheses were superseded")


def reference(source, digest, value, authority, **details):
    return dict(source=source, sha256=digest, value=value, authority=authority, **details)


def registered_observations(state, case, verify_ref, catalog):
    observations = {name: [] for name in catalog}
    stale = {}
    for source in state["read_order"]:
        try:
            record = verify_ref(source)
        except (Blocked, ValueError, OSError) as exc:
            stale[source] = str(exc)
            continue
        for name in record.get("findings", {}).keys() & catalog.keys():
            observations[name].append(reference(source, record["sha256"], record["findings"][name],
                                                "admitted_case", source_artifacts=[item["sha256"] for item in record.get("sources", [])]))
    for source, locator in sorted(state["project_sources"].items()):
        if locator["kind"] != "hypothesis_observation":
            continue
        try:
            result = project_document(locator["kind"], locator["id"])
            if result is None:
                raise Blocked("Independent observation is unavailable")
            doc, digest = result
            fields(doc, "schema", "question_id", "observable", "value")
            if (digest != state["evidence"][source] or doc["schema"] != "sbq123-hypothesis-observation/1"
                    or doc["question_id"] != case.reasoning["question_id"]
                    or doc["observable"] not in case.reasoning["observables"]
                    or doc["value"] not in OUTCOMES):
                raise Blocked("Pinned project observation does not match this question")
            observations[doc["observable"]].append(reference(source, digest, doc["value"], "independent_review"))
        except (Blocked, ValueError, OSError) as exc:
            stale[source] = str(exc)
    return observations, stale


def measured_value(data, rule):
    if rule["metric"] == "minimum_adsorbate_lattice_A":
        value = data["minimum_adsorbate_lattice_A"]
    else:
        angles = data["angles"]
        value = angles[0]["degrees"] if len(angles) == 1 else None
    if type(value) not in (int, float) or not isfinite(value):
        return None
    return value


def review_attempt(study, task, catalog, check_task, retired):
    if task is None:
        status = "TEST_SUPERSEDED" if targets_retired(study["targets"], retired) else "TEST_PROPOSED"
        return {"status": status}
    binding = task.get("director", {}).get("investigation", {})
    if binding.get("investigation_sha256") != sha256_json(study):
        return {"status": "TEST_STALE", "reason": "Task does not bind the admitted investigation"}
    phase = task["phase"]
    attempts = task.get("attempts", [])
    if phase != "completed":
        return pending_test(study, binding, phase, attempts, retired)
    if not attempts:
        return {"status": "TEST_STALE", "reason": "Completed investigation lacks a Specialist attempt"}

    # Validate the recorded handoff even if its original hypothesis targets have since retired.
    info = {"task": study["id"], "execution_id": attempts[-1]["execution_id"]}
    try:
        check_task(study["id"])
    except (Blocked, ValueError, OSError) as exc:
        return dict(info, status="TEST_STALE", reason=str(exc))
    result = attempts[-1]["result"]
    info.update(status="TEST_EXECUTED", sha256=task["validated_outputs"]["sha256"])
    measure = catalog[study["observable"]]["measurement"]
    if (study["route"] != "geometry_review" or result["kind"] != "geometry_review" or measure is None
            or result["data"]["disposition"] != "recommended_for_review"):
        return info
    if result["data"]["structure_sha256"] != measure["structure_sha256"]:
        return dict(info, measurement_status="OUT_OF_SCOPE")
    value = measured_value(result["data"], measure)
    if value is None:
        return info
    matched = value <= measure["threshold"] if measure["comparison"] == "at_most" else value >= measure["threshold"]
    obs = reference(study["id"], info["sha256"], "met" if matched else "unmet", "validated_geometry",
                    execution_id=info["execution_id"], measurement=dict(measure, value=value),
                    source_hashes=result["source_hashes"])
    return dict(info, observation=obs)


def pending_test(study, binding, phase, attempts, retired):
    flags = {"failed": "TEST_FAILED", "cancelled": "TEST_CANCELLED", "superseded": "TEST_SUPERSEDED",
             "running": "TEST_RUNNING"}
    status = flags.get(phase, "TEST_PROPOSED")
    if status == "TEST_RUNNING" and attempts and attempts[-1]["cancel_requested_at"] is not None:
        return {"status": "TEST_CANCELLATION_REQUESTED", "phase": phase,
                "execution_id": attempts[-1]["execution_id"]}
    if status == "TEST_PROPOSED" and targets_retired(binding["hypotheses"], retired):
        status = "TEST_SUPERSEDED"
    method = ROUTES[study["route"]]
    if status == "TEST_PROPOSED" and method is not None and director_plan.METHODS[method][1]:
        status = "TEST_AWAITING_APPROVAL"
    return {"status": status, "phase": phase}


def assess_hypothesis(definition, catalog, observations, previous, affected, successor):
    support, contrary, mismatches, missing, decisive = {}, {}, {}, [], []
    conflicting = []
    for name, expected in sorted(definition["predictions"].items()):
        refs = observations[name]
        positive = [item for item in refs if item["value"] == expected]
        negative = [item for item in refs if item["value"] not in (expected, "unknown")]
        support[name] = positive
        if (not positive and not negative) or (positive and negative):
            missing.append(name)
        if catalog[name]["scope"] != definition["scope"]:
            if negative:
                mismatches[name] = negative
            continue
        contrary[name] = negative
        if positive and negative:
            conflicting.append(name)
        if name in definition["falsification_conditions"] and not positive:
            decisive.extend(item for item in negative if item["authority"] != "admitted_case")
    has_counterevidence = any(contrary.values())
    status = hypothesis_status(any(support[name] for name in contrary), has_counterevidence)
    if conflicting:
        status = "contested"
    elif decisive:
        status = "falsified"
    if successor:
        status = "superseded"
    critique_status = ("HYPOTHESIS_FALSIFIED" if status == "falsified" else
                       "COUNTEREVIDENCE_FOUND" if has_counterevidence else
                       "INSUFFICIENT_EVIDENCE" if missing else "NO_COUNTEREVIDENCE_FOUND")
    result = dict(definition, status=status, supporting_evidence=support, contradicting_evidence=contrary,
                  out_of_scope_mismatches=mismatches, missing_evidence=missing,
                  falsifying_evidence=decisive, affected_tasks=affected,
                  superseded_by=successor, critique=critique_status)
    last = previous.get("version", 0)
    changed = result != {k: v for k, v in previous.items() if k != "version"}
    return dict(result, version=last + int(changed))


def compare_study(study, hypotheses, tests, state, catalog, stale, successor, invalid_dependencies):
    name = study["observable"]
    targets = [item for item in study["targets"] if hypotheses[item]["status"] not in ("falsified", "superseded")]
    predictions = {item: hypotheses[item]["predictions"][name] for item in study["targets"]}
    pairs = [[a, b] for a, b in combinations(targets, 2)
             if predictions[a] != predictions[b]]
    method = ROUTES[study["route"]]
    if "design" in catalog[name] and method in {"review_evidence", "review_kinetics"}:
        pairs = []
    issues = [ref for ref in study["evidence"] if ref in stale or ref in state["evidence_issues"]]
    blockers = [req for req in study["requires"] if state["assessed"].get(req, {}).get("status") != "met"]
    dependencies = [dep for dep in study["depends_on"]
                    if dep in invalid_dependencies or tests.get(dep, {}).get("status") == "TEST_STALE"]
    available = bool(targets and not successor and not issues and not blockers and not dependencies)
    if method in specialist_execution.SOURCE_METHODS and "source" not in study["inputs"]:
        blockers.append("missing_specialist_source")
        available = False
    production = method is not None and director_plan.METHODS[method][1]
    if production:
        blockers.append("AWAITING_APPROVAL")
    if method is None:
        blockers.append("external_evidence_required")
    test = tests[study["id"]]
    unexecuted = test["status"] in ("TEST_PROPOSED", "TEST_AWAITING_APPROVAL") and not (
        state["tasks"].get(study["id"], {}).get("attempts"))
    proposal_available = available and unexecuted
    ready = proposal_available and not production and method is not None and study["id"] not in state["tasks"]
    return dict(study, predictions=predictions, relevant_hypotheses=targets, discriminating_pairs=pairs,
                claim_being_tested=catalog[name]["description"],
                alternatives={target: [other for other in targets if other != target] for target in targets},
                falsification_criteria={target: ("unmet" if predictions[target] == "met" else "met")
                    for target in targets if name in hypotheses[target]["falsification_conditions"]},
                source_references={ref: state["evidence"][ref] for ref in study["evidence"]},
                information_gain="qualitative_only", ready=ready, proposal_available=proposal_available,
                blockers=blockers, stale_sources=issues, incomplete_dependencies=dependencies, test=test,
                superseded_by=successor, production=production)


def rank(study):
    return (not study["ready"], -len(study["discriminating_pairs"]), -len(study["relevant_hypotheses"]),
            COST.index(study["cost"]), study["resource_units"], study["id"])


def select_next(ranking, hypotheses, tests, stale):
    selected = next((item for item in ranking if item["ready"]), None)
    live = [item for item in hypotheses.values() if item["status"] not in ("superseded", "falsified")]
    available = [row for row in ranking if row["proposal_available"]]
    distinguishable = any(row["discriminating_pairs"] for row in available)
    if len(live) == 1 and sufficient(live[0]):
        selected = None
        action, reason = "review_supported_explanation", "Current evidence supports each necessary prediction within scope."
    elif selected:
        action = "run_investigation"
        reason = "Ranked ready tests by opposite-prediction pairs, hypotheses covered, ordinal cost and resource units."
    elif stale or needs_current_result(ranking, live):
        action, reason = "request_current_evidence", "An admitted observation or validated handoff is no longer current."
    elif any(awaiting_local_test(row) for row in ranking):
        action, reason = "await_investigation", "A local investigation is queued, running, or awaiting cancellation."
    elif any(row["relevant_hypotheses"] and not row["superseded_by"]
             and row["test"]["status"] in ("TEST_FAILED", "TEST_CANCELLED") for row in ranking):
        action, reason = "review_failed_investigation", "Review a failed test or request a replacement; it supplies no counterevidence."
    elif not live:
        action, reason = "revise_hypotheses", "No active explanation remains in the current question."
    elif len(live) > 1 and not distinguishable:
        action, reason = "request_information", "The declared tests do not separate the remaining predictions."
    else:
        action, reason = "request_information", "Current evidence does not settle the question."
    followup = next((row["id"] for row in available if ROUTES[row["route"]] is None), None)
    return {"action": action, "investigation": selected["id"] if selected else None,
            "recommended_followup": followup if action == "request_information" else None,
            "other_investigations": [row["id"] for row in available], "reason": reason,
            "distinguishable_by_proposals": distinguishable,
            "hypothesis_versions": {h["id"]: h["version"] for h in live},
            "uncertainty": {h["id"]: h["uncertainty"] for h in live},
            "evidence_references": {h["id"]: {
                "supports": sorted({item["source"] for refs in h["supporting_evidence"].values() for item in refs}),
                "contradicts": sorted({item["source"] for refs in h["contradicting_evidence"].values() for item in refs})}
                for h in live},
            "completed_tasks": {name: t["sha256"] for name, t in tests.items() if t["status"] == "TEST_EXECUTED"}}


def needs_current_result(ranking, hypotheses):
    relevant = {name for item in hypotheses for name in item["predictions"]}
    measured = {row["observable"] for row in ranking if "observation" in row["test"]}
    missing = relevant - measured
    return any(row["test"]["status"] == "TEST_STALE" and not row["superseded_by"]
               and row["observable"] in missing for row in ranking)


def awaiting_local_test(row):
    test = row["test"]
    if test["status"] in ("TEST_RUNNING", "TEST_CANCELLATION_REQUESTED"):
        return True
    return (test["status"] == "TEST_PROPOSED" and test.get("phase") in ("proposed", "ready")
            and bool(row["relevant_hypotheses"]) and not row["superseded_by"] and not (
                row["blockers"] or row["stale_sources"] or row["incomplete_dependencies"]))


def sufficient(hypothesis):
    return (hypothesis["status"] == "supported" and not hypothesis["missing_evidence"]
            and all(any(item["authority"] != "admitted_case" for item in hypothesis["supporting_evidence"][name])
                    for name in hypothesis["falsification_conditions"]))


def invalid_prerequisites(studies, tasks, check_task):
    invalid = set()
    for name in {dep for study in studies.values() for dep in study["depends_on"]}:
        task = tasks.get(name, {})
        if task.get("phase") != "completed" or not task.get("attempts"):
            invalid.add(name)
            continue
        try:
            check_task(name)
        except (Blocked, ValueError, OSError):
            invalid.add(name)
    return invalid


def pairwise_coverage(hypotheses, ranking):
    live = {name: row["predictions"] for name, row in hypotheses.items()
            if row["status"] not in ("superseded", "falsified")}
    proposed = {}
    for study in ranking:
        for pair in study["discriminating_pairs"]:
            proposed.setdefault(tuple(sorted(pair)), []).append(study)
    rows = []
    for left, right in combinations(sorted(live), 2):
        a, b = live[left], live[right]
        common = sorted(a.keys() & b.keys())
        opposed = {k: {left: a[k], right: b[k]} for k in common if a[k] != b[k]}
        matches = proposed.get((left, right), [])
        rows.append({"hypotheses": [left, right], "shared": {k: a[k] for k in common if a[k] == b[k]},
                     "opposed": opposed, "one_sided": {left: sorted(a.keys() - b.keys()),
                                                        right: sorted(b.keys() - a.keys())},
                     "investigations": [row["id"] for row in matches],
                     "current_proposals": [row["id"] for row in matches if row["proposal_available"]],
                     "ready_local": [row["id"] for row in matches if row["ready"]],
                     "matched_observations": [row["id"] for row in matches if "observation" in row["test"]]})
    return rows


def snapshot(state, case, verify_ref, check_task):
    saved = state["decisions"].get(key(state))
    if not saved:
        return {"question_id": state["research_question"], "hypotheses": {}, "ranking": [],
                "decision": {"action": "propose_hypotheses"}}
    catalog = observable_catalog(case, saved.get("observable_designs", {}))
    observations, stale = registered_observations(state, case, verify_ref, catalog)
    definitions, studies = saved["hypotheses"], saved["investigations"]
    successors = {h["replaces"]: name for name, h in definitions.items() if h["replaces"]}
    retired = set(successors)
    tests = {name: review_attempt(study, state["tasks"].get(name), catalog, check_task, retired)
             for name, study in sorted(studies.items())}
    for name, test in tests.items():
        if "observation" in test:
            observations[studies[name]["observable"]].append(test["observation"])
    prior = saved.get("current", {}).get("hypotheses", {})
    hypotheses = {name: assess_hypothesis(definition, catalog, observations, prior.get(name, {}),
                    sorted(study["id"] for study in studies.values()
                           if name in study["targets"] and study["id"] in state["tasks"]), successors.get(name))
                  for name, definition in definitions.items()}
    superseded = {study["replaces"]: name for name, study in studies.items() if study["replaces"]}
    invalid = invalid_prerequisites(studies, state["tasks"], check_task)
    ranking = sorted((compare_study(study, hypotheses, tests, state, catalog, stale, superseded.get(name), invalid)
                      for name, study in studies.items()), key=rank)
    view = {"question_id": state["research_question"], "hypotheses": hypotheses, "ranking": ranking,
            "observations": observations, "stale_evidence": stale, "decision": select_next(ranking, hypotheses, tests, stale)}
    if case.reasoning.get("propose_observables"):
        pairs = pairwise_coverage(hypotheses, ranking)
        view.update(observable_designs=saved.get("observable_designs", {}), hypothesis_pairs=pairs,
                    all_active_pairs_have_a_study=bool(pairs) and all(pair["investigations"] for pair in pairs))
    return view


def generate(state, view, requested):
    requested = view["decision"].get("investigation") if requested is None else identifier(requested)
    choices = {study["id"]: study for study in view["ranking"]}
    if requested is None:
        return [], {}
    chosen = choices.get(requested)
    if chosen is None:
        raise Blocked("Unknown investigation")
    if requested in state["tasks"]:
        return [], {}
    method = ROUTES[chosen["route"]]
    if (not method or not chosen["relevant_hypotheses"] or chosen["superseded_by"]
            or chosen["stale_sources"]):
        raise Blocked("Investigation is unavailable for task generation")
    if not chosen["production"] and not chosen["ready"]:
        raise Blocked("Local investigation requires current inputs and prerequisite tasks")
    if chosen["incomplete_dependencies"]:
        raise Blocked("Generate the prerequisite investigation first")
    binding = {"question_id": view["question_id"], "study_id": requested, "observable": chosen["observable"],
               "hypotheses": {h: {"version": view["hypotheses"][h]["version"], "expected": expected}
                              for h, expected in chosen["predictions"].items()},
               "investigation_sha256": sha256_json({k: chosen[k] for k in STUDY_FIELDS})}
    row = dict(id=requested, objective=chosen["objective"], method=method,
               role=director_plan.METHODS[method][0], depends_on=chosen["depends_on"], evidence=chosen["evidence"],
               requirements=chosen["requires"], outputs=["report"], priority=1, resource_units=chosen["resource_units"],
               reason="Question-scoped investigation selected from competing predictions", inputs=chosen["inputs"],
               replaces=chosen["replaces"] if chosen["replaces"] in state["tasks"] else None)
    return [row], {requested: binding}
