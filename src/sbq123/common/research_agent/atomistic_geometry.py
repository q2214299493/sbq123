"""Fixed, no-relax AdsMind operation in a separate installed interpreter."""
import json
import sys
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_bytes
from .atomistic_contract import source_bytes
from .contracts import Blocked, MAX_STRUCTURE_ATOMS, decode, fields, identifier, string


def bounded_geometry(path, read_structure):
    if len(read_structure(path)) > MAX_STRUCTURE_ATOMS:
        raise Blocked("Atomistic geometry exceeds the shared coordinate budget")


def generate(manifest, output):
    doc = decode(manifest.read_bytes())
    return generate_from_sources(manifest.parent, doc["sources"], doc["recipe"], output, reviewed_only=True)


def generate_from_sources(root, sources, recipe, output, *, reviewed_only=False):
    # The parent supplies a private snapshot. The model supplies no paths or arguments.
    data = {k: source_bytes(root, ref) for k, ref in sources.items()}
    plan = decode(data[recipe["plan"]])
    if plan.get("schema") == "sbq123-exploratory-adsorption/1":
        if reviewed_only:
            raise Blocked("Reviewed atomistic assignment cannot accept an exploratory adsorption plan")
        from .exploratory_adsorption import generate_exploratory
        return generate_exploratory(sources, data, recipe, plan, output)
    if plan.get("schema") == "sbq123-reviewed-rigid-adsorption/1":
        return reviewed_rigid_geometry(sources, data, recipe, plan, output)

    return generate_legacy(root, sources, data, recipe, plan, output)


def generate_legacy(root, sources, data, recipe, plan, output):
    from sbq123.common.compat import activate
    activate("mkm")
    from scripts.adsmind_lite.core import detect_surface_sites, generate_candidates, validate_candidates
    from scripts.adsmind_lite.adsmind_common import require_ase_structure, write_json
    from scripts.runtime_resources import resource_path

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


def slab_face(atoms, face):
    """Use the actual plane of the two periodic vectors to locate the exterior."""
    import numpy as np

    normal = np.cross(atoms.cell[0], atoms.cell[1])
    length = np.linalg.norm(normal)
    if length <= 1e-10 or abs(atoms.cell[2] @ normal) <= 1e-10:
        raise Blocked("Adsorption requires an oriented nondegenerate slab cell")
    normal *= np.sign(atoms.cell[2] @ normal) / length
    outward = normal if face == "top" else -normal
    plane = float(np.max(atoms.positions @ outward))
    return outward, plane


def vacuum_clearance(slab, fragment, root, outward, outer_plane):
    """Screen the approved site and a rigid straight path out of the selected face."""
    import numpy as np
    from ase.data import covalent_radii
    from ase.geometry import find_mic
    from .experimental_models import MIN_COVALENT_DISTANCE_FRACTION

    def displacement(points):
        delta = slab.positions[None, :, :] - points[:, None, :]
        return find_mic(delta.reshape(-1,3), slab.cell, pbc=slab.pbc)[0].reshape(delta.shape)

    tolerance = 1e-5
    radius = covalent_radii[slab.numbers]
    root_height = slab.positions[root] @ outward
    recessed = outer_plane-root_height > tolerance
    if recessed:
        # An exposed recess sees vacuum toward this face and substrate in the opposite direction.
        delta = displacement(slab.positions[[root]])[0]
        depth = delta @ outward
        occupied_column = np.linalg.norm(delta-depth[:,None]*outward,axis=1) < radius
        if np.any(occupied_column & (depth > tolerance)) or not np.any(occupied_column & (depth < -tolerance)):
            raise Blocked("Reviewed site is buried or its local exposure is unresolved")
    height = fragment.positions @ outward - root_height
    if np.any(height <= tolerance):
        raise Blocked("Adsorbate crosses or touches the local anchor plane")
    delta = displacement(fragment.positions)
    # Closest approach along t >= 0, where t is translation of the fragment into vacuum.
    advance = np.maximum(0,delta @ outward)
    closest = np.linalg.norm(delta-advance[:,:,None]*outward,axis=2)
    overlap = np.maximum(.65, MIN_COVALENT_DISTANCE_FRACTION *
                         (covalent_radii[fragment.numbers][:,None]+radius[None,:]))
    if np.any(closest < overlap):
        raise Blocked("Adsorbate has no collision-free directed path to vacuum")
    return dict(site_exposure="recessed" if recessed else "outermost",
                minimum_local_height_A=float(height.min()),
                minimum_vacuum_path_margin_A=float(np.min(closest-overlap)))


def append_reviewed_fragment(atoms, row, sources, data, slab, outward, outer_plane):
    import numpy as np
    from sbq123.common.artifacts.artifact_io import require_sha256
    from .configuration_geometry import structure
    from .measurement_images import number

    fields(row,"site","fragment","sha256","surface_atom","binding_atom","rotation","offset_A","contact_bounds_A")
    key = identifier(row["fragment"])
    if (key not in data or sources[key]["sha256"] != require_sha256(row["sha256"],label="adsorbate fragment")
            or sha256_bytes(data[key]) != row["sha256"]):
        raise Blocked("Adsorption placement does not bind the exact fragment")
    fragment = structure(data[key],"xyz",[False,False,False])
    if len(atoms) + len(fragment) > MAX_STRUCTURE_ATOMS:
        raise Blocked("Placement exceeds the shared coordinate budget")
    root, anchor = row["surface_atom"],row["binding_atom"]
    if type(root) is not int or not 0 <= root < len(slab) or type(anchor) is not int or not 0 <= anchor < len(fragment):
        raise Blocked("Adsorption placement needs valid mapped slab and fragment atoms")
    bounds = row["contact_bounds_A"]
    if not isinstance(bounds,list) or len(bounds)!=2:
        raise ValueError("Declare minimum and maximum contact distances in angstroms")
    lo, hi = (number(x,0,8) for x in bounds)
    rotation, offset = np.asarray(row["rotation"],dtype=float),np.asarray(row["offset_A"],dtype=float)
    if (rotation.shape!=(3,3) or not np.isfinite(rotation).all()
            or not np.allclose(rotation @ rotation.T,np.eye(3),atol=1e-7,rtol=0)
            or not np.isclose(np.linalg.det(rotation),1,atol=1e-7,rtol=0)
            or offset.shape!=(3,) or not np.isfinite(offset).all()):
        raise Blocked("Invalid reviewed rigid rotation or contact displacement")
    if float(outward@offset)<=0:
        raise Blocked("Placement displacement points through the selected slab face")
    fragment.positions = (fragment.positions-fragment.positions[anchor]) @ rotation.T + slab.positions[root]+offset
    accessibility = vacuum_clearance(slab,fragment,root,outward,outer_plane)
    height = fragment.positions @ outward - outer_plane
    start = len(atoms)
    atoms += fragment
    distance = atoms.get_distance(root,start+anchor,mic=True)
    if not lo<=distance<=hi:
        raise Blocked("Periodic contact differs from the reviewed distance range")
    return dict(site=identifier(row["site"]), fragment_sha256=row["sha256"], atoms=list(range(start,len(atoms))),
                surface_atom_0based=root, binding_atom_0based=anchor, min_image_contact_A=float(distance),
                species=fragment.get_chemical_formula(), minimum_exterior_height_A=float(height.min()),
                **accessibility)


def reviewed_rigid_geometry(sources, data, recipe, plan, output):
    """The AdsMind entry point accepts an independently pinned atom-mapped placement."""
    from sbq123.common.artifacts.artifact_io import write_json_exclusive
    from sbq123.common.evidence.trust import approved
    from .configuration_geometry import structure
    from .experimental_models import export, validate_geometry

    fields(plan,"schema","slab_sha256","surface_family","face","source","placements")
    fields(plan["source"],"locator","review_scope")
    string(plan["source"]["locator"])
    string(plan["source"]["review_scope"])
    plan_digest = sources[recipe["plan"]]["sha256"]
    raw = data[recipe["slab"]]
    plan_bytes = data.get(recipe["plan"])
    if (plan_bytes is None or sha256_bytes(plan_bytes) != plan_digest or decode(plan_bytes) != plan
            or plan["slab_sha256"] != sha256_bytes(raw) or sources[recipe["slab"]]["sha256"] != plan["slab_sha256"] or plan["surface_family"] != recipe["surface_family"]
            or plan["face"] not in ("top","bottom") or not approved("adsorption_placement",plan_digest)):
        raise Blocked("Adsorption needs independent exact slab, face and placement approval")
    if not isinstance(plan["placements"],list) or not 1 <= len(plan["placements"]) <= 4:
        raise ValueError("Supply up to four independently reviewed placements")
    atoms = structure(raw,"vasp",[True,True,False])
    slab = atoms.copy()
    count = len(slab)
    outward, outer_plane = slab_face(atoms,plan["face"])
    rows = [append_reviewed_fragment(atoms,row,sources,data,slab,outward,outer_plane) for row in plan["placements"]]
    if len({row["site"] for row in rows})!=len(rows):
        raise Blocked("Duplicate site identity in co-adsorption placement")
    validate_geometry(atoms)
    output.mkdir()
    receipt = export(output,"reviewed_placement",atoms,raw,[],dict(kind="reference"))
    mapping = {idx:i for i,idx in enumerate(receipt["output_to_generated_index_0based"])}
    for row in rows:
        row["output_indices_0based"] = [mapping[i] for i in row.pop("atoms")]
        row["parent_atom_output_index_0based"] = mapping[row["surface_atom_0based"]]
    receipt.update(path=output.name + "/" + receipt["path"], placement_sha256=plan_digest, source=plan["source"],
                   support_output_indices_0based=[mapping[i] for i in range(count)], placements=rows,
                   slab_sha256=plan["slab_sha256"], face=plan["face"], outward_normal=outward.tolist(),
                   outermost_plane_A=outer_plane, scientifically_qualified_for_dft=False,
                   accessibility_method="directed slab-normal path with periodic hard-contact screening",
                   authorization=[], execution_authorization=[], production_status="AWAITING_APPROVAL",
                   interpretation="Unrelaxed evidence-bound rigid geometry; adsorption stability is unresolved")
    write_json_exclusive(output/"result.json",{"reviewed_placement":receipt})


if __name__ == "__main__":
    try:
        generate(Path(sys.argv[1]), Path(sys.argv[2]))
    except (Blocked, ImportError, OSError, KeyError, ValueError, TypeError) as exc:
        print(json.dumps({"error": str(exc)}))
        raise SystemExit(2)
