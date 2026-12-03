"""Experimental characterization through the existing Research Case and Atomistic Strategy."""
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import json
from shutil import rmtree

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json, write_json_exclusive
from .contracts import Blocked, decode, fields, identifier, string
from .experimental_evidence import admit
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
    if method == "hrtem":
        if representation not in ("published_figure", "instrument_data"):
            raise ValueError("HRTEM FFT requires a calibrated raster")
        return lattice(raw, settings)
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
    if modality in ("xrd", "hrtem"):
        rows = result["peaks"] if modality == "xrd" else result["fringes"]
        kind = "diffraction_spacing" if modality == "xrd" else "fringe_spacing"
        return {f"{key}/{i}": dict(kind=kind, value=row["d_A"], uncertainty=row["uncertainty_d_A"], units="A",
                                   **({"normal_deg": row["projected_normal_deg"]} if kind == "fringe_spacing" else {}))
                for i, row in enumerate(rows) if "d_A" in row}
    if modality == "stem_eds":
        rows = result["thresholds"]
        return {f"{key}/0": dict(kind="element_distribution", value=[m["element"] for m in rows[0]["masks"]],
                                 scope=result["scope"], uncertainty=dict(registration_sigma_px=result["registration_sigma_px"],
                                                                         threshold_checks=rows))}
    if modality == "particle_size":
        if "fields" in result:
            threshold_medians = []
            for column in range(3):
                diameters = [v for scan in result["fields"] for v in scan["sensitivity"][column]["diameter_nm"]]
                if not diameters:
                    return {}
                from statistics import median
                threshold_medians.append(median(diameters))
            sensitivity = max(abs(v - result["quantiles"][1]) for v in threshold_medians)
        else:
            sensitivity = 0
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


def run(case_path, plan_path, output):
    case = Case(case_path)
    if not case.experiment:
        raise Blocked("No admitted experimental specimen and reviewed inventory")
    plan_path = Path(plan_path).resolve(strict=True)
    raw = bounded_bytes(plan_path)
    plan = fields(decode(raw), "schema", "case_sha256", "measurements", "references", "candidates")
    if plan["schema"] != "sbq123-experimental-model-plan/1" or plan["case_sha256"] != case.digest:
        raise Blocked("Characterization plan is bound to another Research Case")
    out = Path(output).resolve()
    if out.is_relative_to(case.path.parent) or out.is_relative_to(plan_path.parent):
        raise ValueError("Choose a fresh output path outside the input directories")
    recorded, constraints, excluded = measurements(case, plan["measurements"])
    out.mkdir()
    published = False
    try:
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
            constraints=constraints, candidates=candidates, retained_alternatives=viable, rejected_alternatives=[
                key for key, row in candidates.items() if row["qualification"]["outcome"] == "rejected"],
            structure_identification="unresolved", execution_authorization=[], production_status="AWAITING_APPROVAL",
        )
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


def cli(args):
    try:
        result = run(args.case, args.plan, args.out)
    except ModuleNotFoundError as exc:
        if exc.name in ("scipy", "PIL", "ase"):
            raise Blocked("Install the common wheel characterization and geometry extras for this operation") from exc
        raise
    print(json.dumps(dict(status="COMPLETED" if result["measurements"] else "BLOCKED",
                          measurements=len(result["measurements"]), alternatives=result["retained_alternatives"],
                          production_status=result["production_status"])))
    return 0 if result["measurements"] else 2
