"""Bounded public evidence discovery for exploratory crystal candidates."""
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sbq123.common.artifacts.artifact_io import sha256_bytes, write_json_exclusive
from .contracts import Blocked, decode, string

COD = "https://qiserver.ugr.es/cod"
DOI = re.compile(r"10\.\d{4,9}/\S+")
MAX_PUBLIC_BYTES = 512 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def public_bytes(url):
    """GET a caller-constructed public endpoint without following redirects."""
    request = Request(url, headers={"User-Agent": "SBQ123-structure-research/1"})
    with build_opener(NoRedirect).open(request, timeout=8) as response:
        data = response.read(MAX_PUBLIC_BYTES + 1)
    if len(data) > MAX_PUBLIC_BYTES:
        raise ValueError("Public response exceeds the evidence byte limit")
    return data


def bare_doi(value):
    value = string(value).strip().lower()
    if not DOI.fullmatch(value):
        raise ValueError("Expected a bare DOI")
    return value


def accession(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{7}", value):
        raise ValueError("Expected a seven-digit COD accession")
    return value


def formula_counts(value):
    from ase.data import atomic_numbers
    from ase.formula import Formula

    counts = Formula(string(value), strict=True).reduce()[0].count()
    if not counts or "X" in counts or any(e not in atomic_numbers for e in counts):
        raise ValueError("Expected a chemical formula with real elements")
    return counts


def original_record(publication):
    """Discover primary and supplementary links without assuming their contents."""
    zenodo = re.fullmatch(r"10\.5281/zenodo\.(\d+)", publication)
    if zenodo:
        url = "https://zenodo.org/api/records/" + zenodo[1]
        raw = public_bytes(url)
        obj = decode(raw)
        if bare_doi(obj["doi"]) != publication:
            raise ValueError("Repository DOI differs from requested publication")
        return url, raw, [dict(kind="deposited_file", name=entry["key"],
                               url=entry["links"]["self"]) for entry in obj.get("files", [])[:8]]
    url = "https://api.crossref.org/works/" + quote(publication, safe="")
    raw = public_bytes(url)
    row = decode(raw)["message"]
    if bare_doi(row["DOI"]) != publication:
        raise ValueError("Crossref DOI differs from requested publication")
    links = [dict(kind="publication", url=row.get("URL") or "https://doi.org/" + publication)]
    links.extend(dict(kind="registered_link", url=x["URL"]) for x in row.get("link", [])[:5] if x.get("URL"))
    links.extend(dict(kind=kind, doi=x["id"]) for kind, entries in row.get("relation", {}).items()
                 if kind in {"is-supplemented-by", "references", "has-part", "is-referenced-by"}
                 for x in entries[:3] if x.get("id-type") == "doi")
    return url, raw, links


def cod_catalog(formula):
    values = formula_counts(formula)
    if "C" in values:
        order = [e for e in ("C", "H") if e in values] + sorted(values.keys() - {"C", "H"})
    else:
        order = sorted(values)
    if len(order) > 8:
        raise ValueError("COD discovery supports at most eight distinct elements")
    normalized = " ".join(e + (str(values[e]) if values[e] != 1 else "") for e in order)
    params = dict(formula=normalized, format="json", strictmin=len(order), strictmax=len(order))
    params.update({f"el{i}": element for i, element in enumerate(order, 1)})
    url = COD + "/result?" + urlencode(params)
    raw = public_bytes(url)
    rows = decode(raw)
    if not isinstance(rows, list):
        raise ValueError("Expected COD search records")
    matching = [row for row in rows if isinstance(row, dict) and "file" in row and "formula" in row
                and row["formula"].strip(" -") == normalized]
    matching.sort(key=lambda row: (not bool(row.get("doi")), str(row["file"])))
    return url, raw, [accession(str(row["file"])) for row in matching]


def decode_crystal(raw, code, formula, excluded_dois):
    """Recover an ordered crystal description, checking formula and independent source."""
    import numpy as np
    from ase.io.cif import parse_cif

    from .construction_geometry import expand_ordered_crystal, read_bulk
    from .experimental_models import validate_geometry

    blocks = list(parse_cif(BytesIO(raw)))
    if len(blocks) != 1 or blocks[0].name != code:
        raise ValueError("COD block differs from requested accession")
    block = blocks[0]
    if str(block.get("_cod_database_code", code)) != code:
        raise ValueError("Inconsistent accession in COD block")
    doi = bare_doi(block.get("_journal_paper_doi") or "")
    if doi in excluded_dois:
        raise Blocked("Target or sealed reference publication cannot supply a structural prior")
    counts = formula_counts(formula)
    if formula_counts(block["_chemical_formula_sum"].replace(" ", "")) != counts:
        raise Blocked("COD chemical formula differs from the requested material")
    if any(x != 1.0 for x in block.get("_atom_site_occupancy", [])):
        raise Blocked("Partial or mixed occupancy requires an explicit realization")
    pressure = block.get("_diffrn_ambient_pressure")
    temperature = block.get("_diffrn_ambient_temperature", block.get("_cell_measurement_temperature"))
    if ((pressure is not None and (type(pressure) not in (int, float) or not 0 <= pressure <= 200))
            or (temperature is not None and (type(temperature) not in (int, float) or not 270 <= temperature <= 330))):
        raise Blocked("Outside the supported near-ambient database-prior scope")
    atoms = read_bulk(raw, "cif")
    if formula_counts(atoms.get_chemical_formula()) != counts:
        raise Blocked("Expanded COD composition differs from the requested material")
    sg = atoms.info.get("spacegroup")
    if sg is None:
        raise Blocked("COD structure lacks a readable space group")
    elements = block.get_symbols()
    required_axes = [block.get("_atom_site_fract_" + axis) for axis in "xyz"]
    if any(not isinstance(values, list) for values in required_axes):
        raise Blocked("COD prior must declare explicit fractional sites")
    sites = [dict(element=e, fractional=[float(v % 1) for v in coordinates])
             for e, coordinates in zip(elements, zip(*required_axes, strict=True), strict=True)]
    cell = atoms.cell.cellpar().tolist()
    crystal = dict(formula=formula, space_group=sg.no, setting=sg.setting, cell_A_deg=cell, sites=sites)
    expanded = expand_ordered_crystal(formula, sg.no, sg.setting, cell, sites)
    validate_geometry(expanded)
    # Regenerating the CIF with the standard ASE setting must preserve each site.
    left = sorted(zip(atoms.get_chemical_symbols(), (np.round(atoms.get_scaled_positions(), 6) % 1).tolist()))
    right = sorted(zip(expanded.get_chemical_symbols(), (np.round(expanded.get_scaled_positions(), 6) % 1).tolist()))
    if left != right:
        raise Blocked("CIF uses coordinates or symmetry operations outside the standard construction setting")
    return crystal, dict(doi=doi, temperature_K=temperature, pressure_kPa=pressure,
                         sample_note=block.get("_pd_spec_description") or block.get("_chemical_name_mineral"))


def diffraction_prior(crystal, metadata, code):
    """Convert a reviewed-coordinate candidate to the existing diffraction-prior contract."""
    c = crystal
    group, setting = c["space_group"], c["setting"]
    hexagonal = 143 <= group <= 194
    if group < 16 or not all(abs(a - b) < .0001 for a, b in zip(
            c["cell_A_deg"][3:], (90, 90, 120 if hexagonal else 90), strict=True)):
        return None
    if hexagonal and setting != 1:
        return None
    return dict(role="sample", source=dict(doi=metadata["doi"], locator="COD:" + code),
                formula=c["formula"], space_group=group, setting=setting, cell_A=c["cell_A_deg"][:3],
                sites=c["sites"], surfaces=[], relative_cell_bound=.015,
                **({"axis_convention": "hexagonal"} if hexagonal else {}))


def store_bytes(folder, name, raw, url):
    with (folder / name).open("xb") as f:
        f.write(raw)
    return dict(path=name, sha256=sha256_bytes(raw), origin=url)


def recover(folder, *, formula=None, publication=None, cod=(), exclude_cods=(), exclude_dois=()):
    """Store public artifacts and conditional parents; retain errors and unresolved links."""
    if formula is not None:
        formula_counts(formula)
    publication = bare_doi(publication) if publication else None
    excluded = {bare_doi(value) for value in exclude_dois} | ({publication} if publication else set())
    skipped = {accession(value) for value in exclude_cods}
    requested = list(dict.fromkeys(accession(value) for value in cod))
    if len(requested) > 5:
        raise ValueError("Supply at most five COD accessions per recovery")
    folder.mkdir()
    result = dict(scope="exploratory_public_references", retrieved_utc=datetime.now(timezone.utc).isoformat(),
                  formula=formula, publication=publication, published_links=[], structures={}, events=[],
                  exclusions=dict(cod=sorted(skipped), dois=sorted(excluded)), execution_authorization=[])
    if publication:
        try:
            url, raw, links = original_record(publication)
            result["original_record"] = store_bytes(folder, "original.json", raw, url)
            result["published_links"] = links
        except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
            result["events"].append(dict(stage="original_publication", status="unavailable", reason=str(exc)))
    if formula and not requested:
        try:
            url, raw, requested = cod_catalog(formula)
            result["catalog"] = store_bytes(folder, "cod-search.json", raw, url)
        except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
            result["events"].append(dict(stage="cod_discovery", status="unavailable", reason=str(exc)))
    if not formula:
        result["events"].append(dict(stage="cod_discovery", status="needs_formula", reason="Structural search requires a declared composition"))
    for code in [c for c in dict.fromkeys(requested) if c not in skipped][:5] if formula else []:
        url = f"{COD}/{code}.cif"
        try:
            raw = public_bytes(url)
            ref = store_bytes(folder, code + ".cif", raw, url)
            crystal, meta = decode_crystal(raw, code, formula, excluded)
            prior = diffraction_prior(crystal, meta, code)
            result["structures"]["cod_" + code] = dict(source=ref, metadata=meta, crystal=crystal, diffraction_prior=prior,
                scope="different or unverified specimen; ordered-sites prior only")
        except (URLError, OSError, ValueError, KeyError, TypeError, Blocked) as exc:
            result["events"].append(dict(stage="cod_structure", accession=code, status="excluded", reason=str(exc)))
    result["status"] = "references_available" if result["structures"] else "no_eligible_reference"
    write_json_exclusive(folder / "recovery.json", result)
    return result


def portable_bulk_formats(path, root):
    """Write CIF and extended XYZ after checking element order and periodic coordinates."""
    from io import StringIO

    import numpy as np
    from ase.io import read, write

    atoms = read(path, format="vasp")
    formats = {}
    for suffix, fmt in ((".xyz", "extxyz"), (".cif", "cif")):
        stream = BytesIO() if fmt == "cif" else StringIO()
        write(stream, atoms, format=fmt)
        payload = stream.getvalue()
        stream.seek(0)
        restored = read(stream, format=fmt)
        delta = restored.get_scaled_positions() - atoms.get_scaled_positions()
        if (restored.get_chemical_symbols() != atoms.get_chemical_symbols() or not restored.pbc.all()
                or not np.allclose(restored.cell.cellpar(), atoms.cell.cellpar(), atol=1e-6, rtol=0)
                or not np.allclose(delta - np.rint(delta), 0, atol=1e-6, rtol=0)):
            raise Blocked("Portable format does not preserve the frozen bulk geometry and mapping")
        target = path.with_suffix(suffix)
        raw = payload if isinstance(payload, bytes) else payload.encode("utf-8")
        with target.open("xb") as f:
            f.write(raw)
        formats[fmt] = dict(path=target.relative_to(root).as_posix(), sha256=sha256_bytes(raw))
    return formats


def merge_description(declared, recovered):
    """Keep provided fields; inherit missing sites only within the declared cell setting."""
    import numpy as np

    for key in ("space_group", "setting"):
        if key in declared and declared[key] != recovered[key]:
            raise Blocked("Independent crystal disagrees with the declared " + key)
    if "cell_A_deg" in declared:
        a, b = declared["cell_A_deg"], recovered["cell_A_deg"]
        if (not isinstance(a, list) or len(a) != 6 or not np.isfinite(a).all()
                or not np.allclose(a[:3], b[:3], rtol=.015, atol=0)
                or not np.allclose(a[3:], b[3:], rtol=0, atol=.2)):
            raise Blocked("Independent crystal is outside the declared cell compatibility window")
    return recovered | declared


def literature_candidates(out, declared, structures, source):
    from .construction_geometry import read_bulk
    from .experimental_models import export

    candidates, failures = {}, {}
    supplied = {"formula", "space_group", "setting", "cell_A_deg", "sites"}
    records = {"declared_crystal": dict(crystal=declared, source=source)} if declared.keys() == supplied else structures
    for key, row in records.items():
        try:
            description = merge_description(declared, row["crystal"])
            filename = key + "-description.json"
            write_json_exclusive(out / filename, description)
            raw = (out / filename).read_bytes()
            atoms = read_bulk(raw, "crystal_description")
            result = export(out, key, atoms, raw, [], dict(kind="reference"))
            result["formats"] = portable_bulk_formats(out / result["path"], out)
            result["constructed_description"] = dict(path=filename, sha256=sha256_bytes(raw))
            result["parameter_provenance"] = {
                field: dict(kind="user_provided", source=source) if field in declared
                else dict(kind="independent_database", source={"path": "recovery/" + row["source"]["path"],
                           "sha256": row["source"]["sha256"], "origin": row["source"]["origin"]})
                for field in description}
            result["qualification"] = dict(outcome="exploratory_ordered_candidate", geometry_validated=True,
                scientifically_qualified_for_dft=False, execution_authorization=[])
            result["identity_status"] = "unverified_target_specimen"
            candidates[key] = result
        except (Blocked, ValueError) as exc:
            failures[key] = str(exc)
    return candidates, failures


def arguments(commands):
    action = commands.add_parser("recover-structure", help="Complete a crystal description using public crystal records")
    action.add_argument("--formula")
    action.add_argument("--description", type=Path)
    action.add_argument("--publication-doi")
    action.add_argument("--cod", action="append", default=[])
    action.add_argument("--exclude-cod", action="append", default=[])
    action.add_argument("--exclude-doi", action="append", default=[])
    action.add_argument("--out", type=Path, required=True)


def cli(args):
    import json
    from .construction_geometry import crystal_description
    from .tools import bounded_bytes

    declared = {}
    source = None
    if args.description:
        raw = bounded_bytes(args.description)
        declared = crystal_description(raw, partial=True)
    if args.formula:
        formula_counts(args.formula)
        if "formula" in declared and formula_counts(declared["formula"]) != formula_counts(args.formula):
            raise ValueError("Formula disagrees with the supplied description")
        declared.setdefault("formula", args.formula)
    out = args.out.resolve()
    out.mkdir()
    if args.description:
        source = store_bytes(out, "user-description.txt", raw, "user description")
    elif args.formula:
        source = dict(origin="explicit command-line formula")
    recovered = recover(out / "recovery", formula=declared.get("formula"), publication=args.publication_doi,
                        cod=args.cod, exclude_cods=args.exclude_cod, exclude_dois=args.exclude_doi)
    candidates, failures = literature_candidates(out, declared, recovered["structures"], source)
    needed = ["formula"] if not declared.get("formula") else ["source_bound_ordered_sites"] if not candidates else []
    result = dict(status="exploratory_candidates" if candidates else "needs_evidence", candidate_count=len(candidates),
                  candidates=candidates, excluded=failures, missing=needed, recovery="recovery/recovery.json",
                  scientifically_qualified_for_dft=False, execution_authorization=[], production_status="AWAITING_APPROVAL")
    write_json_exclusive(out / "result.json", result)
    print(json.dumps({k:result[k] for k in ("status", "candidate_count", "missing", "production_status")}))
    return 0 if candidates else 2
