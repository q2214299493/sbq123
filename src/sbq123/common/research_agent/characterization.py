"""Experimental characterization through the existing Research Case and Atomistic Strategy."""
from importlib.metadata import PackageNotFoundError, version
from itertools import combinations, product
from pathlib import Path
import json
import re
from shutil import rmtree

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json, write_json_exclusive
from .contracts import Blocked, decode, fields, identifier, string
from sbq123.common.evidence.trust import approved
from .experimental_evidence import (MAX_ARTIFACT_BYTES, MODALITIES, REPRESENTATIONS, admit, artifact_ref,
                                    assess_relationship, checked_bytes, known)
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


def reviewed_diffraction(raw, settings):
    from .measurement_images import number

    fields(settings)
    doc = fields(decode(raw), "peaks", "method", "locator", "uncertainty_scope")
    for name in ("method", "locator", "uncertainty_scope"):
        string(doc[name])
    peaks = doc["peaks"]
    if not isinstance(peaks, list) or not 1 <= len(peaks) <= 40:
        raise ValueError("Supply 1–40 published diffraction lines")
    families = set()
    for row in peaks:
        intensity = row.keys() & {"integrated_intensity", "uncertainty_intensity"}
        fields(row, "d_A", "uncertainty_d_A", "reflection_family", *intensity)
        if intensity:
            if len(intensity) != 2:
                raise ValueError("Integrated intensity requires its own uncertainty")
            number(row["integrated_intensity"], 0, 1e12)
            number(row["uncertainty_intensity"], 0, 1e12)
        family = identifier(row["reflection_family"])
        if family in families:
            raise ValueError("Publish one observation per diffraction family")
        families.add(family)
        number(row["d_A"], 0, 100)
        number(row["uncertainty_d_A"], 0, row["d_A"])
    return dict(doc, reported_method=doc["method"], method="reviewed_diffraction_spacings",
                scope="transcribed measured spacings; recorded uncertainty scope applies")


def measures(acquisition, raw, settings):
    from .diffraction import xrd
    from .measurement_images import elemental, lattice, particles

    method = acquisition["modality"]
    representation = acquisition["representation"]
    if method in ("hrtem", "stem", "haadf_stem"):
        if representation not in ("published_figure", "instrument_data"):
            raise ValueError("Projected-period FFT requires a calibrated raster")
        result = lattice(raw, settings)
        if method in ("stem", "haadf_stem"):
            result.update(scope="projected STEM image periods and directions",
                          coordinate_reconstruction="unresolved",
                          interpretation_limit="Image contrast does not assign elements or recover atomic columns in depth")
        return result
    if method == "xrd":
        return (reviewed_diffraction(raw, settings) if representation == "reviewed_measurement"
                else xrd(raw, representation, settings))
    if method == "stem_eds":
        return elemental(raw, representation, settings)
    if method == "particle_size":
        return particles(raw, representation, settings)
    if representation != "reviewed_measurement":
        raise Blocked("This modality accepts a reviewed quantitative observation")
    return reviewed_measurement(raw, method, settings)


def constraints_for(key, modality, result):
    if modality in ("xrd", "hrtem", "stem", "haadf_stem"):
        rows = result["peaks"] if modality == "xrd" else result["fringes"]
        kind = "diffraction_spacing" if modality == "xrd" else "fringe_spacing"
        return {f"{key}/{i}": dict(kind=kind, value=row["d_A"], uncertainty=row["uncertainty_d_A"], units="A",
                                   **(dict(roi=row["roi"], normal_deg=row["projected_normal_deg"],
                                           uncertainty_normal_deg=row["uncertainty_projected_normal_deg"])
                                      if kind == "fringe_spacing" else
                                       {name: row[name] for name in ("reflection_family", "uncertainty_budget", "integrated_intensity", "uncertainty_intensity") if name in row}))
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
        optional_request = [key for key in ("holdout_peaks", "fringe_bindings", "orientation_pairs", "element_bindings", "intensity_evidence") if key in request]
        fields(request, "measurement", "sample_formula", "prototypes", *optional_request)
        identifier(request["measurement"])
        if plan["references"] != {} or plan["candidates"] != []:
            raise ValueError("Initial hypotheses require an empty caller candidate and coordinate-reference catalog")
    return case, plan_path, raw, plan


def comparisons(left, left_constraints, right=None, right_constraints=None, *, shared_inventory, exploratory=False):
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
                                       shared_inventory=shared_inventory, exploratory=exploratory))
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
            if (not record or record["acquisition"]["modality"] not in ("hrtem", "stem", "haadf_stem")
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
        element = request.get("element_bindings", {})
        if not isinstance(element, dict) or not element.keys() <= request["prototypes"].keys():
            raise ValueError("Element bindings must name registered prototypes")
        for name, checks in element.items():
            if request["prototypes"][name]["role"] != "sample" or not isinstance(checks,list) or not 1 <= len(checks) <= 4:
                raise ValueError("Bind 1–4 elemental observations per sample prototype")
            for check in checks:
                fields(check, "constraint", "modeled_elements")
                row = constraints.get(check["constraint"], {})
                measured = recorded.get(row.get("measurement"), {})
                if (row.get("kind") != "element_distribution" or
                        row.get("measurement_sha256") != measured.get("sha256")):
                    raise Blocked("Element binding requires a measured EDS record")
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
        holdout=request.get("holdout_peaks", []), intensity_evidence=request.get("intensity_evidence"))
    initial.update(measurement=key, measurement_sha256=record["sha256"], raw_source=artifact)
    if fringe or element:
        initial["element_bindings"] = element
        initial["fringe_bindings"] = fringe
        initial["fringe_scope"] = "Projected spacing screen of the XRD fit using declared indexing; no depth or unique orientation inference"
        for proposal in proposals:
            name = proposal["recipe"]["reference"]
            checks = [*fringe.get(name, []), *element.get(name, [])]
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
            evidence_scope=("reviewed_publication_specimen" if "publication_identity" in case.experiment["specimen"]
                            else "reviewed_same_specimen_inventory"),
            scientifically_qualified_for_dft=False,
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



MEASUREMENT_INPUTS = {
    "xrd": ("wavelength_A", "wavelength_sigma_A", "angle_sigma_deg", "min_prominence",
            "separation_samples", "fit_half_window", "max_peaks", "curve", "radiation", "instrument"),
    "hrtem": ("calibration", "rois", "d_range_nm", "minimum_peak_to_median", "minimum_cycles"),
    "haadf_stem": ("calibration", "rois", "d_range_nm", "minimum_peak_to_median", "minimum_cycles"),
    "stem": ("calibration", "rois", "d_range_nm", "minimum_peak_to_median", "minimum_cycles"),
    "stem_eds": ("elements", "panels", "thresholds_q95", "registration", "registration_sigma_px"),
    "particle_size": ("calibration", "fields", "min_area_px", "threshold_delta"),
}
SPECIMEN_INPUTS = frozenset(("sample_id", "batch_id", "state", "formula", "publication_identity",
                            "measurement_conditions"))
ANALYSIS_CONTROLS = frozenset(("min_prominence", "separation_samples", "fit_half_window", "max_peaks",
                              "rois", "minimum_peak_to_median", "minimum_cycles", "peaks_per_roi"))
SUPPLEMENT_TYPES = frozenset(("user_provided", "original_literature", "independent_database", "user_approved_assumption"))


def intake_artifact(root, ref, limit=MAX_ARTIFACT_BYTES):
    artifact_ref(ref)
    path = (root / ref["file"]).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise Blocked("Intake artifact must be a file inside the manifest directory")
    return checked_bytes(path, ref["sha256"], limit)


def check_supplement(kind, ref, doc, artifact_sha):
    if not isinstance(doc, dict):
        raise ValueError("Expected an acquisition-bound supplement object")
    sections = {"settings", "specimen", "prototypes"}
    fields(doc, "artifact_sha256", *(doc.keys() & sections))
    if doc["artifact_sha256"] != artifact_sha:
        raise Blocked("Supplement is bound to another acquisition")
    if any(not isinstance(doc[key], dict) for key in doc.keys() & sections):
        raise ValueError("Expected a supplement parameter object")
    if "prototypes" in doc and kind not in ("original_literature", "independent_database"):
        raise Blocked("Prototype sites require a separately attributed literature or database source")
    specimen = doc.get("specimen", {})
    if specimen.keys() - SPECIMEN_INPUTS:
        raise ValueError("Unknown specimen metadata field")
    for key, value in specimen.items():
        if key == "publication_identity":
            fields(value, "doi", "sample_label")
            if not re.fullmatch(r"10\.\d{4,9}/\S+", string(value["doi"])):
                raise ValueError("Publication identity requires a bare DOI")
            known(value["sample_label"], "publication sample label")
        elif key == "measurement_conditions":
            from .structure_recovery import condition_comparison
            condition_comparison(value, None, None)
        else:
            known(value, key)
    if kind != "user_approved_assumption":
        return "declared_source"
    if doc.keys() - {"artifact_sha256", "settings"} or doc.get("settings", {}).keys() - ANALYSIS_CONTROLS:
        raise Blocked("Approved assumptions may select analysis controls only")
    if not approved("modeling_assumptions", ref["sha256"]):
        raise Blocked("Modeling assumptions require independent hash-bound approval")
    return "operator_approved"


def intake_supplements(root, supplements, artifact_sha):
    if not isinstance(supplements, list) or len(supplements) > 12:
        raise ValueError("Supply up to 12 acquisition-bound supplements")
    data = dict(settings={}, specimen={}, prototypes={})
    provenance = {}
    for item in supplements:
        fields(item, "kind", "artifact")
        kind, ref = item["kind"], item["artifact"]
        if kind not in SUPPLEMENT_TYPES:
            raise ValueError("Unknown supplement source type")
        doc = decode(intake_artifact(root, ref, 65536))
        verification = check_supplement(kind, ref, doc, artifact_sha)
        source = dict(kind=kind, source=ref, verification=verification)
        for section in sorted(data.keys() & doc.keys()):
            for key, parameter in doc[section].items():
                if key in data[section] and sha256_json(data[section][key]) != sha256_json(parameter):
                    raise Blocked("Conflicting supplements for " + section + "/" + key)
                data[section][key] = parameter
                provenance.setdefault(section + "/" + key, []).append(source.copy())
    return data, provenance


def image_intake(raw, settings, missing):
    from .measurement_images import FFT_CONTROLS, lattice, number

    if "calibration" in settings:
        scale = settings["calibration"]
        if isinstance(scale, dict) and "bar_roi" in scale:
            fields(scale, "bar_roi", "length_nm", "length_sigma_nm", "threshold", "endpoint_sigma_px")
        else:
            if not isinstance(scale, dict) or "reference" not in scale:
                raise ValueError("Pixel calibration requires a reference")
            fields(scale, "nm_per_px", "reference", *(scale.keys() & {"uncertainty_nm_per_px"}))
            string(scale["reference"])
            number(scale["nm_per_px"], 0, 1e9)
            if scale.get("uncertainty_nm_per_px") is None:
                missing.append("calibration.uncertainty_nm_per_px")
            else:
                number(scale["uncertainty_nm_per_px"], 0, scale["nm_per_px"])
    if not missing:
        return None
    controls = {key: settings[key] for key in FFT_CONTROLS if key in settings}
    values = lattice(raw, controls, pixel_only=True)
    effective = values["settings"].copy()
    if "calibration.uncertainty_nm_per_px" in missing:
        scale = settings["calibration"]
        values["nominal_scale"] = scale
        for fringe in values["fringes"]:
            if "period_px" in fringe:
                fringe["nominal_period_A"] = 10 * scale["nm_per_px"] * fringe["period_px"]
        effective["calibration"] = scale
        values["nominal_scope"] = "Scale uncertainty unknown; no physical model constraint"
    return values, sorted(set(missing) - effective.keys()), False, effective


def intake_measurement(acquisition, raw, settings):
    from .diffraction import XRD_CONTROLS, xrd
    from .measurement_images import gray_image

    modality, representation = (acquisition[name] for name in ("modality", "representation"))
    required = set() if representation == "reviewed_measurement" else set(MEASUREMENT_INPUTS.get(modality, ()))
    if modality == "xrd" and representation == "instrument_data":
        settings = {"curve": None, **settings}
    missing = sorted(required - settings.keys())
    if modality in ("hrtem", "stem", "haadf_stem") and representation in ("instrument_data", "published_figure"):
        preview = image_intake(raw, settings, missing)
        if preview is not None:
            return preview
    if modality == "xrd" and missing and (representation == "instrument_data" or "curve" in settings):
        controls = {key: settings[key] for key in (*XRD_CONTROLS, "curve") if key in settings}
        values = xrd(raw, representation, controls, angular_only=True)
        effective = values["settings"]
        return values, sorted(set(missing) - effective.keys()), False, effective
    if missing and representation == "published_figure":
        image = gray_image(raw, color=True)
        return dict(method="raster_dimensions", shape_px=list(image.shape[:2])), missing, False, {}
    if missing and modality == "particle_size" and representation == "instrument_data":
        image = gray_image(raw)
        return dict(method="raster_dimensions", shape_px=list(image.shape)), missing, False, {}
    if missing and representation == "instrument_data":
        return dict(method="acquisition_bytes_verified"), missing, False, {}
    if modality in ("hrtem", "stem", "haadf_stem"):
        settings = {"peaks_per_roi": 1, **settings}
    return measures(acquisition, raw, settings), [], True, settings


def record_analysis_parameters(requested, effective, provenance, *, nominal=False):
    applied = {key: effective[key] for key in requested if key in effective}
    deferred = {key: "not_used_by_selected_analysis" for key in requested.keys() - effective.keys()}
    approved_settings = {}
    for key, value in requested.items():
        origins = provenance["settings/" + key]
        if any(source["verification"] == "operator_approved" for source in origins):
            approved_settings[key] = value
        status = "applied_nominal_only" if nominal and key == "calibration" else "applied" if key in applied else "not_applied"
        for source in origins:
            source["application"] = status
    defaults = {key: effective[key] for key in effective.keys() - requested.keys()}
    for key in defaults:
        provenance["settings/" + key] = [dict(kind="analysis_default", verification="algorithm_defined", application="applied")]
    return dict(requested=requested, approved=approved_settings, applied=applied, defaults=defaults, unapplied=deferred)


def intake_model_requirements(modality, specimen, prototypes, constraints):
    absent = [name for name in ("sample_id", "state", "formula") if name not in specimen]
    if modality == "xrd":
        return absent + ([] if prototypes else ["independent_ordered_site_prior"]) + (
            [] if constraints else ["calibrated_diffraction_spacings"])
    requirements = {
        "hrtem": ("calibrated_fringe_spacings", "indexed_fringe_assignment", "independent_depth_constraints"),
        "haadf_stem": ("calibrated_fringe_spacings", "indexed_fringe_assignment", "independent_depth_constraints"),
        "stem": ("calibrated_fringe_spacings", "indexed_fringe_assignment", "independent_depth_constraints"),
        "stem_eds": ("registered_element_distribution", "phase_identity", "three_dimensional_interface_registration"),
        "particle_size": ("calibrated_particle_distribution", "phase_identity", "internal_structure"),
    }
    observation, *structural = requirements.get(modality, ("supported_structural_observation", "atomic_site_evidence"))
    return absent + ([] if constraints else [observation]) + structural


def recovery_questions(modality, missing_for_measurement, missing_model):
    """Prioritize scientifically material user answers after source discovery."""
    calibration = [key for key in missing_for_measurement if key.startswith((
        "calibration", "radiation", "wavelength", "angle_sigma", "instrument", "curve", "registration", "elements"))]
    questions = []
    if calibration:
        questions.append(dict(fields=calibration, reason="These values convert the recorded signal to physical constraints.",
                              question="Can you share the acquisition calibration or original instrument export?"))
    identity = [k for k in ("sample_id", "state", "formula") if k in missing_model]
    if identity:
        questions.append(dict(fields=identity, reason="These identify the sample scope and eligible structural priors.",
                              question="What are the sample label, preparation state and composition for the missing fields?"))
    if modality == "xrd" and "independent_ordered_site_prior" in missing_model and not identity:
        questions.append(dict(fields=["independent_ordered_site_prior"],
            reason="Peak positions constrain the lattice, while ordered site coordinates are needed to test a structural hypothesis.",
            question="Can you share an independent CIF, COD accession, or source reporting ordered sites and the cell setting for a compatible phase?"))
    if modality != "xrd" and not questions and missing_model:
        questions.append(dict(fields=missing_model, reason="A projected observation alone leaves three-dimensional alternatives.",
                              question="Is there calibrated diffraction or independent structural evidence from this specimen?"))
    return questions[:2]


def recover_intake(out, data, provenance, recovery, *, search_crystals=True):
    from .structure_recovery import recover

    specimen = data["specimen"]
    report = recover(out / "recovery", formula=specimen.get("formula"),
                     publication=specimen.get("publication_identity", {}).get("doi"),
                     specimen_conditions=specimen.get("measurement_conditions"), search_crystals=search_crystals, **recovery)
    if not data["prototypes"]:
        for key, row in report["structures"].items():
            if row["diffraction_prior"] is not None:
                data["prototypes"][key] = row["diffraction_prior"]
                provenance["prototypes/" + key] = [dict(kind="independent_database", source=dict(row["source"], path="recovery/" + row["source"]["path"]),
                    verification="ordered_cif_and_formula_consistent", scope=row["scope"],
                    condition_compatibility=row["metadata"]["condition_compatibility"])]
    raw = (out / "recovery/recovery.json").read_bytes()
    return dict(path="recovery/recovery.json", sha256=sha256_bytes(raw), status=report["status"])


def observe_intake(path, doc, key, *, name_acquisition=False):
    """Measure a single hash-bound acquisition without source retrieval or construction."""
    extra = doc.keys() & {"holdout_peaks", "intensity_evidence"}
    fields(doc, "schema", "artifact", "modality", "representation", "supplements", *extra)
    if extra and doc["modality"] != "xrd":
        raise ValueError("Peak holdout is supported for diffraction intake only")
    if doc["schema"] != "sbq123-characterization-intake/1":
        raise ValueError("Expected an exploratory characterization intake")
    if doc["modality"] not in MODALITIES or doc["representation"] not in REPRESENTATIONS:
        raise ValueError("Unknown modality or representation")
    artifact = doc["artifact"]
    acquisition = {name: doc[name] for name in ("artifact", "modality", "representation")}
    if name_acquisition:
        acquisition["id"] = key
    error = None
    data, provenance = dict(settings={}, specimen={}, prototypes={}), {}
    admitted = False
    try:
        raw = intake_artifact(path.parent, artifact)
        if name_acquisition:
            acquisition["artifact_verified"] = True
        data, provenance = intake_supplements(path.parent, doc["supplements"], artifact["sha256"])
        admitted = True
        values, missing, physical_units, effective = intake_measurement(acquisition, raw, data["settings"])
    except Blocked as exc:
        if not name_acquisition and not admitted:
            raise
        if name_acquisition:
            acquisition.setdefault("artifact_verified", False)
        missing = sorted(set(MEASUREMENT_INPUTS.get(doc["modality"], ())) - data["settings"].keys())
        values, physical_units, effective, error = {}, False, {}, str(exc)
    accounting = record_analysis_parameters(data["settings"], effective, provenance, nominal="nominal_scale" in values)
    record = dict(acquisition=acquisition, settings=effective, analysis_parameters=accounting, values=values, error=error,
                  evidence_class="blocked" if error else "measurement" if physical_units else "preliminary_observation",
                  specimen_identity="unverified")
    if error:
        record["declared_settings"] = data["settings"]
    record["sha256"] = sha256_json(record)
    constraints = {}
    if physical_units:
        for name, row in constraints_for(key, doc["modality"], values).items():
            constraints[name] = dict(row, measurement=key, measurement_sha256=record["sha256"],
                                    raw_source=artifact, evidence_class="measured_constraint",
                                    applicability="one acquisition; supplement metadata as declared")
            if row["kind"] == "fringe_spacing":
                constraints[name].update(acquisition=key, calibration=values["calibration"])
    return data, provenance, record, constraints, missing


def run_intake(path, output, *, recovery=None):
    """Observe one acquisition or screen a declared same-specimen group."""
    path = Path(path).resolve(strict=True)
    manifest_raw = bounded_bytes(path)
    doc = decode(manifest_raw)
    out = Path(output).resolve()
    if out.is_relative_to(path.parent):
        raise ValueError("Choose a fresh output path outside the input directory")
    if doc.get("schema") == "sbq123-characterization-intake/2":
        return multimodal_intake(path.parent, out, doc, sha256_bytes(manifest_raw), recovery)
    data, provenance, record, constraints, missing = observe_intake(path, doc, "observed")
    error, artifact = record["error"], doc["artifact"]
    out.mkdir()
    published = False
    try:
        recovered = (recover_intake(out, data, provenance, recovery, search_crystals=not data["prototypes"])
                     if recovery is not None and not error else None)
        missing_model = intake_model_requirements(doc["modality"], data["specimen"], data["prototypes"], constraints)
        model = dict(outcome="abstained", reason_code="measurement_blocked" if error else
                     "missing_model_inputs" if doc["modality"] == "xrd" else "unsupported_single_acquisition_model",
                     reason=error or "Available evidence does not support the current intake construction method")
        candidates = {}
        if doc["modality"] == "xrd" and constraints and not missing_model:
            model, candidates = initial_candidates(
                out, dict(measurement="observed", sample_formula=data["specimen"]["formula"], prototypes=data["prototypes"],
                          holdout_peaks=doc.get("holdout_peaks", []), intensity_evidence=doc.get("intensity_evidence")),
                data["specimen"], {"observed": record}, constraints)
            if model["outcome"] == "abstained":
                model["reason_code"] = "insufficient_indexed_evidence"
        for row in candidates.values():
            row["qualification"].update(scientifically_qualified_for_dft=False, execution_authorization=[])
            if recovered and row.get("geometry") and row["recipe"]["kind"] == "reference":
                from .structure_recovery import portable_bulk_formats

                row["geometry"]["formats"] = portable_bulk_formats(out / row["geometry"]["path"], out)
            row["parameter_provenance"] = dict(
                lattice=dict(kind="algorithmic_inference", measurement_sha256=record["sha256"],
                             raw_sha256=artifact["sha256"], scope="ordered prototype fit conditional on indexing"),
                phase_and_fractional_sites=[source for item in row.get("parents", ())
                                            for source in provenance.get("prototypes/" + item["id"], ())])
        body = dict(schema="sbq123-characterization-intake-result/1", intake_sha256=sha256_bytes(manifest_raw),
                    status="BLOCKED" if error else "OBSERVED", scope="exploratory_public_data" if "publication_identity" in data["specimen"] else "user_supplied_exploration",
                    identity_status="unverified", same_specimen="unknown", same_batch="unknown",
                    supplied_specimen=data["specimen"], measurement=record, constraints=constraints,
                    parameter_provenance=provenance, missing_for_measurement=missing, missing_for_model=missing_model,
                    recovery=recovered, next_questions=recovery_questions(doc["modality"], missing, missing_model),
                    unresolved_structural_parameters=[
                        "orientation_and_surface_termination", "particle_morphology", "interface_registration",
                        "defect_location_and_concentration"],
                    initial_hypotheses=model, candidates=candidates, scientifically_qualified_for_dft=False,
                    execution_authorization=[], production_status="AWAITING_APPROVAL")
        write_json_exclusive(out / "result.json", body)
        published = True
    finally:
        if not published:
            rmtree(out)
    return body



def intake_binding(root, binding_ref):
    from .experimental_evidence import specimen_identity

    binding = {}
    if binding_ref is not None:
        binding = decode(intake_artifact(root, binding_ref, 65536))
        fields(binding, "specimen", "acquisition_sha256", "source_locator")
        specimen = binding["specimen"]
        # The user may declare a local specimen without a batch for exploration.
        optional_specimen = specimen.keys() & {"publication_identity", "batch_id"}
        fields(specimen, "sample_id", "state", "precursors", "treatments", *optional_specimen)
        if specimen.get("batch_id") or specimen.get("publication_identity"):
            specimen_identity(specimen)
        else:
            known(specimen["sample_id"], "exploratory sample label")
            known(specimen["state"], "exploratory treatment state")
            if not isinstance(specimen["precursors"], list) or not specimen["precursors"]:
                raise ValueError("Supply declared precursor identities")
            for precursor in specimen["precursors"]:
                known(precursor, "exploratory precursor")
            if not isinstance(specimen["treatments"], list):
                raise ValueError("Supply declared treatments")
            for treatment in specimen["treatments"]:
                fields(treatment, "operation", "conditions")
                known(treatment["operation"], "exploratory treatment")
                known(treatment["conditions"], "exploratory treatment conditions")
        known(binding["source_locator"], "specimen linkage locator")
    return binding


def collect_multimodal(root, entries, binding):
    from .structure_recovery import formula_counts

    all_constraints, records, inputs, observed, leads, conflicts = {}, {}, {}, {}, {}, []
    for key, ref in entries.items():
        identifier(key)
        item = decode(intake_artifact(root, ref, 65536))
        path = (root / ref["file"]).resolve()
        data, provenance, record, constraints, missing = observe_intake(path, item, key, name_acquisition=True)
        leads[key] = (data, provenance, item)
        records[key] = record
        all_constraints.update(constraints)
        inputs[key] = dict(manifest=ref, supplied_specimen=data["specimen"], parameter_provenance=provenance,
                           missing_for_measurement=missing)
        reported = data["specimen"]
        expected = binding.get("specimen", {})
        for field in {"sample_id","state","batch_id","publication_identity"} & reported.keys() & expected.keys():
            if reported[field] != expected[field]:
                conflicts.append(dict(acquisition=key, field=field, declared=expected[field], reported=reported[field]))
        identity = dict(precursors=None, treatments=None, state=None, sample_id=None) | expected
        identity.update({field: reported[field] for field in reported.keys() & identity.keys()})
        if "publication_identity" in reported:
            identity["publication_identity"] = reported["publication_identity"]
        if "batch_id" in reported:
            identity["batch_id"] = reported["batch_id"]
        observed[key] = dict(acquisition=record["acquisition"] | dict(id=key, specimen=identity,
                              review=dict(source_locator=binding.get("source_locator", "unbound exploratory observation"))))
    hashes = {k: row["acquisition"]["artifact"]["sha256"] for k, row in records.items()}
    if binding and (binding["acquisition_sha256"] != hashes or len(set(hashes.values())) != len(hashes)):
        conflicts.append(dict(field="acquisition_sha256", reason="Specimen linkage must identify every distinct original acquisition"))
    formulas = {key: formula_counts(d["specimen"]["formula"]) for key,(d,_,_) in leads.items()
                if "formula" in d["specimen"]}
    if formulas and any(value != next(iter(formulas.values())) for value in formulas.values()):
        conflicts.append(dict(field="formula", reason="Declared compositions disagree", acquisitions=formulas))
    linked_inventory = bool(binding) and not conflicts and all(
        row["acquisition"]["artifact_verified"] for row in records.values())
    relationships = comparisons(observed, all_constraints, shared_inventory=linked_inventory, exploratory=True)
    conflict = bool(conflicts) or any(row["outcome"] == "CONFLICTED" for row in relationships)
    linked = bool(binding) and not conflict and all(row["outcome"] == "COMPATIBLE" for row in relationships)
    return leads, records, inputs, all_constraints, relationships, conflicts, conflict, linked


def joint_intake_candidates(request, out, leads, records, inputs, all_constraints, binding, recovery):
    from .structure_recovery import portable_bulk_formats

    candidates, recovered, missing, questions = {}, None, [], []
    initial = dict(outcome="abstained", reason="Missing joint construction inputs")
    opt = request.keys() & {"fringe_bindings","orientation_pairs","element_bindings","intensity_evidence"}
    fields(request, "measurement", *opt)
    key = identifier(request["measurement"])
    if key not in records or records[key]["acquisition"]["modality"] != "xrd":
        raise ValueError("Joint construction requires a named XRD acquisition")
    data, provenance, item = leads[key]
    data["specimen"] = binding["specimen"] | data["specimen"]
    recovered = (recover_intake(out, data, provenance, recovery, search_crystals=not data["prototypes"])
                 if recovery is not None and not records[key]["error"] else None)
    primary = {name: row for name,row in all_constraints.items() if row["measurement"] == key}
    missing = intake_model_requirements("xrd", data["specimen"], data["prototypes"], primary)
    questions = recovery_questions("xrd", inputs[key]["missing_for_measurement"], missing)
    if not missing:
        initial, candidates = initial_candidates(out, dict(
            request, sample_formula=data["specimen"]["formula"], prototypes=data["prototypes"],
            holdout_peaks=item.get("holdout_peaks", []),
            intensity_evidence=request.get("intensity_evidence", item.get("intensity_evidence"))),
            data["specimen"], records, all_constraints)
        for candidate in candidates.values():
            candidate["qualification"].update(scientifically_qualified_for_dft=False, execution_authorization=[])
            if candidate.get("geometry") and candidate["recipe"]["kind"] == "reference":
                geometry = candidate["geometry"]
                geometry["formats"] = portable_bulk_formats(out / geometry["path"], out)
            candidate["parameter_provenance"] = [
                source for parent in candidate.get("parents", ()) for source in provenance.get("prototypes/" + parent["id"], ())]
    return initial, candidates, recovered, missing, questions


def spatial_registration(root, ref, records):
    """Record independently reviewed 2D image registration without inferring depth."""
    import numpy as np
    from .measurement_images import number

    if ref is None:
        return []
    payload = decode(intake_artifact(root,ref,65536))
    fields(payload,"registrations")
    rows=payload["registrations"]
    if not isinstance(rows,list) or not 1<=len(rows)<=12:
        raise ValueError("Supply 1–12 independently assessed spatial relationships")
    reviewed = approved("experimental_spatial_registration",ref["sha256"])
    results=[]
    for row in rows:
        fields(row,"from","to","raw_sha256","affine_px","rms_residual_px","locator",*(row.keys() & {"fiducials_px"}))
        first,second=identifier(row["from"]),identifier(row["to"])
        if first==second or any(key not in records or records[key]["acquisition"]["modality"] not in
                               ("hrtem","stem","haadf_stem","stem_eds") for key in (first,second)):
            raise Blocked("Spatial registration requires distinct measured image acquisitions")
        hashes=[records[key]["acquisition"]["artifact"]["sha256"] for key in (first,second)]
        if row["raw_sha256"] != hashes:
            raise Blocked("Spatial registration is bound to different image artifacts")
        matrix=np.asarray(row["affine_px"],dtype=float)
        if matrix.shape!=(2,3) or not np.isfinite(matrix).all() or abs(np.linalg.det(matrix[:,:2]))<1e-9 or np.linalg.cond(matrix[:,:2])>1e3:
            raise ValueError("Expected an invertible 2D affine map in pixels")
        if number(row["rms_residual_px"],-1e-30,1e4) < 0:
            raise ValueError("Registration residual must be nonnegative")
        string(row["locator"])
        results.append(dict(status="reviewed_projected_registration" if reviewed else "pending_independent_review",
                            scope="2D raster correspondence", detail=row, evidence=ref))
    return results



def native_registration_frames(root, keys, records, inputs):
    from .measurement_images import registration_frame

    frames=[]
    for key in keys:
        record=records[key]
        manifest=(root/inputs[key]["manifest"]["file"]).resolve()
        raw=intake_artifact(manifest.parent,record["acquisition"]["artifact"])
        frames.append(registration_frame(record["acquisition"],raw,record["values"],record["settings"]))
    return frames


def registered_constraints(matrix, keys, frames, diagnostics, records, constraints, provenance):
    from .measurement_images import mapped_fringe, registered_element_support
    import numpy as np

    first,second=keys
    a,b=frames
    transformed={}
    details={}
    scan = [((first,second), matrix, a,b,diagnostics)]
    if a[2] is not None and b[2] is None:
        inverse=np.linalg.inv(matrix[:,:2])
        inverse_diagnostics = dict(diagnostics,declared_rms_px=diagnostics["declared_rms_px"]*float(np.linalg.norm(inverse,2)))
        scan=[((second,first),np.column_stack((inverse,-inverse@matrix[:,2])),b,a,inverse_diagnostics)]
    for (fringe_frame, overlay_frame), forward, source, target, fit in scan:
        source_img,source_scale,_=source
        target_img,target_scale,maps=target
        for key,row in constraints.items():
            if row["kind"] != "fringe_spacing" or row["measurement"] != fringe_frame:
                continue
            projected=mapped_fringe(row,forward,(source_img.shape,target_img.shape),source_scale,target_scale,fit)
            details[key]=projected|dict(target_frame=overlay_frame)
            if projected["status"]!="registered":
                transformed[key]=None
                continue
            proof=dict(provenance, target_acquisition=overlay_frame, projection=projected,
                       target_measurement_sha256=records[overlay_frame]["sha256"])
            transformed[key]=dict(row,value=projected["spacing_A"],uncertainty=projected["uncertainty_A"],
                                 normal_deg=projected["normal_deg"],
                                 uncertainty_normal_deg=projected["uncertainty_normal_deg"],spatial_registration=proof)
            support=registered_element_support(maps,records[overlay_frame]["settings"],
                projected["roi_polygon_target_px"],forward,row["roi"],fit["declared_rms_px"])
            if support is not None:
                for eds_key,eds in constraints.items():
                    if eds["kind"]=="element_distribution" and eds["measurement"]==overlay_frame:
                        # The caller can explicitly bind the field-specific constraint by its qualified name.
                        scoped=eds_key+"@"+key
                        missing=sorted(set(eds["value"])-set(support["elements"]))
                        transformed[scoped]=dict(eds,unresolved_channels=missing,spatial_registration=proof,
                                                registered_projection=support)
    return transformed,details


def apply_registration(root, out, registration, records, inputs, constraints):
    from .measurement_images import fit_registration,resample_registration
    from sbq123.common.artifacts.artifact_io import sha256_file
    import numpy as np

    screening=dict(constraints)
    assigned=set()
    for i, receipt in enumerate(registration):
        row=receipt["detail"]
        if receipt["status"]!="reviewed_projected_registration":
            receipt["application_status"]="pending_independent_review"
            continue
        if not row.get("fiducials_px"):
            receipt.update(application_status="unresolved",reason="Independent paired pixel landmarks were not provided")
            continue
        keys=(row["from"],row["to"])
        try:
            frames=native_registration_frames(root,keys,records,inputs)
        except Blocked as exc:
            receipt.update(application_status="unresolved",reason=str(exc))
            continue
        source,target=frames
        matrix=np.asarray(row["affine_px"],dtype=float)
        diagnostics=fit_registration(matrix,row["fiducials_px"],source[0].shape,target[0].shape,
                                     row["rms_residual_px"],source[1],target[1])
        raster=resample_registration(source[0],matrix,target[0].shape)
        if np.count_nonzero(np.isfinite(raster))<4:
            raise Blocked("The approved registration has no usable projected overlap")
        name=f"registered-{i:02}.npz"
        np.savez_compressed(out/name,source_in_target_px=raster,target_native=target[0].astype("float32"))
        common=dict(source_calibration=source[1],target_calibration=target[1],landmark_check=diagnostics,
                    calibration_scope="physical distances are in the named target frame; projected only",
                    overlay=dict(path=name,sha256=sha256_file(out/name)), registration_sha256=receipt["evidence"]["sha256"])
        updates,details=registered_constraints(matrix,keys,frames,diagnostics,records,constraints,common)
        if assigned & updates.keys():
            raise Blocked("Multiple registrations define alternative frames for one measured constraint")
        assigned.update(updates)
        for key,value in updates.items():
            if value is None:
                screening.pop(key,None)
            else:
                screening[key]=value
        receipt.update(common,application_status="applied",projected_measurements=details)
    return screening


def multimodal_intake(root, out, doc, intake_sha, recovery):
    """Use independent modality receipts and a separate specimen linkage to permit joint screening."""
    optional = doc.keys() & {"specimen_binding", "initial_hypotheses", "spatial_registration"}
    fields(doc, "schema", "acquisitions", *optional)
    entries = doc["acquisitions"]
    if not isinstance(entries, dict) or not 2 <= len(entries) <= 12:
        raise ValueError("Supply 2–12 named acquisition manifests")
    binding_ref = doc.get("specimen_binding")
    binding = intake_binding(root, binding_ref)
    leads, records, inputs, all_constraints, relationships, conflicts, conflict, linked = collect_multimodal(root,entries,binding)
    blocked_acquisitions = [key for key,record in records.items() if record["error"]]
    out.mkdir()
    published = False
    try:
        candidates, recovered, missing, questions = {}, None, [], []
        registration, screening = [], all_constraints
        spatial_failure = None
        try:
            registration = spatial_registration(root,doc.get("spatial_registration"),records)
            if linked and not blocked_acquisitions:
                screening = apply_registration(root,out,registration,records,inputs,all_constraints)
        except (Blocked,ValueError) as exc:
            spatial_failure = str(exc)
        blocked = conflict or bool(blocked_acquisitions) or spatial_failure is not None
        pending = any(row.get("application_status")!="applied" for row in registration)
        reason = (
            "One or more acquisitions are blocked" if blocked_acquisitions else
            "Conflicting acquisition evidence" if conflict else
            spatial_failure if spatial_failure else
            "Same-specimen linkage unresolved" if not linked else
            "Spatial registration is unresolved" if pending else None
        )
        initial = dict(outcome="abstained", reason=reason or "No XRD acquisition for structure construction")
        if not linked:
            missing = ["same_specimen_and_treatment_linkage"]
            questions = [dict(fields=missing, reason=reason, question="Can you provide acquisition identifiers and a traceable record that links them to one specimen and treatment?")]
        request = doc.get("initial_hypotheses")
        if linked and not blocked and not pending:
            if request is None:
                diffraction = [key for key, record in records.items() if record["acquisition"]["modality"] == "xrd"]
                if len(diffraction) == 1:
                    request = dict(measurement=diffraction[0])
                elif diffraction:
                    missing = ["primary_diffraction_acquisition"]
                    initial["reason"] = "Several XRD acquisitions are available without a selected primary measurement"
                    questions = [dict(fields=missing, reason=initial["reason"], acquisition_ids=diffraction,
                                      question="Which diffraction acquisition should anchor the structure inference?")]
            if request is not None:
                initial, candidates, recovered, missing, questions = joint_intake_candidates(
                    request,out,leads,records,inputs,screening,binding,recovery)
        if linked and pending and not blocked:
            missing = ["verified_spatial_transform_and_calibration"]
            questions = [dict(fields=missing, reason=reason, question="Provide the approved native image pair, corresponding landmarks and calibrated pixel scales.")]
        body = dict(schema="sbq123-characterization-intake-result/2", intake_sha256=intake_sha,
                    status="BLOCKED" if blocked else "OBSERVED", reason=reason, specimen_linkage=binding_ref,
                    identity_status="declared_unverified" if linked else "unresolved",
                    evidence_relationships=relationships, contradictions=conflicts,
                    acquisition_inputs=inputs, measurements=records, constraints=all_constraints,
                    blocked_acquisitions=blocked_acquisitions, spatial_registration_error=spatial_failure,
                    pooled_constraints=sorted(screening) if linked and not blocked and not pending else [],
                    registered_spatial_relationships=[row for row in registration if linked and not blocked and row.get("application_status")=="applied"],
                    spatial_registration_assessment=registration,
                    initial_hypotheses=initial, candidates=candidates, recovery=recovered, next_questions=questions,
                    missing_for_measurement=[f"{key}/{field}" for key,row in inputs.items() for field in row["missing_for_measurement"]],
                    missing_for_model=missing, scientifically_qualified_for_dft=False,
                    execution_authorization=[], production_status="AWAITING_APPROVAL")
        write_json_exclusive(out / "result.json", body)
        published = True
    finally:
        if not published:
            rmtree(out)
    return body

def arguments(commands):
    action = commands.add_parser("characterize", help="Measure admitted experiments and evaluate structural alternatives")
    mode = action.add_mutually_exclusive_group(required=True)
    mode.add_argument("--case", type=Path)
    mode.add_argument("--intake", type=Path, help="Hash-bound single or multi-acquisition exploratory intake")
    action.add_argument("--plan", type=Path)
    action.add_argument("--out", required=True, type=Path)
    action.add_argument("--recover", action="store_true", help="Search public records for missing exploratory inputs")
    action.add_argument("--cod", action="append", default=[], help="Known public COD record locator, optionally repeated")
    action.add_argument("--exclude-cod", action="append", default=[], help="Hold a COD reference out of recovery")
    action.add_argument("--cod-offset", type=int, default=0)
    action.add_argument("--exclude-doi", action="append", default=[], help="Hold an entire reference publication out")
    action.add_argument("--compare-case", type=Path, help="Compare a second reviewed case without pooling its evidence")
    action.add_argument("--compare-plan", type=Path, help="Hash-bound measurement plan for the comparison case")


def cli(args):
    recovery = dict(cod=getattr(args, "cod", []), exclude_cods=getattr(args, "exclude_cod", []),
                    exclude_dois=getattr(args, "exclude_doi", []), cod_offset=getattr(args,"cod_offset",0))
    recover_enabled = getattr(args, "recover", False)
    if (recover_enabled and args.intake is None) or (any(recovery.values()) and not recover_enabled):
        raise ValueError("Public recovery requires --intake and --recover")
    if args.intake is not None:
        if args.plan or args.compare_case or args.compare_plan:
            raise ValueError("Exploratory intake cannot be combined with a reviewed case or comparison")
        result = run_intake(args.intake, args.out, recovery=recovery if recover_enabled else None)
        print(json.dumps(dict(status=result["status"], result=str(args.out / "result.json"),
                              reason=result.get("measurement", {}).get("error") or result.get("reason"),
                              missing=result["missing_for_measurement"] + result["missing_for_model"],
                              production_status=result["production_status"])))
        return 2 if result["status"] == "BLOCKED" else 0
    if args.plan is None:
        raise ValueError("Reviewed case characterization requires --plan")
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
