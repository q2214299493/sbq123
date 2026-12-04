"""Fixed, no-relax AdsMind operation in a separate installed interpreter."""
import json
import sys
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_bytes
from .atomistic_contract import source_bytes
from .contracts import Blocked, MAX_STRUCTURE_ATOMS, decode, identifier


def bounded_geometry(path, read_structure):
    if len(read_structure(path)) > MAX_STRUCTURE_ATOMS:
        raise Blocked("Atomistic geometry exceeds the shared coordinate budget")


def generate(manifest, output):
    doc = decode(manifest.read_bytes())
    return generate_from_sources(manifest.parent, doc["sources"], doc["recipe"], output)


def generate_from_sources(root, sources, recipe, output):
    # The parent supplies a private snapshot. The model supplies no paths or arguments.
    from sbq123.common.compat import activate
    activate("mkm")
    from scripts.adsmind_lite.core import detect_surface_sites, generate_candidates, validate_candidates
    from scripts.adsmind_lite.adsmind_common import require_ase_structure, write_json
    from scripts.runtime_resources import resource_path

    data = {k: source_bytes(root, ref) for k, ref in sources.items()}
    plan = decode(data[recipe["plan"]])
    surface = identifier(plan["surface_name"])
    if len(plan["species_plans"]) != 1:
        raise Blocked("This capability requires one reviewed adsorbate species")
    row = plan["species_plans"][0]
    species = identifier(row["species"])
    if (row.get("plan_source") != "reviewed_local_species_rule" or row.get("decision") != "READY"
            or row.get("surface") != surface or "reviewed_template_bundle" in row):
        raise Blocked("Missing reviewed local generation plan")
    evidence = row["evidence"]
    by_hash = {ref["sha256"]: key for key, ref in sources.items()}
    if (evidence.get("source_sha256") not in by_hash or
            evidence.get("clean_slab_sha256") != sources[recipe["slab"]]["sha256"]):
        raise Blocked("Plan does not bind the assigned slab and parent review")
    motifs = row["candidates"]
    if not 1 <= len(motifs) <= 8:
        raise Blocked("Candidate batch exceeds the delegated geometry budget")
    receipts = {}
    for motif in motifs:
        mid = identifier(motif["motif_id"])
        if ("reviewed_structure_template" in motif or motif.get("build_mode") != "configured_geometry"
                or motif.get("build_ready") is not True):
            raise Blocked("Missing reviewed placement prerequisite")
        ref = motif["local_review_reference"]
        if ref["sha256"] not in by_hash:
            raise Blocked("Missing reviewed calculation receipt")
        receipt = decode(data[by_hash[ref["sha256"]]])
        if (receipt.get("document_kind") != "registry_excel_promotion_receipt"
                or not ref["registry_id"] or receipt.get("registry_id") != ref["registry_id"]):
            raise Blocked("Candidate calculation identity mismatch")
        receipts[mid] = {"registry_id": ref["registry_id"], "receipt_sha256": ref["sha256"]}
    slab = root / sources[recipe["slab"]]["path"]
    bounded_geometry(slab, require_ase_structure)
    config = {k: resource_path(f"configs/adsmind_lite/{k}.yaml")
              for k in ("surfaces", "site_rules", "adsorbate_rules", "analysis_rules")}
    explicit = root / sources[recipe["sites"]]["path"] if "sites" in recipe else None
    sites = detect_surface_sites(slab, surface, recipe["surface_family"], config["surfaces"], config["site_rules"], explicit)
    if sites["status"] != "PASS" or sites["needs_review"]:
        raise Blocked("Site detection requires owner review")
    output.mkdir()
    sitefile = output / "sites.json"
    write_json(sitefile, sites)
    planfile = root / sources[recipe["plan"]]["path"]
    generated = generate_candidates(slab, sitefile, [species], config["adsorbate_rules"], output, planfile,
                                    backend_mode="no_relax", require_distinct_site_classes=True)
    validated = validate_candidates(output, config["surfaces"], config["adsorbate_rules"], config["analysis_rules"],
                                    plan_path=planfile)
    if not generated or {r["candidate_id"] for r in generated} != {r["candidate_id"] for r in validated}:
        raise Blocked("Incomplete geometry validation")
    write_json(output / "validation.json", validated)
    candidates = {}
    for candidate in validated:
        if candidate["validation_passed"] is not True:
            raise Blocked("Geometry validation failed: " + candidate["reason_code"])
        path = Path(candidate["initial_structure"]).resolve(strict=True)
        if not path.is_relative_to(output.resolve()):
            raise ValueError("Unexpected candidate output")
        bounded_geometry(path, require_ase_structure)
        mid = candidate["motif_id"]
        candidates[candidate["candidate_id"]] = dict(path=path.relative_to(output.parent).as_posix(),
            sha256=sha256_bytes(path.read_bytes()), site=candidate["planned_site_class"], motif=mid, adsorbate=species,
            geometry="validated_initial_geometry", **receipts[mid])
    write_json(output / "result.json", candidates)


if __name__ == "__main__":
    try:
        generate(Path(sys.argv[1]), Path(sys.argv[2]))
    except (Blocked, ImportError, OSError, KeyError, ValueError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}))
        raise SystemExit(2)
