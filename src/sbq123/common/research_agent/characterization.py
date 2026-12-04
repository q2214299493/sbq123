"""Experimental characterization through the existing Research Case and Atomistic Strategy."""
from importlib.metadata import PackageNotFoundError, version
from itertools import combinations, product
from pathlib import Path
import json
import re
from shutil import rmtree

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json, write_json_exclusive
from .contracts import Blocked, decode, fields, identifier, string
from .experimental_evidence import admit, assess_relationship
from .tools import Case, bounded_bytes


def reviewed_measurement(raw, modality, p):
    from .measurement_images import number

    fields(p)
    doc = fields(decode(raw), "observable", "value", "uncertainty", "unit", "locator", "method")
    string(doc["locator"])
    string(doc["method"])
    allowed = {
        "xps": {"oxidation_state_fraction": "fraction", "oxygen_vacancy_fraction": "fraction"},
        "composition": {"oxygen_vacancy_fraction": "fraction"},
        "xafs": {"coordination_number": "count", "bond_length": "A", "oxidation_state_fraction": "fraction"},
        "raman": {"peak_position": "cm^-1"},
        "ftir": {"peak_position": "cm^-1"},
        "saed": {"interplanar_spacing": "A"},
        "bet": {"specific_surface_area": "m2/g", "pore_diameter": "nm"},
    }
    expected_unit = allowed[modality].get(string(doc["observable"]))
    if expected_unit is None or expected_unit != doc["unit"]:
        raise ValueError("Unrecognized reviewed modality/observable/units")
    if doc["observable"] == "oxygen_vacancy_fraction" and modality != "composition":
        raise Blocked("XPS alone cannot supply a quantitative oxygen-vacancy fraction; use a complementary reviewed record")
    hi = 1 if doc["unit"] == "fraction" else 1e6
    number(doc["value"], -1e-30, hi)
    number(doc["uncertainty"], 0, hi)
    return dict(method="reviewed_observable_import", observation=doc, scope="external measurement and method provenance")


def measures(acquisition, raw, settings):
    from .diffraction import xrd
    from .measurement_images import elemental, lattice, particles

    method = acquisition["modality"]
    representation = acquisition["representation"]
    if method in ("hrtem", "stem"):
        if representation not in ("published_figure", "instrument_data"):
            raise ValueError("Projected-period FFT requires a calibrated raster")
        result = lattice(raw, settings)
        if method == "stem":
            result.update(scope="projected STEM image periods and directions",
                          coordinate_reconstruction="unresolved",
                          interpretation_limit="Image contrast does not assign elements or recover atomic columns in depth")
        return result
    if method == "xrd":
        return xrd(raw, representation, settings)
    if method == "stem_eds":
        return elemental(raw, representation, settings)
    if method == "particle_size":
        return particles(raw, representation, settings)
    if representation != "reviewed_measurement":
        raise Blocked("This modality accepts a reviewed quantitative observation")
    return reviewed_measurement(raw, method, settings)


def constraints_for(key, modality, result):
    if modality in ("xrd", "hrtem", "stem"):
        rows = result["peaks"] if modality == "xrd" else result["fringes"]
        kind = "diffraction_spacing" if modality == "xrd" else "fringe_spacing"
        return {f"{key}/{i}": dict(kind=kind, value=row["d_A"], uncertainty=row["uncertainty_d_A"], units="A",
                                   **(dict(roi=row["roi"], normal_deg=row["projected_normal_deg"],
                                           uncertainty_normal_deg=row["uncertainty_projected_normal_deg"])
                                      if kind == "fringe_spacing" else
                                       {name: row[name] for name in ("reflection_family", "uncertainty_budget") if name in row}))
                for i, row in enumerate(rows) if "d_A" in row}
    if modality == "stem_eds":
        rows = result["thresholds"]
        return {f"{key}/0": dict(kind="element_distribution", value=[m["element"] for m in rows[0]["masks"]],
                                 scope=result["scope"], uncertainty=dict(registration_sigma_px=result["registration_sigma_px"],
                                                                         threshold_checks=rows),
                                 **({"unresolved_channels": result["unresolved_channels"]}
                                    if result.get("unresolved_channels") else {}))}
    if modality == "particle_size":
        sensitivity = 0
        if "fields" in result:
            threshold = result["threshold_sensitivity"]
            if threshold["status"] != "resolved":
                return {}
            sensitivity = max(abs(v - result["quantiles"][1]) for v in threshold["medians_nm"])
        return {f"{key}/0": dict(kind="particle_diameter", value=result["quantiles"][1], units="nm",
                                 uncertainty=max(result["sigma_per_object"]) + sensitivity,
                                 quantiles_nm=result["quantiles"], population_claim="unresolved_sampling_uncertainty")}
    row = result["observation"]
    return {f"{key}/0": dict(kind=row["observable"], value=row["value"], uncertainty=row["uncertainty"],
                             units=row["unit"], scope=result["scope"])}


def measurements(case, entries):
    if not isinstance(entries, dict) or not entries or len(entries) > 32:
        raise ValueError("Request 1–32 admitted quantitative measurements")
    seen = {}
    records = {}
    constraints = {}
    excluded = {}
    for key, operation in entries.items():
        identifier(key)
        fields(operation, "evidence", "acquisition", "settings")
        evidence = identifier(operation["evidence"])
        if evidence not in seen:
            seen[evidence] = case.execute({"tool": "read", "arguments": {"id": evidence}})
        obs = seen[evidence]
        acquisition = identifier(operation["acquisition"])
        if acquisition not in [row["id"] for row in obs["characterizations"]]:
            raise Blocked("Acquisition has not been admitted by the cited evidence: " + acquisition)
        (bound, raw), = admit(case, [acquisition])
        try:
            values = measures(bound, raw, operation["settings"])
        except Blocked as exc:
            excluded[key] = dict(evidence=evidence, evidence_sha256=obs["sha256"], acquisition=bound, reason=str(exc))
            continue
        record = dict(evidence=evidence, evidence_sha256=obs["sha256"], acquisition=bound,
                      settings=operation["settings"], values=values, evidence_class="measurement")
        records[key] = dict(record, sha256=sha256_json(record))
        for name, constraint in constraints_for(key, bound["modality"], values).items():
            constraints[name] = dict(constraint, measurement=key, measurement_sha256=records[key]["sha256"],
                                     raw_source=bound["artifact"], evidence_class="measured_constraint")
            if constraint["kind"] == "fringe_spacing":
                constraints[name].update(acquisition=acquisition, calibration=values["calibration"])
    return records, constraints, excluded


def candidate_models(out, root, proposals, references, constraints):
    from .experimental_models import model

    if not isinstance(proposals, list) or len(proposals) > 16 or not isinstance(references, dict) or len(references) > 16:
        raise ValueError("Expected bounded candidate and reference catalogs")
    for key, ref in references.items():
        identifier(key)
        fields(ref, "artifact", "format", "origin", "review")
        artifact = fields(ref["artifact"], "path", "sha256")
        string(artifact["path"])
        string(ref["origin"])
        string(ref["review"])
    results = {}
    for proposal in proposals:
        key = identifier(proposal["id"])
        if key in results:
            raise ValueError("Duplicate candidate identifier")
        if not constraints:
            results[key] = dict(id=key, hypothesis=string(proposal["hypothesis"]),
                                qualification=dict(outcome="unresolved", reason="no admitted structural constraints"))
            continue
        destination = out / key
        destination.mkdir()
        try:
            row = model(destination, root, proposal, references, constraints)
        except Blocked as exc:
            rmtree(destination)
            row = dict(id=key, proposal=proposal, qualification=dict(outcome="unresolved", reason=str(exc)))
        if row.get("geometry"):
            row["geometry"]["path"] = key + "/" + row["geometry"]["path"]
            for receipt in (row.get("adsmind") or {}).values():
                receipt["path"] = key + "/" + receipt["path"]
        elif destination.exists():
            destination.rmdir()
        results[key] = row
    return results


def read_plan(case_path, plan_path):
    case = Case(case_path)
    if not case.experiment:
        raise Blocked("No admitted experimental specimen and reviewed inventory")
    plan_path = Path(plan_path).resolve(strict=True)
    raw = bounded_bytes(plan_path)
    plan = decode(raw)
    optional = ["initial_hypotheses"] if isinstance(plan, dict) and "initial_hypotheses" in plan else []
    fields(plan, "schema", "case_sha256", "measurements", "references", "candidates", *optional)
    if plan["schema"] != "sbq123-experimental-model-plan/1" or plan["case_sha256"] != case.digest:
        raise Blocked("Characterization plan is bound to another Research Case")
    if optional:
        request = plan["initial_hypotheses"]
        if not isinstance(request, dict):
            raise ValueError("Expected an initial hypothesis request")
        optional_request = [key for key in ("holdout_peaks", "fringe_bindings", "orientation_pairs") if key in request]
        fields(request, "measurement", "sample_formula", "prototypes", *optional_request)
        identifier(request["measurement"])
        if plan["references"] != {} or plan["candidates"] != []:
            raise ValueError("Initial hypotheses require an empty caller candidate and coordinate-reference catalog")
    return case, plan_path, raw, plan


def comparisons(left, left_constraints, right=None, right_constraints=None, *, shared_inventory):
    pairs = (combinations(left.items(), 2) if right is None else product(left.items(), right.items()))
    by_left = {key: [] for key in left}
    by_right = by_left if right is None else {key: [] for key in right}
    for constraints, grouped in ((left_constraints, by_left), (right_constraints or {}, by_right)):
        for item in constraints.values():
            grouped[item["measurement"]].append(item)
    return [dict(left=key_a, right=key_b,
                 left_acquisition=a["acquisition"]["id"], right_acquisition=b["acquisition"]["id"],
                 left_sha256=a["acquisition"]["artifact"]["sha256"], right_sha256=b["acquisition"]["artifact"]["sha256"],
                 **assess_relationship(a["acquisition"], b["acquisition"], by_left[key_a], by_right[key_b],
                                       shared_inventory=shared_inventory))
            for (key_a, a), (key_b, b) in pairs]


def admitted_fringe_checks(bindings, prototypes, records, constraints):
    from .experimental_models import integer_plane
    from .measurement_images import number

    if not isinstance(bindings, dict) or not bindings.keys() <= prototypes.keys():
        raise ValueError("Fringe bindings must name registered prototypes")
    for name, checks in bindings.items():
        if prototypes[name]["role"] != "sample" or not isinstance(checks, list) or not 1 <= len(checks) <= 8:
            raise ValueError("Bind 1–8 fringes for each selected sample prototype")
        seen = set()
        for check in checks:
            fields(check, "constraint", "hkl", "model_sigma")
            constraint_key = string(check["constraint"])
            if constraint_key in seen:
                raise ValueError("Duplicate fringe constraint")
            seen.add(constraint_key)
            integer_plane(check["hkl"])
            number(check["model_sigma"], -1e-30, 50)
            row = constraints.get(constraint_key)
            record = records.get(row["measurement"]) if row else None
            if (not record or record["acquisition"]["modality"] not in ("hrtem", "stem")
                    or row["kind"] != "fringe_spacing" or row["measurement_sha256"] != record["sha256"]):
                raise Blocked("Requested fringe is absent or lacks an admitted measurement binding: " + constraint_key)
    return bindings


def initial_candidates(out, request, specimen, recorded, constraints):
    from .initial_structure import generate

    key = request["measurement"]
    record = recorded.get(key)
    if not record or record["acquisition"]["modality"] != "xrd":
        return dict(outcome="abstained", reason="No admitted XRD measurement for the requested initial hypotheses"), {}
    try:
        fringe = admitted_fringe_checks(request.get("fringe_bindings", {}), request["prototypes"],
                                       recorded, constraints)
        orientation = request.get("orientation_pairs", {})
        if not isinstance(orientation, dict) or not orientation.keys() <= fringe.keys():
            raise ValueError("Orientation pairs must name a prototype with admitted fringe bindings")
    except Blocked as exc:
        return dict(outcome="abstained", reason=str(exc)), {}
    selected = {name: row for name, row in constraints.items() if row["measurement"] == key}
    artifact = record["acquisition"]["artifact"]
    publication = specimen.get("publication_identity", {})
    dois = re.findall(r"https://doi\.org/(10\.\d{4,9}/\S+)", artifact["origin"], re.I)
    excluded_dois = {doi.lower() for doi in [*dois, publication.get("doi", "")]}
    initial, proposals, references = generate(
        out, request["prototypes"], selected, sample_formula=request["sample_formula"], excluded_dois=excluded_dois,
        holdout=request.get("holdout_peaks", []))
    initial.update(measurement=key, measurement_sha256=record["sha256"], raw_source=artifact)
    if fringe:
        initial["fringe_bindings"] = fringe
        initial["fringe_scope"] = "Projected spacing screen of the XRD fit using declared indexing; no depth or unique orientation inference"
        for proposal in proposals:
            name = proposal["recipe"]["reference"]
            checks = fringe.get(name, [])
            proposal["checks"] = [*proposal["checks"], *checks]
            if name in orientation:
                proposal["orientation_pair"] = orientation[name]
    return initial, candidate_models(out, out, proposals, references, constraints)


def run(case_path, plan_path, output, *, compare_with=None):
    case, plan_path, raw, plan = read_plan(case_path, plan_path)
    out = Path(output).resolve()
    input_dirs = [case.path.parent, plan_path.parent]
    other = None
    if compare_with is not None:
        other, other_path, other_raw, other_plan = read_plan(*compare_with)
        input_dirs.extend([other.path.parent, other_path.parent])
    if any(out.is_relative_to(directory) for directory in input_dirs):
        raise ValueError("Choose a fresh output path outside the input directories")
    recorded, constraints, excluded = measurements(case, plan["measurements"])
    observed = recorded | excluded
    relationships = comparisons(observed, constraints, shared_inventory=True)
    conflicted = any(row["outcome"] == "CONFLICTED" for row in relationships)
    cross_case = None
    if other is not None:
        other_records, other_constraints, other_excluded = measurements(other, other_plan["measurements"])
        cross_case = dict(case_sha256=other.digest, plan_sha256=sha256_bytes(other_raw),
                          inventory_sha256=other.experiment["inventory"]["sha256"], relationships=comparisons(
                              observed, constraints, other_records | other_excluded, other_constraints,
                              shared_inventory=case.experiment["inventory"]["sha256"] == other.experiment["inventory"]["sha256"]))
    out.mkdir()
    published = False
    try:
        initial = None
        if conflicted:
            candidates = {}
            if "initial_hypotheses" in plan:
                initial = dict(outcome="abstained", reason="Conflicting evidence in the Research Case")
        elif "initial_hypotheses" in plan:
            initial, candidates = initial_candidates(
                out, plan["initial_hypotheses"], case.experiment["specimen"], recorded, constraints)
        else:
            candidates = candidate_models(out, plan_path.parent, plan["candidates"], plan["references"], constraints)
        viable = [key for key, row in candidates.items() if row["qualification"]["outcome"] == "consistent_hypothesis"]
        dependencies = {}
        for name in ("sbq123-common", "ase", "numpy", "scipy", "Pillow"):
            try:
                dependencies[name] = version(name)
            except PackageNotFoundError:
                dependencies[name] = None
        body = dict(
            schema="sbq123-experimental-model-result/1", case_sha256=case.digest, plan_sha256=sha256_bytes(raw),
            inventory_sha256=case.experiment["inventory"]["sha256"], specimen=case.experiment["specimen"],
            dependencies=dependencies, measurements=recorded, unresolved_measurements=excluded,
            evidence_relationships=relationships, cross_case_relationships=cross_case,
            modeling_admission="conflicted_evidence" if conflicted else "admitted_evidence_scope",
            constraints=constraints, candidates=candidates, retained_alternatives=viable, rejected_alternatives=[
                key for key, row in candidates.items() if row["qualification"]["outcome"] == "rejected"],
            structure_identification="unresolved", execution_authorization=[], production_status="AWAITING_APPROVAL",
        )
        if initial is not None:
            body["initial_hypotheses"] = initial
        write_json_exclusive(out / "result.json", body)
        published = True
    finally:
        if not published:
            rmtree(out)
    return body


def arguments(commands):
    action = commands.add_parser("characterize", help="Measure admitted experiments and evaluate structural alternatives")
    action.add_argument("--case", required=True, type=Path)
    action.add_argument("--plan", required=True, type=Path)
    action.add_argument("--out", required=True, type=Path)
    action.add_argument("--compare-case", type=Path, help="Compare a second reviewed case without pooling its evidence")
    action.add_argument("--compare-plan", type=Path, help="Hash-bound measurement plan for the comparison case")


def cli(args):
    if (args.compare_case is None) != (args.compare_plan is None):
        raise ValueError("Supply both --compare-case and --compare-plan")
    compare_with = (args.compare_case, args.compare_plan) if args.compare_case else None
    try:
        result = run(args.case, args.plan, args.out, compare_with=compare_with)
    except ModuleNotFoundError as exc:
        if exc.name in ("scipy", "PIL", "ase"):
            raise Blocked("Install the common wheel characterization and geometry extras for this operation") from exc
        raise
    allowed = result["measurements"] and result["modeling_admission"] != "conflicted_evidence"
    print(json.dumps(dict(status="COMPLETED" if allowed else "BLOCKED",
                          measurements=len(result["measurements"]), alternatives=result["retained_alternatives"],
                          production_status=result["production_status"])))
    return 0 if allowed else 2
