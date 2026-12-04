"""Bounded public evidence discovery for exploratory crystal candidates."""
from datetime import datetime, timezone
from fractions import Fraction
from math import gcd, isfinite, lcm
from io import BytesIO
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sbq123.common.artifacts.artifact_io import sha256_bytes, write_json_exclusive
from .contracts import Blocked, decode, string

COD = "https://qiserver.ugr.es/cod"
DOI = re.compile(r"10\.\d{4,9}/\S+")
MAX_PUBLIC_BYTES = 512 * 1024
CRYSTAL_FIELDS = {"formula", "space_group", "setting", "cell_A_deg", "sites"}
MAX_COD_INSPECTED = 24
MAX_COD_SELECTED = 5
MAX_COD_CATALOG_BYTES = 8 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def public_bytes(url):
    """GET a caller-constructed public endpoint without following redirects."""
    request = Request(url, headers={"User-Agent": "SBQ123-structure-research/1"})
    parsed = urlsplit(url)
    catalog = url.startswith(COD + "/") and parsed.path == urlsplit(COD).path + "/result"
    limit = MAX_COD_CATALOG_BYTES if catalog else MAX_PUBLIC_BYTES
    with build_opener(NoRedirect).open(request, timeout=8) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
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


def formula_counts(value, *, reduce=True):
    """Canonical element ratios with exact decimal parsing and cell-multiple support."""
    from ase.data import atomic_numbers
    from ase.formula import Formula

    value = "".join(string(value).strip(" -").split())
    tokens = re.findall(r"([A-Z][a-z]?)([0-9]*(?:\.[0-9]+)?)", value)
    counts = {}
    if tokens and "".join(e + n for e, n in tokens) == value:
        for element, count in tokens:
            amount = Fraction(count or "1")
            if amount <= 0:
                raise ValueError("Expected positive stoichiometric amounts")
            counts[element] = counts.get(element, 0) + amount
    else:
        counts = Formula(value, strict=True).count()
    if not counts or "X" in counts or any(e not in atomic_numbers for e in counts):
        raise ValueError("Expected a chemical formula with real elements")
    denominator = lcm(*(Fraction(v).denominator for v in counts.values()))
    integers = {e: int(v * denominator) for e, v in counts.items()}
    if not reduce:
        return counts
    common = gcd(*integers.values())
    return {element: amount // common for element, amount in integers.items()}


def canonical_formula(value, separator=""):
    values = formula_counts(value)
    order = ([el for el in ("C", "H") if el in values] + sorted(values.keys() - {"C", "H"})
             if "C" in values else sorted(values))
    return separator.join(el + (str(values[el]) if values[el] != 1 else "") for el in order)


def condition_comparison(specimen, temperature, pressure):
    from .contracts import fields
    from .measurement_images import number

    values = {"temperature_K": temperature, "pressure_kPa": pressure}
    specimen = specimen if specimen is not None else {}
    if not isinstance(specimen, dict) or not specimen.keys() <= values.keys():
        raise ValueError("Declare specimen conditions in K and kPa")
    result = {}
    for key, observed in values.items():
        declared = specimen.get(key)
        max_value = 1e9 if key == "pressure_kPa" else 1e5
        available = type(observed) in (int, float) and isfinite(observed) and 0 <= observed <= max_value
        if declared is not None:
            fields(declared, "value", "tolerance", "source")
            target = number(declared["value"], -1e-30, max_value)
            tolerance = number(declared["tolerance"], -1e-30, max_value)
            string(declared["source"])
            status = ("missing_source_condition" if not available else
                      "compatible" if abs(observed - target) <= tolerance else "incompatible")
            if status == "incompatible":
                raise Blocked("COD structure differs from declared specimen " + key)
        else:
            lo, hi = ((270, 330) if key == "temperature_K" else (0, 200))
            if available and not lo <= observed <= hi:
                raise Blocked("Outside the supported near-ambient database-prior scope; declare specimen " + key)
            status = "specimen_condition_unspecified" if available else "both_conditions_missing"
        result[key] = dict(status=status, candidate_value=observed if available else None, specimen=declared)
    return result


def cif_bibliography(block):
    title = block.get("_publ_section_title")
    journal = block.get("_journal_name_full") or block.get("_journal_name_abbrev")
    year = block.get("_journal_year")
    if not title or not journal or type(year) is not int or not 1800 <= year <= 2100:
        raise Blocked("DOI-less CIF lacks a traceable title, journal and year")
    return dict(title=" ".join(string(title).split()), journal=string(journal), year=year)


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



def metadata_url(value):
    """Record an external public HTTPS locator without fetching arbitrary hosts."""
    if not isinstance(value, str):
        return None
    parsed = urlsplit(value)
    return value if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password else None


def datacite_record(publication):
    url = "https://api.datacite.org/dois/" + quote(publication, safe="/")
    raw = public_bytes(url)
    data = decode(raw)["data"]
    attributes = data["attributes"]
    if (data.get("type") != "dois" or bare_doi(data["id"]) != publication
            or bare_doi(attributes["doi"]) != publication):
        raise ValueError("DataCite DOI differs from requested publication")
    landing = metadata_url(attributes.get("url"))
    links = [dict(kind="dataset_landing_page", url=landing)] if landing else []
    for related in (attributes.get("relatedIdentifiers") or [])[:24]:
        kind = string(related["relationType"])
        identity = related["relatedIdentifier"]
        if related["relatedIdentifierType"] == "DOI":
            parsed = urlsplit(identity)
            if parsed.scheme == "https" and parsed.netloc in ("doi.org", "dx.doi.org"):
                identity = unquote(parsed.path.removeprefix("/"))
            try:
                doi = bare_doi(identity)
            except ValueError:
                links.append(dict(kind="unresolved_related_identifier", relation=kind, reason="Invalid related DOI"))
                continue
            links.append(dict(kind="related_identifier", relation=kind, doi=doi,
                              resource_type=related.get("resourceTypeGeneral")))
        elif related["relatedIdentifierType"] == "URL" and (target := metadata_url(identity)):
            path = urlsplit(target).path.lower()
            file_locator = kind in ("HasPart", "IsSupplementedBy") and path.endswith(
                (".zip", ".gz", ".tar", ".csv", ".cif", ".xlsx", ".txt", ".h5", ".pdf", ".xyz"))
            links.append(dict(kind="declared_file_locator" if file_locator else "related_identifier", relation=kind,
                              url=target, resource_type=related.get("resourceTypeGeneral")))
    for item in (attributes.get("contentUrl") or [])[:12]:
        if target := metadata_url(item):
            links.append(dict(kind="declared_content_url", url=target))
    return url, raw, links


def mendeley_files(publication, landing):
    record = re.fullmatch(r"10\.17632/([a-z0-9]{10})\.(\d+)", publication)
    if not record or landing != f"https://data.mendeley.com/datasets/{record[1]}/{record[2]}":
        return None
    url = f"https://data.mendeley.com/public-api/datasets/{record[1]}/files?folder_id=root&version={record[2]}"
    raw = public_bytes(url)
    entries = decode(raw)
    if not isinstance(entries, list):
        raise ValueError("Expected a list of public Mendeley dataset files")
    prefix = f"https://data.mendeley.com/public-files/datasets/{record[1]}/files/"
    links = []
    for item in entries[:24]:
        content = item.get("content_details") or {}
        target = metadata_url(content.get("download_url"))
        if item.get("status") == "COMPLETED" and target and target.startswith(prefix):
            links.append(dict(kind="repository_file", name=item["filename"], url=target,
                              repository_sha256=content.get("sha256_hash"), size_bytes=content.get("size"),
                              source="mendeley"))
    return url, raw, links


def publication_details(folder, result):
    publication = result["publication"]
    provider = "zenodo" if re.fullmatch(r"10\.5281/zenodo\.\d+", publication) else "crossref"
    try:
        url, raw, links = original_record(publication)
    except (HTTPError, URLError, OSError) as exc:
        result["events"].append(dict(stage="original_publication", source=provider, status="unavailable", reason=str(exc)))
        if provider == "crossref" and (not isinstance(exc, HTTPError) or exc.code in (404, 410, 429, 500, 502, 503, 504)):
            provider = "datacite"
            try:
                url, raw, links = datacite_record(publication)
            except (URLError, OSError, ValueError, KeyError, TypeError) as fallback_error:
                result["events"].append(dict(stage="original_publication", source=provider, status="unavailable",
                                             reason=str(fallback_error)))
                return
        else:
            return
    except (ValueError, KeyError, TypeError) as exc:
        result["events"].append(dict(stage="original_publication", source=provider, status="rejected", reason=str(exc)))
        return
    result["original_record"] = dict(store_bytes(folder,"original.json",raw,url), source=provider,
                                     interpretation="registry or repository metadata only")
    result["published_links"] = [dict(link, source=provider) for link in links]
    if provider == "datacite":
        landing = next((link["url"] for link in links if link["kind"]=="dataset_landing_page"),None)
        try:
            listing = mendeley_files(publication,landing)
            if listing:
                link_url, listing_raw, files = listing
                result["file_catalog"] = dict(store_bytes(folder,"mendeley-files.json",listing_raw,link_url),source="mendeley")
                result["published_links"].extend(files)
        except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
            result["events"].append(dict(stage="public_files",source="mendeley",status="unavailable",reason=str(exc)))
        if not any(link["kind"] in ("declared_content_url","declared_file_locator","repository_file")
                   for link in result["published_links"]):
            result["events"].append(dict(stage="public_files",source=provider,status="no_file_links_verified",
                                         reason="Metadata did not provide direct file links or a supported public inventory"))


def cod_catalog(formula):
    """Fetch an element-set catalog and filter formula ratios locally before paging."""
    values = formula_counts(formula)
    if len(values) > 8:
        raise ValueError("COD discovery supports at most eight distinct elements")
    params = dict(format="json", strictmin=len(values), strictmax=len(values))
    params.update({f"el{i}": element for i, element in enumerate(sorted(values), 1)})
    url = COD + "/result?" + urlencode(params)
    raw = public_bytes(url)
    rows = decode(raw)
    if not isinstance(rows,list):
        raise ValueError("Expected COD search records")
    matching={}
    for row in rows:
        try:
            if formula_counts(row["formula"]) != values:
                continue
            # Cell formula, when provided, must agree as a composition ratio.
            cell_formula = row.get("cellformula")
            if cell_formula not in (None,"",".","?") and formula_counts(cell_formula)!=values:
                continue
            matching[accession(str(row["file"]))] = row
        except (KeyError, ValueError, TypeError):
            continue
    return url, raw, matching


def diversified_rows(rows, family):
    groups = {}
    for row in rows:
        groups.setdefault(family(row), []).append(row)
    return [group[i] for i in range(max(map(len, groups.values()), default=0))
            for group in groups.values() if i < len(group)]


def decode_crystal(raw, code, formula, excluded_dois, *, specimen_conditions=None):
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
    doi_text = block.get("_journal_paper_doi")
    doi = bare_doi(doi_text) if doi_text not in (None, "", ".", "?") else None
    bibliography = None if doi else cif_bibliography(block)
    if not doi and excluded_dois:
        raise Blocked("DOI-less CIF cannot be cleared against publication exclusions")
    if doi in excluded_dois:
        raise Blocked("Target or sealed reference publication cannot supply a structural prior")
    counts = formula_counts(formula)
    cif_formula = block["_chemical_formula_sum"]
    if formula_counts(cif_formula) != counts:
        raise Blocked("COD chemical formula differs from the requested material")
    if any(x != 1.0 for x in block.get("_atom_site_occupancy", [])):
        raise Blocked("Partial or mixed occupancy requires an explicit realization")
    pressure = block.get("_diffrn_ambient_pressure")
    temperature = block.get("_diffrn_ambient_temperature", block.get("_cell_measurement_temperature"))
    condition_status = condition_comparison(specimen_conditions, temperature, pressure)
    atoms = read_bulk(raw, "cif")
    cell_counts = formula_counts(atoms.get_chemical_formula(), reduce=False)
    if set(atoms.get_chemical_symbols()) != set(counts) or formula_counts(atoms.get_chemical_formula()) != counts:
        raise Blocked("Expanded COD composition differs from the requested material")
    z = block.get("_cell_formula_units_z")
    if z is not None and z not in ("?", "."):
        declared = formula_counts(cif_formula, reduce=False)
        if type(z) not in (float,int) or not isfinite(z) or z <= 0 or any(cell_counts[e] != n*Fraction(str(z)) for e, n in declared.items()):
            raise Blocked("Declared CIF formula and cell Z disagree with expanded sites")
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
    crystal = dict(formula=canonical_formula(formula), space_group=sg.no, setting=sg.setting, cell_A_deg=cell, sites=sites)
    expanded = expand_ordered_crystal(crystal["formula"], sg.no, sg.setting, cell, sites)
    validate_geometry(expanded)
    # Regenerating the CIF with the standard ASE setting must preserve each site.
    left = sorted(zip(atoms.get_chemical_symbols(), (np.round(atoms.get_scaled_positions(), 6) % 1).tolist()))
    right = sorted(zip(expanded.get_chemical_symbols(), (np.round(expanded.get_scaled_positions(), 6) % 1).tolist()))
    if left != right:
        raise Blocked("CIF uses coordinates or symmetry operations outside the standard construction setting")
    return crystal, dict(doi=doi, bibliography=bibliography, condition_compatibility=condition_status,
                         cell_formula_units_Z=z, temperature_K=temperature, pressure_kPa=pressure,
                         sample_note=block.get("_pd_spec_description") or block.get("_chemical_name_mineral"))


def diffraction_prior(crystal, metadata, code):
    """Convert a reviewed-coordinate candidate to the existing diffraction-prior contract."""
    c = crystal
    group, setting = c["space_group"], c["setting"]
    hexagonal = 143 <= group <= 194
    monoclinic = 3 <= group <= 15
    alpha, beta, gamma = c["cell_A_deg"][3:]
    if monoclinic:
        if setting != 1 or abs(alpha - 90) > .0001 or abs(gamma - 90) > .0001:
            return None
        axes = dict(axis_convention="unique_b_fixed_beta", beta_deg=beta)
    else:
        expected = (90, 90, 120 if hexagonal else 90)
        if group < 16 or any(abs(a-b) > .0001 for a,b in zip((alpha,beta,gamma),expected,strict=True)):
            return None
        if hexagonal and setting != 1:
            return None
        axes = {"axis_convention": "hexagonal"} if hexagonal else {}
    source = dict(doi=metadata["doi"], locator="COD:" + code)
    if not metadata["doi"]:
        source["bibliography"] = metadata["bibliography"]
    return dict(role="sample", source=source, formula=c["formula"], space_group=group, setting=setting,
                cell_A=c["cell_A_deg"][:3], sites=c["sites"], surfaces=[], relative_cell_bound=.015, **axes)


def store_bytes(folder, name, raw, url):
    with (folder / name).open("xb") as f:
        f.write(raw)
    return dict(path=name, sha256=sha256_bytes(raw), origin=url)


def recover(folder, *, formula=None, publication=None, cod=(), exclude_cods=(), exclude_dois=(), specimen_conditions=None, search_crystals=True, cod_offset=0):
    """Store public artifacts and conditional parents; retain errors and unresolved links."""
    if formula is not None:
        formula_counts(formula)
    publication = bare_doi(publication) if publication else None
    excluded = {bare_doi(value) for value in exclude_dois} | ({publication} if publication else set())
    skipped = {accession(value) for value in exclude_cods}
    requested = list(dict.fromkeys(accession(value) for value in cod))
    catalog = {}
    if type(cod_offset) is not int or cod_offset < 0 or requested and cod_offset:
        raise ValueError("Use a nonnegative catalog offset only for discovered COD records")
    if len(requested) > 5:
        raise ValueError("Supply at most five COD accessions per recovery")
    folder.mkdir()
    result = dict(scope="exploratory_public_references", retrieved_utc=datetime.now(timezone.utc).isoformat(),
                  formula=formula, publication=publication, published_links=[], structures={}, events=[],
                  exclusions=dict(cod=sorted(skipped), dois=sorted(excluded)), execution_authorization=[])
    if publication:
        publication_details(folder,result)
    if search_crystals and formula and not requested:
        try:
            url, raw, catalog = cod_catalog(formula)
            requested = sorted(catalog,key=lambda code:(not bool(catalog[code].get("doi")),code))
            result["catalog"] = dict(store_bytes(folder, "cod-search.json", raw, url), source="cod",
                                     upstream_records=len(decode(raw)))
        except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
            result["events"].append(dict(stage="cod_discovery", status="unavailable", reason=str(exc)))
    if search_crystals and not formula:
        result["events"].append(dict(stage="cod_discovery", status="needs_formula", reason="Structural search requires a declared composition"))
    # Filter source exclusions before spending the inspection budget.
    eligible = [code for code in requested if code not in skipped
                and str(catalog.get(code, {}).get("doi", "")).lower() not in excluded]
    eligible = diversified_rows(eligible, lambda code: catalog.get(code,{}).get("sgNumber") or catalog.get(code,{}).get("sg"))
    page = eligible[cod_offset:cod_offset+MAX_COD_INSPECTED] if formula and search_crystals else []
    accepted = []
    for code in page:
        url = f"{COD}/{code}.cif"
        try:
            raw = public_bytes(url)
            ref = dict(store_bytes(folder, code + ".cif", raw, url),source="cod")
            crystal, meta = decode_crystal(raw, code, formula, excluded, specimen_conditions=specimen_conditions)
            prior = diffraction_prior(crystal, meta, code)
            accepted.append((code, dict(source=ref, metadata=meta, crystal=crystal, diffraction_prior=prior,
                scope="different or unverified specimen; ordered-sites prior only")))
        except (URLError, OSError, ValueError, KeyError, TypeError, Blocked) as exc:
            result["events"].append(dict(stage="cod_structure", accession=code, status="excluded", reason=str(exc)))
    diversified = diversified_rows(accepted, lambda row: (row[1]["crystal"]["space_group"],row[1]["crystal"]["setting"]))
    result["structures"] = {"cod_" + code: row for code, row in diversified[:MAX_COD_SELECTED]}
    next_offset = cod_offset + len(page)
    result["selection"] = dict(catalog_eligible=len(eligible), inspected=len(page), offset=cod_offset,
                               next_offset=next_offset if page and next_offset<len(eligible) else None,
                               validated=len(accepted), represented_settings=len({
                                   (record["crystal"]["space_group"],record["crystal"]["setting"]) for _,record in accepted}),
                               candidate_limit=MAX_COD_SELECTED, inspection_limit=MAX_COD_INSPECTED,
                               accepted_accessions=[code for code,_ in diversified],
                               not_selected=[code for code,_ in diversified[MAX_COD_SELECTED:]])
    result["status"] = "references_available" if result["structures"] else "no_eligible_reference"
    write_json_exclusive(folder / "recovery.json", result)
    return result



def supplementary_zip(raw, entry, folder, origin, locator, suffix):
    from zipfile import BadZipFile, ZipFile
    rows, events = [], []
    try:
        with ZipFile(BytesIO(raw)) as z:
            members = entry.get("members")
            if not isinstance(members,list) or not 1 <= len(members) <= 12 or len(set(members)) != len(members):
                raise ValueError("Declare 1–12 distinct archive members for extraction")
            for number, member in enumerate(members):
                name = str(member)
                if name.startswith(("/", "\\")) or ":" in name or ".." in name.replace("\\","/").split("/"):
                    raise ValueError("Supplementary archive path is outside its declared archive")
                matches = [info for info in z.infolist() if info.filename == name]
                member_format = ("vasp" if Path(name).name.lower().startswith(("poscar","contcar"))
                                 else Path(name).suffix.lower().removeprefix("."))
                if (len(matches)!=1 or member_format not in ("cif","vasp","xyz")
                        or matches[0].file_size>1_000_000 or matches[0].flag_bits & 1):
                    events.append(dict(locator=name, status="excluded", reason="Missing, ambiguous, unsupported or oversized member"))
                    continue
                with z.open(matches[0]) as item:
                    chunk = item.read(1_000_001)
                if len(chunk) != matches[0].file_size:
                    raise ValueError("Invalid bounded archive member size")
                receipt = store_bytes(folder,f"coordinate_{number:02}." + member_format,chunk,origin)
                rows.append(dict(kind="reported_coordinate_file", scope="unverified structural reference",
                                 locator=name, format=member_format, artifact=receipt))
    except (BadZipFile, RuntimeError) as exc:
        events.append(dict(status="excluded", reason=str(exc)))
    return rows, events


def supplementary_pdf(raw, entry, folder, origin, locator, suffix):
    rows, events = [], []
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise Blocked("Install the common supplementary extra for PDF text extraction") from exc
    pdf = PdfReader(BytesIO(raw))
    pages = entry.get("pages")
    if (not isinstance(pages,list) or not 1 <= len(pages) <= 8 or len(set(pages)) != len(pages)
            or any(type(k) is not int or not 1 <= k <= len(pdf.pages) for k in pages)):
        raise ValueError("Declare 1–8 distinct valid one-based PDF page numbers")
    for page in pages:
        contents = pdf.pages[page-1].get_contents()
        if contents and len(contents.get_data()) > 3_000_000:
            events.append(dict(page=page, status="excluded", reason="Expanded page stream exceeds bound"))
            continue
        plain = pdf.pages[page-1].extract_text(extraction_mode="layout")
        if len(plain) > 200_000:
            events.append(dict(page=page,status="excluded",reason="Extracted PDF text exceeds bound"))
            continue
        text_bytes = plain.encode("utf8")
        pointer = store_bytes(folder,f"page_{page:04}.txt",text_bytes,origin)
        lines = [dict(line=i, reported_text=line) for i,line in enumerate(plain.splitlines(),1)
                 if re.search(r"\d",line) and len(line.split()) >= 2][:128]
        rows.append(dict(kind="reported_table_text_proposal", page=page, table_locator=locator, artifact=pointer,
                         numeric_lines=lines, status="needs_review" if lines else "no_machine_readable_table",
                         note="Units and uncertainty remain literal text; verify row, column and symbols against the PDF"))
    return rows, events


def supplementary_table(raw, entry, folder, origin, locator, suffix):
    from csv import DictReader
    from io import StringIO
    rows, events = [], []
    table = DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), delimiter="," if suffix==".csv" else "\t")
    if not table.fieldnames or not {"parameter","value","unit","uncertainty"} <= set(table.fieldnames):
        events.append(dict(status="structured_table_unresolved",reason="Column semantics were not declared"))
    else:
        for index, row in enumerate(table,2):
            if index > 129:
                events.append(dict(status="truncated",reason="Tabular row budget reached"))
                break
            rows.append(dict(kind="directly_reported_unverified", table_locator=locator, line=index,
                             **{k:row[k] for k in ("parameter","value","unit","uncertainty")}))
    return rows, events


def supplement_proposals(root, destination, manifest):
    """Preserve exact source bytes and bounded text/coordinate proposals for separate review."""
    from .contracts import fields
    from .experimental_evidence import checked_bytes

    fields(manifest, "sources")
    entries = manifest["sources"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 8:
        raise ValueError("Supply 1–8 cited supplementary sources")
    destination.mkdir()
    receipts = []
    for index, entry in enumerate(entries):
        opt = entry.keys() & {"pages", "members"}
        fields(entry, "file", "sha256", "origin", "doi", "locator", *opt)
        filename = Path(string(entry["file"]))
        path = (root/filename).resolve(strict=True)
        if filename.is_absolute() or not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError("Supplementary files must be contained by the manifest directory")
        locator, origin = [string(entry[k]) for k in ("locator","origin")]
        publication = bare_doi(entry["doi"]) if entry["doi"] else None
        raw = checked_bytes(path, entry["sha256"], 24 * 1024 * 1024)
        suffix = path.suffix.lower()
        folder = destination / f"source_{index:02}"
        folder.mkdir()
        source = store_bytes(folder, "original" + suffix, raw, origin)
        extractor = {".zip": supplementary_zip, ".pdf": supplementary_pdf,
                     ".csv": supplementary_table, ".tsv": supplementary_table}.get(suffix)
        if extractor is None:
            raise ValueError("Supplementary sources support ZIP, PDF, CSV or TSV")
        rows, events = extractor(raw,entry,folder,origin,locator,suffix)
        receipts.append(dict(doi=publication, locator=locator, source=source, directory=folder.name, proposals=rows,
                             events=events, review_status="unreviewed", admitted_parameters=[]))
    result = dict(sources=receipts, status="review_required", execution_authorization=[])
    write_json_exclusive(destination/"proposals.json",result)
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

    if "sites" in declared and not {"space_group", "setting", "cell_A_deg"} <= declared.keys():
        raise Blocked("User sites require an explicit space group, setting and cell; no database basis is substituted")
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
    records = {"declared_crystal": dict(crystal=declared, source=source)} if declared.keys() == CRYSTAL_FIELDS else structures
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



def construct_defects(out, spec, parents):
    from .atomistic_contract import source_bytes
    from .configuration_geometry import structure
    from .experimental_models import export, oxide_defect_candidates
    from .contracts import fields

    fields(spec, "parent_candidate", "plan")
    key = string(spec["parent_candidate"])
    if key not in parents:
        raise Blocked("Explicit defect plan does not identify a constructed ordered host")
    parent = parents[key]
    raw = source_bytes(out, parent)
    atoms = structure(raw, "vasp", [True,True,True])
    candidates, summary = oxide_defect_candidates(atoms,spec["plan"])
    folder = out/"defect-candidates"
    folder.mkdir()
    result = {}
    for i,(candidate,mapped) in enumerate(candidates):
        name = f"defect_{i:02}"
        receipt = export(folder,name,candidate,raw,[],dict(kind="reference"))
        receipt["formats"] = portable_bulk_formats(folder/receipt["path"],out)
        receipt["path"] = "defect-candidates/" + receipt["path"]
        kept = mapped.pop("generated_to_supercell_0based")
        receipt.update(mapped, output_to_supercell_index_0based=[kept[k] for k in receipt["output_to_generated_index_0based"]],
                       parent_candidate=key, parent_sha256=parent["sha256"], qualification="exploratory_geometry_only",
                       scientifically_qualified_for_dft=False, execution_authorization=[])
        result[name] = receipt
    return dict(parent=key, parent_sha256=parent["sha256"], candidates=result, enumeration=summary)

def arguments(commands):
    action = commands.add_parser("recover-structure", help="Complete a crystal description using public crystal records")
    action.add_argument("--formula")
    action.add_argument("--description", type=Path)
    action.add_argument("--publication-doi")
    action.add_argument("--cod", action="append", default=[])
    action.add_argument("--exclude-cod", action="append", default=[])
    action.add_argument("--cod-offset", type=int, default=0)
    action.add_argument("--exclude-doi", action="append", default=[])
    action.add_argument("--defect-plan", type=Path)
    action.add_argument("--supplement-manifest", type=Path)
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
    complete = declared.keys() == CRYSTAL_FIELDS
    blocked_basis = "sites" in declared and not {"space_group", "setting", "cell_A_deg"} <= declared.keys()
    recovered = {} if complete or blocked_basis else recover(
        out / "recovery", formula=declared.get("formula"), publication=args.publication_doi,
        cod=args.cod, exclude_cods=args.exclude_cod, exclude_dois=args.exclude_doi, cod_offset=getattr(args,"cod_offset",0))
    candidates, failures = literature_candidates(out, declared, recovered.get("structures", {}), source)
    needed = (sorted({"space_group", "setting", "cell_A_deg"} - declared.keys()) if blocked_basis else
              ["formula"] if not declared.get("formula") else ["source_bound_ordered_sites"] if not candidates else [])
    result = dict(status="exploratory_candidates" if candidates else "needs_evidence", candidate_count=len(candidates),
                  candidates=candidates, excluded=failures, missing=needed, recovery="recovery/recovery.json" if recovered else None,
                  scientifically_qualified_for_dft=False, execution_authorization=[], production_status="AWAITING_APPROVAL")
    if getattr(args, "supplement_manifest", None):
        manifest_path = args.supplement_manifest.resolve(strict=True)
        manifest_bytes = bounded_bytes(manifest_path)
        supplement_proposals(manifest_path.parent,out/"supplementary",decode(manifest_bytes))
        result["supplementary"] = dict(input=store_bytes(out,"supplement-manifest.json",manifest_bytes,"source manifest"),
                                       report="supplementary/proposals.json", review_status="unreviewed")
    if getattr(args, "defect_plan", None):
        plan_bytes = bounded_bytes(args.defect_plan)
        result["defect_input"] = store_bytes(out, "defect-plan.json", plan_bytes, "user supplied defect assumptions")
        try:
            result["defects"] = construct_defects(out, decode(plan_bytes), candidates)
        except Blocked as exc:
            result["defects"] = dict(outcome="abstained", reason=str(exc), candidates={})
        if not result["defects"]["candidates"]:
            result["status"] = "needs_evidence"
    write_json_exclusive(out / "result.json", result)
    print(json.dumps({k:result[k] for k in ("status", "candidate_count", "missing", "production_status")}))
    return 0 if result["status"] == "exploratory_candidates" else 2
