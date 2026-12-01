"""Read-only configuration review for the existing Atomistic Strategy Specialist."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_file
from .atomistic_contract import source_bytes
from .contracts import Blocked, decode, identifier, string


def evidence_rows(row, sources):
    from scripts.adsmind_lite.evidence_lifecycle import require_transferable

    out = []
    for item in row.get("evidence", []):
        kind, note = item["kind"], string(item["note"])
        if kind not in ("direct_literature", "related_literature", "existing_calculation", "geometry_hypothesis", "unsupported"):
            raise ValueError("Unknown evidence class")
        key = item.get("source")
        if kind in ("direct_literature", "related_literature", "existing_calculation") and not key:
            raise ValueError("Evidence needs a registered source")
        if key is not None and key not in sources:
            raise ValueError("Unknown evidence reference")
        binding = {}
        if kind in ("direct_literature", "existing_calculation"):
            scope = row["context"]
            for name in ("phase", "setting", "facet", "conditions", "motif"):
                string(scope[name])
            if scope["motif"] != row["motif"]:
                raise Blocked("Evidence motif differs from the assessed motif")
            target = dict(
                domain=string(row.get("evidence_domain", "surface_adsorption")),
                scope=string(row.get("evidence_scope", "motif_selection")),
                compatibility=dict(scope, structure_sha256=sha256_bytes(sources[row["structure"]])),
            )
            record = decode(sources[key])
            require_transferable(record, target)
            expected = "literature_claim" if kind == "direct_literature" else "calculated_result"
            if record["claim"]["type"] != expected:
                raise Blocked("Evidence type differs from reviewed source")
            claim = record["claim"]
            note = claim["statement"]
            relationship = claim["evidence_relationship"]
            normalized = relationship.strip().casefold()
            polarity = "unclassified"
            if normalized == "supports":
                polarity = "supporting"
            elif normalized in {"contradicts", "refutes", "disputes", "opposes"}:
                polarity = "contradicting"
            binding = dict(claim_id=claim["id"], evidence_relationship=relationship, polarity=polarity)
        out.append(dict(kind=kind, note=note, source=key, sha256=sha256_bytes(sources[key]) if key else None, **binding))
    return out


def check_site_class(row, meta):
    site_class = meta.get("planned_site_class")
    for name in ("site_class", "planned_site_class"):
        if name in row and site_class != row[name]:
            raise Blocked("AdsMind planned site class differs from requested site")
    if "planned_site_id" in row and row["planned_site_id"] != meta.get("planned_site_id"):
        raise Blocked("AdsMind planned site ID differs from requested site")
    if site_class and "planned_site_id" in meta and "surface_name" in meta:
        if not meta["planned_site_id"].startswith(f"{meta['surface_name']}__{site_class}__"):
            raise Blocked("AdsMind planned site class differs from its canonical site ID")


def check_adsmind(row, sources, atoms, raw):
    from .configuration_geometry import indices

    meta = decode(sources[row["adsmind_metadata"]])
    ids = [i + 1 for i in meta["adsorbate_indices_structure_0based"]]
    indices(ids, len(atoms))
    if type(meta.get("slab_atom_count")) is not int or meta["slab_atom_count"] != len(atoms) - len(ids):
        raise Blocked("AdsMind slab atom count differs from assigned substrate")
    if "motif_id" in meta and meta["motif_id"] != row["motif"]:
        raise Blocked("AdsMind motif ID differs from requested motif")
    check_site_class(row, meta)
    for field in ("structure_sha256", "initial_structure_sha256", "poscar_sha256", "initial_poscar_sha256"):
        if field in meta and meta[field] != sha256_bytes(raw):
            raise Blocked("AdsMind structure hash differs from assigned coordinates")
    for field in ("slab_sha256", "clean_slab_sha256", "surface_structure_sha256", "surface_sha256"):
        if field in meta and (row.get("reference") not in sources or meta[field] != sha256_bytes(sources[row["reference"]])):
            raise Blocked("AdsMind slab hash requires a matching assigned reference")
    if "reference_map" in row:
        mapping = meta["slab_original_to_structure_0based"]
        if row["reference_map"] != [mapping[str(i)] + 1 for i in range(len(mapping))]:
            raise Blocked("Reference permutation differs from AdsMind metadata")
    if ids != row["adsorbate"] or meta["atom_symbols"] != [atoms[i - 1].symbol for i in ids]:
        raise Blocked("AdsMind mapping differs from assigned coordinates")


def bind_site(row, sources, atoms, raw):
    status = None

    if "site_manifest" in row:
        doc = decode(sources[row["site_manifest"]])
        if doc.get("clean_slab_sha256") != sha256_bytes(raw):
            raise Blocked("Site manifest is bound to a different coordinate file")
        hits = [s for s in doc["explicit_sites"] if s["site_id"] == row["site_id"]]
        if len(hits) != 1 or hits[0]["support_indices_1based"] != row["support"]:
            raise Blocked("Site definition differs from assigned supports")
        site = hits[0]
        for field in ("site_class", "planned_site_class"):
            if field in row and row[field] != site["site_class"]:
                raise Blocked("Requested class differs from site manifest")
        row = dict(row, fractional_xy=site["fractional_xy"], site_class=site["site_class"])
        status = dict(
            site_id=site["site_id"],
            site_class=site["site_class"],
            explicitly_validated=site.get("explicitly_validated") is True,
            manifest_sha256=sha256_bytes(sources[row["site_manifest"]]),
        )
    if "adsmind_metadata" in row:
        check_adsmind(row, sources, atoms, raw)
    return row, status


def reviewed_support(evidence, kind, fallback):
    polarities = {item["polarity"] for item in evidence if item["kind"] == kind}
    if "contradicting" in polarities:
        return "contested" if "supporting" in polarities else "contradicting reviewed evidence"
    if "supporting" in polarities:
        return "direct reviewed" if kind == "direct_literature" else "reviewed matching claim"
    return "unclassified reviewed relationship" if polarities else fallback


def assess_row(row, sources):
    from .configuration_geometry import measure, structure

    fmt, pbc = row["format"], row["pbc"]
    raw = sources[row["structure"]]
    atoms = structure(raw, fmt, pbc)
    if row["representation"] not in ("coordinates", "schematic"):
        raise ValueError("Unknown representation")
    reference = None
    if "reference" in row:
        reference = structure(sources[row["reference"]], row.get("reference_format", fmt), pbc)
    row, site = bind_site(row, sources, atoms, raw)
    geo = measure(atoms, row, reference)
    evidence = evidence_rows(row, sources)
    kinds = {e["kind"] for e in evidence}
    reasons = []
    if site and not site["explicitly_validated"]:
        reasons.append("Site manifest entry requires owner review.")
    for item in evidence:
        if item.get("polarity") in {"contradicting", "unclassified"}:
            reasons.append(f"Reviewed claim {item['claim_id']} ({item['source']}): {item['evidence_relationship']}.")
    obstacles = (geo["axial_clearance"] or {}).get("above_support_atoms", [])
    mapping = geo["reference_mapping"]
    if geo["overlaps"]:
        reasons.append("Distances below the declared separation limit; inspect indexed pairs and image shifts.")
    if obstacles:
        reasons.append(f"Surface-normal approach passes projected atoms {obstacles}.")
    if mapping and not mapping["same_cell"]:
        reasons.append("Reference cell differs; no same-cell displacement comparison.")
    if mapping and mapping["same_cell"] and mapping["max_displacement_A"] > row.get("reference_tolerance_A", 1e-6):
        reasons.append("Mapped substrate displacement exceeds the reference tolerance; review lattice changes.")
    if row["representation"] == "schematic":
        reasons.append("Only support coordinates exist; placement requires owner review.")
    if row.get("fixture", False):
        reasons.append("Transfer fixture only.")
    if "unsupported" in kinds:
        reasons.append("An unverified assumption affects this candidate.")
    if row["adsorbate"] and not mapping:
        reasons.append("Substrate identity lacks a reference mapping.")
    disposition = "rejected" if geo["overlaps"] else ("caution" if reasons else "recommended_for_review")
    dims = dict(
        structural_validity="declared separation violated" if geo["overlaps"] else "coordinate screen passed",
        geometric_accessibility=("projected obstruction" if obstacles else "axial probe clear")
        if geo["axial_clearance"]
        else "not evaluated",
        literature_support=reviewed_support(
            evidence, "direct_literature", "related only" if "related_literature" in kinds else "unavailable"
        ),
        existing_calculation_support=reviewed_support(evidence, "existing_calculation", "unavailable"),
        scientific_uncertainty=row["questions"],
        computational_readiness="blocked by geometry" if geo["overlaps"] else "requires independent execution and scientific review",
    )
    roles = ["adsorbate" if i + 1 in row["adsorbate"] else "substrate" for i in range(len(atoms))]
    return atoms, dict(
        id=row["id"],
        motif=string(row["motif"]),
        structure_kind=string(row["structure_kind"]),
        representation=row["representation"],
        structure_sha256=sha256_bytes(raw),
        periodic_axes=pbc,
        index_map=[
            dict(index=i + 1, element=a.symbol, role=roles[i], support=i + 1 in row["support"], position_A=a.position.tolist())
            for i, a in enumerate(atoms)
        ],
        site_manifest_entry=site,
        geometry=geo,
        evidence=evidence,
        dimensions=dims,
        disposition=disposition,
        reasons=reasons,
    )


def bound_sources(doc, refs, root):
    from .construction import VALIDATOR

    if not isinstance(doc["sources"], dict) or not 1 <= len(doc["sources"]) <= 32:
        raise ValueError("Expected 1–32 bound sources")
    data = {}
    for key, source in doc["sources"].items():
        identifier(key)
        if refs[key]["sha256"] != source["sha256"]:
            raise Blocked("Assessment source differs from Director binding")
        data[key] = source_bytes(root, refs[key])
    if doc.get("spec"):
        if not VALIDATOR.is_valid(decode(data[doc["spec"]])):
            raise ValueError("Invalid CatalystModelSpec reference")
    return data


def export(manifest_bytes, refs, root, output):
    from .construction_geometry import activate_construction_runtime

    activate_construction_runtime()
    try:
        from .configuration_geometry import positive
        from .structure_views import VIEWS, plot_views
    except ModuleNotFoundError as exc:
        if exc.name not in ("ase", "matplotlib"):
            raise
        raise Blocked("Install the geometry and visualization extras for structure assessment") from exc

    doc = decode(manifest_bytes)
    if doc["version"] != "structure-assessment/1":
        raise ValueError("Unknown assessment version")
    objective = string(doc["objective"])
    data = bound_sources(doc, refs, root)
    candidates = doc["candidates"]
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 6:
        raise ValueError("Expected 1–6 candidate configurations")
    ids = [identifier(row["id"]) for row in candidates]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate candidate ID")
    views = doc.get("views", list(VIEWS))
    if not isinstance(views, list) or not views or not set(views) <= set(VIEWS) or len(set(views)) != len(views):
        raise ValueError("Invalid view selection")
    radius = positive(doc.get("local_radius_A", 4.5), 20)
    digest = sha256_bytes(manifest_bytes)
    if output.exists():
        raise Blocked("Assessment output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "package"
        folder.mkdir()
        items, results = [], []
        for row in candidates:
            if not isinstance(row["questions"], list) or not row["questions"]:
                raise ValueError("Declare unresolved scientific questions")
            for q in row["questions"]:
                string(q)
            atoms, result = assess_row(row, data)
            items.append((atoms, dict(row, disposition=result["disposition"]), result["geometry"]))
            results.append(result)
        rendered = plot_views(items, views, radius, folder)
        # Archive original bytes; POSCAR atom order and scalar spellings are evidence.
        inputs = folder / "inputs"
        inputs.mkdir()
        inventory = {}
        for index, (key, raw) in enumerate(data.items()):
            name = f"inputs/{index:02d}-{key}"
            (folder / name).write_bytes(raw)
            inventory[key] = dict(path=name, sha256=sha256_bytes(raw))
        (folder / "request.json").write_bytes(manifest_bytes)
        report = dict(
            version=doc["version"],
            objective=objective,
            manifest_sha256=digest,
            sources=inventory,
            spec=doc.get("spec"),
            views=rendered,
            candidates=results,
            execution_authorized=False,
        )
        (folder / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8", newline="\n")
        hashes = {p.relative_to(folder).as_posix(): sha256_file(p) for p in sorted(folder.rglob("*")) if p.is_file()}
        (folder / "SHA256SUMS.txt").write_text("".join(f"{v}  {k}\n" for k, v in hashes.items()), encoding="utf8", newline="\n")
        folder.rename(output)
    return dict(
        package=output.name,
        manifest_sha256=digest,
        report_sha256=hashes["report.json"],
        manifest_file_sha256=sha256_file(output / "SHA256SUMS.txt"),
        candidates=[dict(id=r["id"], disposition=r["disposition"], dimensions=r["dimensions"], reasons=r["reasons"]) for r in results],
    )


def verify(folder, record):
    manifest = folder / "SHA256SUMS.txt"
    if sha256_file(manifest) != record["manifest_file_sha256"]:
        raise Blocked("Changed assessment inventory")
    for line in manifest.read_text(encoding="utf8").splitlines():
        digest, name = line.split("  ", 1)
        path = (folder / name).resolve(strict=True)
        if not path.is_relative_to(folder.resolve()) or sha256_file(path) != digest:
            raise Blocked("Changed assessment artifact: " + name)


def arguments(commands):
    cmd = commands.add_parser("assess-structures", help="Render and assess a hash-bound structure comparison")
    cmd.add_argument("--manifest", required=True, type=Path)
    cmd.add_argument("--sha256", required=True)
    cmd.add_argument("--out", required=True, type=Path)


def cli(args):
    path = args.manifest.resolve()
    raw = source_bytes(path.parent, dict(path=path.name, sha256=args.sha256))
    print(json.dumps(export(raw, decode(raw)["sources"], path.parent, args.out.resolve())))
    return 0
