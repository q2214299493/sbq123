"""Bounded construction from an assigned bulk cell using ASE and the AdsMind owner."""
from io import BytesIO, StringIO
from shutil import rmtree

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json
from .contracts import Blocked, MAX_STRUCTURE_ATOMS, decode, fields, identifier, string


def expand_ordered_crystal(formula, group, setting, cellpar, sites):
    """Expand declared ordered sites in the specified crystallographic setting."""
    import numpy as np
    from ase.cell import Cell
    from ase.data import atomic_numbers
    from ase.formula import Formula
    from ase.spacegroup import Spacegroup, crystal
    from ase.spacegroup.spacegroup import SpacegroupNotFoundError, SpacegroupValueError
    from .measurement_images import number

    if type(group) is not int or not 1 <= group <= 230 or type(setting) is not int or setting not in (1, 2):
        raise ValueError("Explicit space-group number and setting required")
    if not isinstance(cellpar, list) or len(cellpar) != 6:
        raise ValueError("Declare a, b, c, alpha, beta and gamma in angstroms and degrees")
    cellpar = ([number(x, .99, 35) for x in cellpar[:3]] +
               [number(x, 0, 179.999) for x in cellpar[3:]])
    try:
        space_group = Spacegroup(group, setting)
        cell = Cell.fromcellpar(cellpar)
    except (AssertionError, SpacegroupNotFoundError) as exc:
        raise Blocked("Unsupported space-group setting or cell metric") from exc
    if not np.isfinite(cell.array).all() or cell.volume < 1e-8:
        raise Blocked("Invalid cell metric")
    metric = cell.array @ cell.array.T
    for rotation in space_group.get_rotations():
        if not np.allclose(rotation.T @ metric @ rotation, metric, atol=1e-6, rtol=1e-8):
            raise Blocked("Cell metric disagrees with the declared space-group setting")
    if not isinstance(sites, list) or not 1 <= len(sites) <= 8:
        raise ValueError("Supply 1–8 ordered asymmetric-unit sites")
    symbols, positions = [], []
    for site in sites:
        fields(site, "element", "fractional")
        symbol, xyz = site["element"], site["fractional"]
        if not isinstance(symbol, str) or symbol not in atomic_numbers or symbol == "X":
            raise ValueError("Crystal site requires a real element")
        if not isinstance(xyz, list) or len(xyz) != 3:
            raise ValueError("Expected a fractional site triple")
        symbols.append(symbol)
        if any(type(x) not in (int, float) or not -np.inf < x < np.inf for x in xyz):
            raise ValueError("Expected finite fractional crystal coordinates")
        # This routine expands a fully periodic bulk. Surface vacuum and
        # non-periodic coordinates from other construction routes are untouched.
        positions.append([x % 1 % 1 for x in xyz])
    try:
        atoms = crystal(symbols, positions, spacegroup=space_group, cell=cell, onduplicates="error")
    except SpacegroupValueError as exc:
        raise Blocked("Ordered basis declares symmetry-equivalent sites: " + str(exc)) from exc
    if Formula(atoms.get_chemical_formula()).reduce()[0].count() != Formula(string(formula)).reduce()[0].count():
        raise Blocked("Expanded crystal disagrees with the declared composition")
    if not 2 <= len(atoms) <= MAX_STRUCTURE_ATOMS:
        raise Blocked("Expanded crystal outside the supported atom-count range")
    return atoms


def crystal_description(raw, *, partial=False):
    """Read explicit, unit-labelled ordered sites from JSON or a short text excerpt."""
    required = ("formula", "space_group", "setting", "cell_A_deg", "sites")
    if raw.lstrip().startswith(b"{"):
        document = decode(raw)
        if partial and isinstance(document, dict):
            return fields(document, *(set(required) & document.keys()))
        return fields(document, *required)

    from fractions import Fraction

    def coordinates(text):
        try:
            return [float(Fraction(item)) for item in text.split()]
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError("Invalid explicit crystal coordinate or cell value") from exc

    description = {}
    for line in raw.decode("utf-8-sig").splitlines():
        label, _, value = line.partition(":")
        label, value = label.strip(), value.strip()
        if label == "site":
            element, xyz = value.split(maxsplit=1)
            description.setdefault("sites", []).append(dict(element=element, fractional=coordinates(xyz)))
        elif label in required[:-1]:
            if label in description:
                raise ValueError("Duplicate crystal description field: " + label)
            description[label] = (coordinates(value) if label == "cell_A_deg"
                                  else int(value) if label in ("space_group", "setting") else string(value))
    missing = set(required) - description.keys()
    if missing and not partial:
        raise Blocked("Explicit crystal description is missing: " + ", ".join(sorted(missing)))
    return description


def cif_blocks(data):
    """Preserve the explicit element type in CIFs using uppercase atomic symbols."""
    from ase.data import atomic_numbers
    from ase.io.cif import CIFBlock, parse_cif

    for block in parse_cif(BytesIO(data)):
        symbols = block.get("_atom_site_type_symbol")
        if not isinstance(symbols, list):
            yield block
            continue
        # Some diffraction deposits spell Ca as CA. ASE otherwise reads only C.
        # Atom labels can use arbitrary names and must not be normalized here.
        normalized = [symbol.capitalize() if isinstance(symbol, str) and len(symbol) == 2
                      and symbol.isupper() and symbol.capitalize() in atomic_numbers else symbol
                      for symbol in symbols]
        yield CIFBlock(block.name, dict(block) | {"_atom_site_type_symbol": normalized})


def read_bulk(data, fmt):
    import numpy as np
    from ase import Atoms
    from ase.io import read

    if fmt == "optimade":
        entry = decode(data)["data"]
        a = entry["attributes"]
        if a["dimension_types"] != [1, 1, 1] or a["structure_features"] or not 1 <= a["nsites"] <= MAX_STRUCTURE_ATOMS:
            raise Blocked("Only ordered three-dimensional bulk records are supported")
        species = {}
        for row in a["species"]:
            if row["concentration"] != [1.0] or len(row["chemical_symbols"]) != 1:
                raise Blocked("Disordered site requires a reviewed realization")
            species[row["name"]] = row["chemical_symbols"][0]
        atoms = Atoms([species[k] for k in a["species_at_sites"]], positions=a["cartesian_site_positions"],
                      cell=a["lattice_vectors"], pbc=True)
        if len(atoms) != a["nsites"]:
            raise ValueError("Bulk atom count differs from source")
    elif fmt == "crystal_description":
        from .experimental_models import validate_geometry
        description = crystal_description(data)
        atoms = expand_ordered_crystal(description["formula"], description["space_group"],
                                       description["setting"], description["cell_A_deg"], description["sites"])
        validate_geometry(atoms)
    elif fmt == "cif":
        block = next((block for block in cif_blocks(data) if block.has_structure()), None)
        if block is None:
            raise ValueError("CIF contains no crystal structure")
        atoms = block.get_atoms()
        if any(len(v) != 1 or list(v.values()) != [1.] for v in atoms.info.get("occupancy", {}).values()):
            raise Blocked("Partial CIF occupancy requires review")
    elif fmt == "vasp":
        atoms = read(StringIO(data.decode("utf-8")), format="vasp", index=0)
    else:
        raise ValueError("Unknown bulk format")
    if (not 1 <= len(atoms) <= MAX_STRUCTURE_ATOMS or not np.all(atoms.pbc) or atoms.cell.rank != 3 or atoms.constraints
            or not np.isfinite(atoms.positions).all() or not np.isfinite(atoms.cell).all()
            or np.linalg.det(atoms.cell) <= 0 or np.any(atoms.numbers == 0)):
        raise ValueError("Invalid bulk cell, atoms, coordinates or constraints")
    if min(atoms.cell.cellpar()[:3]) < 1 or np.linalg.svd(atoms.cell, compute_uv=False)[-1] < .75:
        raise Blocked("Bulk basis is outside the bounded slab construction domain")
    return atoms


def parameters(miller, cut, *, layers=None):
    from math import gcd

    limit = 1 if layers is None else 5
    if (not isinstance(miller, list) or len(miller) != 3
            or any(type(i) is not int or abs(i) > limit for i in miller) or gcd(*miller) != 1):
        raise ValueError("Expected a primitive signed Miller triple within the declared construction domain")
    if layers is not None and (type(layers) is not int or not 2 <= layers <= 12):
        raise ValueError("Declare 2–12 bulk repeats normal to the cut")
    if type(cut) is not int or not 0 <= cut < (2 if layers is None else 8):
        raise ValueError("Cut index outside the declared interlayer gap domain")


def slab_from_bulk(bulk, miller, cut, *, layers=None):
    import numpy as np
    from ase.build import surface
    parameters(miller, cut, layers=layers)
    repeats = 3 if layers is None else layers
    if len(bulk) * repeats > MAX_STRUCTURE_ATOMS:
        raise Blocked(f"Slab exceeds the bounded {MAX_STRUCTURE_ATOMS} atom construction budget")
    normal = np.array(miller) @ bulk.cell.reciprocal()
    d = 1 / np.linalg.norm(normal)
    normal = normal * d
    levels = np.unique(np.round((bulk.get_scaled_positions() @ miller) % 1, 6) % 1)
    if cut >= len(levels):
        raise ValueError("No second or requested distinct interlayer gap")
    before = levels[cut-1] - (1 if cut == 0 else 0)
    offset = float((levels[cut] + before)/2)
    shifted = bulk.copy()
    shifted.set_array("parent_index", np.arange(len(bulk)))
    shifted.translate(-offset * d * normal)
    shifted.wrap()
    slab = surface(shifted, tuple(miller), layers=repeats, vacuum=8.0, periodic=False)
    area = np.linalg.norm(np.cross(*slab.cell[:2]))
    if (not np.isclose(area, bulk.get_volume()/d) or list(slab.pbc) != [True, True, False]
            or not np.allclose(slab.cell[:2, 2], 0) or slab.get_chemical_symbols() != bulk.get_chemical_symbols()*repeats
            or not np.array_equal(slab.arrays["parent_index"], np.tile(np.arange(len(bulk)), repeats))):
        raise Blocked("Slab plane, boundary conditions or ordered composition failed readback")
    return slab, dict(miller=miller, cut=cut, fractional_cut=offset, layers=repeats, vacuum_each_side_A=8.,
                      input_normal=normal.tolist(), plane_spacing_A=float(d), in_plane_area_A2=float(area))


def inspect_geometry(atoms, pair):
    import numpy as np
    from ase.neighborlist import natural_cutoffs, neighbor_list
    if not 2 <= len(atoms) <= MAX_STRUCTURE_ATOMS:
        raise Blocked("Slab outside the bounded geometry atom budget")
    if not np.isfinite(atoms.positions).all() or not np.isclose(
            atoms.cell[2, 2] - np.ptp(atoms.positions[:, 2]), 16.):
        raise Blocked("Nonfinite coordinates or incorrect vacuum")
    i, j, distances, shifts = neighbor_list("ijdS", atoms, natural_cutoffs(atoms, mult=1.2))
    radii = np.array(natural_cutoffs(atoms))
    if np.any(distances < .55*(radii[i]+radii[j])):
        raise Blocked("Severe covalent-radius overlap; inspect input structure")
    top = atoms.positions[:, 2].max() - 2.5
    pairs = [dict(indices=[int(a), int(b)], image_shift=shift.tolist(), distance_A=float(d))
             for a,b,d,shift in zip(i,j,distances,shifts,strict=True)
             if atoms[a].symbol == pair[0] and atoms[b].symbol == pair[1] and
             min(atoms.positions[a, 2], atoms.positions[b, 2]) >= top]
    return dict(composition=atoms.get_chemical_formula(), atom_count=len(atoms), cell_A=atoms.cell.tolist(),
                pbc=atoms.pbc.tolist(), exposed_pair=pair, contact_count=len(pairs), contacts=pairs[:16],
                contact_definition="1.2 times summed ASE covalent radii, both atoms within outermost 2.5 angstrom",
                surface_faces=surface_faces(atoms), overlap_check="pass", geometry="unrelaxed",
                scientific_qualification="unresolved")


def surface_faces(atoms):
    """Measure plane composition and test two global operations exchanging the faces."""
    import numpy as np
    from collections import Counter
    from scipy.spatial import cKDTree

    tolerance = 1e-5
    z = atoms.positions[:, 2]
    bottom = np.flatnonzero(z - z.min() <= tolerance)
    top = np.flatnonzero(z.max() - z <= tolerance)
    symbols = np.asarray(atoms.get_chemical_symbols())
    compositions = [dict(Counter(symbols[indices].tolist())) for indices in (bottom, top)]
    aligned = np.column_stack((atoms.get_scaled_positions(wrap=False)[:, :2] % 1, z-z.min()))
    depth_difference = {s: float(np.max(np.abs(np.sort(z[symbols == s]-z.min())-
                                              np.sort(z.max()-z[symbols == s])))) for s in sorted(set(symbols))}
    unequal_depths = max(depth_difference.values()) > tolerance
    trees = {s: cKDTree(aligned[symbols == s], boxsize=[1., 1., 0.]) for s in set(symbols)}
    scale = max(np.linalg.norm(v) for v in atoms.cell[:2])
    exchange = []
    anchor = bottom[0]
    for operation, sign in (("inversion", -1), ("horizontal_reflection", 1)):
        if unequal_depths or compositions[0] != compositions[1]:
            break
        reversed_z = aligned.copy()
        reversed_z[:, :2] *= sign
        reversed_z[:, 2] = np.ptp(z)-aligned[:, 2]
        for target in top[symbols[top] == symbols[anchor]]:
            points = reversed_z.copy()
            points[:, :2] = (points[:, :2] + aligned[target, :2] - points[anchor, :2]) % 1
            matches = []
            for elem, tree in trees.items():
                distance, indices = tree.query(points[symbols == elem])
                matches.append(distance.max() <= tolerance/max(1, scale) and len(set(indices)) == len(indices))
            if all(matches):
                exchange.append(operation)
                break
    equivalent = bool(exchange)
    status = ("equivalent_by_tested_operation" if equivalent else
              "distinct_outer_plane_composition" if compositions[0] != compositions[1] else
              "distinct_element_depth_profiles" if unequal_depths else
              "equivalence_not_established")
    return dict(bottom_outer_plane=compositions[0], top_outer_plane=compositions[1], plane_tolerance_A=tolerance,
                exchange_operations=exchange, face_equivalence=status, body_thickness_A=float(np.ptp(z)),
                max_element_depth_difference_A=depth_difference,
                electrostatic_polarity="unresolved_without_charge_or_dipole_evidence")


def verify_surface_faces(atoms, reported):
    actual = surface_faces(atoms)
    for field in ("top_outer_plane", "bottom_outer_plane", "face_equivalence", "exchange_operations", "electrostatic_polarity"):
        if actual[field] != reported.get(field):
            raise Blocked("Serialized slab differs from the recorded surface descriptor: " + field)


def activate_construction_runtime():
    from sbq123.common.compat import activate
    try:
        activate("mkm")
    except ModuleNotFoundError as exc:
        if exc.name != "sbq123.mkm":
            raise
        raise Blocked("construct-atomistic requires installed sbq123-common and sbq123-mkm wheels") from exc


def group_species(slab):
    """Map POSCAR indices back to ASE slab indices; slicing remaps atom arrays and constraints."""
    groups = {}
    for index, symbol in enumerate(slab.get_chemical_symbols()):
        groups.setdefault(symbol, []).append(index)
    order = [index for indices in groups.values() for index in indices]
    return slab[order], order


def construct(data, fmt, family, pair, miller, cut, root, *, layers=None):
    import numpy as np
    from ase.io import read, write

    if family is not None:
        activate_construction_runtime()
    bulk = read_bulk(data, fmt)
    if not set(pair) <= set(bulk.get_chemical_symbols()):
        raise Blocked("Assigned elements absent from bulk source")
    slab, params = slab_from_bulk(bulk, miller, cut, layers=layers)
    if layers is not None:
        params["repeat_scope"] = "explicit assignment"
    slab, poscar_to_slab = group_species(slab)
    validation = inspect_geometry(slab, pair)
    validation["poscar_to_slab_index_0based"] = poscar_to_slab
    validation["poscar_to_bulk_index_0based"] = slab.arrays["parent_index"].tolist()
    identity = sha256_json(dict(source=sha256_bytes(data), format=fmt, parameters=params))
    key = "slab_" + identity[:20]
    path = root / (key + ".vasp")
    stream = StringIO()
    write(stream, slab, format="vasp", direct=True)
    raw = stream.getvalue().encode()
    check = read(StringIO(raw.decode()), format="vasp")
    if (check.get_chemical_symbols() != slab.get_chemical_symbols() or not np.allclose(check.cell, slab.cell)
            or not np.allclose(check.positions, slab.positions)):
        raise Blocked("Serialized slab differs from validated coordinates")
    verify_surface_faces(check, validation["surface_faces"])
    with path.open("xb") as f:
        f.write(raw)
    sites = (dict(status="NEEDS_REVIEW", sites=[], reason_code="NO_ASSIGNED_SURFACE_FAMILY")
             if family is None else assigned_sites(path, key, family))
    return dict(id=key, path=path.name, sha256=sha256_bytes(raw), bulk_sha256=sha256_bytes(data),
                termination="unrelaxed bulk truncation", parameters=params, structural_validation=validation,
                adsorption=dict(status=sites["status"], site_count=len(sites["sites"]), reason=sites.get("reason_code"),
                                geometry="unavailable until exact slab-bound site and motif review"))


def assigned_sites(path, key, family):
    from scripts.adsmind_lite.core import detect_surface_sites
    from scripts.runtime_resources import resource_path

    return detect_surface_sites(path, key, family, resource_path("configs/adsmind_lite/surfaces.yaml"),
                                resource_path("configs/adsmind_lite/site_rules.yaml"))


def placement_rows(root, result_path):
    from .atomistic_contract import source_bytes
    rows = decode(result_path.read_bytes())
    if not isinstance(rows, dict) or not rows:
        raise Blocked("Incomplete AdsMind placement result")
    for row in rows.values():
        source_bytes(root, row)
        for artifact in row.get("formats", {}).values():
            source_bytes(root, artifact)
    return rows


def reviewed_adsorption(assignment, snapshot, out, candidate):
    """Publish one verified placement for this candidate and exact input binding."""
    from sbq123.common.artifacts.artifact_io import sha256_file, write_json_atomic
    from .atomistic_contract import source_bytes
    from .atomistic_geometry import generate_from_sources
    # The original direct helper accepted a decoded default-layout snapshot.
    if isinstance(snapshot, dict):
        root, sources = out / "inputs", snapshot["sources"]
    else:
        root, sources = snapshot.parent, decode(snapshot.read_bytes())["sources"]
    if sources[assignment["slab"]]["sha256"] != candidate["sha256"]:
        raise Blocked("Adsorption assignment belongs to another slab")
    key = identifier(candidate["id"])
    subject = dict(recipe=assignment, sources=sources)
    for ref in sources.values():
        source_bytes(root, ref)
    if reported := candidate.get("structural_validation", {}).get("surface_faces"):
        from .configuration_geometry import structure
        verify_surface_faces(structure(source_bytes(root, sources[assignment["slab"]]), "vasp", [True,True,False]), reported)

    legacy = root / (key + "-placement.json")
    old_result = out / (key + "-adsorption") / "result.json"
    if old_result.is_file() and legacy.is_file() and decode(legacy.read_bytes()) == subject:
        return placement_rows(out, old_result)

    folder = out / (key + "-" + sha256_json(subject))
    result = folder / "adsorption" / "result.json"
    receipt = folder / "placement.json"
    try:
        folder.mkdir()
    except FileExistsError:
        if not receipt.is_file() or decode(receipt.read_bytes()) != sha256_file(result):
            raise Blocked("Existing placement is incomplete or changed; reconcile its records") from None
        rows = placement_rows(folder, result)
    else:
        published = False
        try:
            generate_from_sources(root, sources, assignment, result.parent)
            rows = placement_rows(folder, result)
            write_json_atomic(receipt, sha256_file(result))
            published = True
        finally:
            # Only this invocation can own the directory it created exclusively.
            if not published:
                rmtree(folder)
    for row in rows.values():
        row["path"] = folder.name + "/" + row["path"]
        if "formats" in row:
            row["formats"] = {kind: dict(ref, path=folder.name+"/"+ref["path"])
                              for kind,ref in row["formats"].items()}
    return rows
