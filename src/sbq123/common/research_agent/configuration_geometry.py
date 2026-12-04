"""Read bounded coordinate files and measure Director-declared motifs with ASE."""

from io import StringIO
from itertools import combinations

import numpy as np
from ase.data import covalent_radii
from ase.geometry import find_mic
from ase.io import read
from ase.neighborlist import neighbor_list

from .construction_geometry import cif_blocks
from .contracts import Blocked, MAX_STRUCTURE_ATOMS


def indices(values, count):
    if not isinstance(values, list) or any(type(i) is not int or not 1 <= i <= count for i in values):
        raise ValueError("Expected one-based atom indices in the assigned structure")
    if len(set(values)) != len(values):
        raise ValueError("Duplicate atom index")
    return [i - 1 for i in values]


def structure(raw, fmt, pbc):
    if fmt not in ("vasp", "xyz", "cif"):
        raise ValueError("Supported coordinate formats: vasp, xyz, cif")
    if not isinstance(pbc, list) or len(pbc) != 3 or any(type(x) is not bool for x in pbc):
        raise ValueError("Declare three periodic boundary flags")
    if fmt == "cif":
        frames = [block.get_atoms() for block in cif_blocks(raw) if block.has_structure()]
    else:
        frames = read(StringIO(raw.decode("utf8")), format=fmt, index=":")
    if len(frames) != 1 or not 1 <= len(frames[0]) <= MAX_STRUCTURE_ATOMS:
        raise ValueError(f"Supply one frame of 1–{MAX_STRUCTURE_ATOMS} atoms per coordinate source")
    atoms = frames[0]
    if not np.isfinite(atoms.positions).all() or not np.isfinite(atoms.cell).all() or 0 in atoms.numbers:
        raise ValueError("Expected finite coordinates and identified elements")
    if fmt == "cif" and "occupancy" in atoms.info:
        if any(len(x) != 1 or next(iter(x.values())) != 1 for x in atoms.info["occupancy"].values()):
            raise Blocked("Mixed or partial CIF occupancy requires an explicit ordered model")
    atoms.pbc = pbc
    if any(pbc):
        if atoms.cell.rank != 3 or abs(atoms.cell.volume) < 1e-8:
            raise ValueError("Periodic input needs a nonsingular cell")
        if max(np.linalg.norm(atoms.cell.reciprocal()[pbc], axis=1)) > 2:
            raise ValueError("Periodic cell spacing below supported 0.5 Å")
    return atoms


def centered(atoms, point):
    return find_mic(atoms.positions - point, atoms.cell, atoms.pbc)[0]


def axes(atoms):
    a, b = atoms.cell[:2]
    if np.linalg.norm(np.cross(a, b)) < 1e-8:
        return np.eye(3)
    x = a / np.linalg.norm(a)
    z = np.cross(a, b)
    z /= np.linalg.norm(z)
    return np.array([x, np.cross(z, x), z])


def positive(value, maximum):
    if type(value) not in (float, int) or not 0 < value <= maximum:
        raise ValueError("Invalid positive geometry parameter")
    return value


def neighbors(atoms, overlap):
    # ASE neighbor offsets distinguish same-cell pairs from periodic images, including self-images.
    radii = covalent_radii[atoms.numbers]
    cuts = np.maximum(radii * 1.15, overlap / 2 + 1e-8)
    i, j, shift, dist = neighbor_list("ijSd", atoms, cuts)
    edges, clashes = [], []
    for a, b, offset, d in zip(i, j, shift, dist, strict=True):
        if a > b or (a == b and tuple(offset) <= (0, 0, 0)):
            continue
        pair = dict(atoms=[int(a) + 1, int(b) + 1], image=offset.tolist(), distance_A=float(d))
        if d < overlap:
            clashes.append(pair)
        if d < 1.15 * (radii[a] + radii[b]):
            edges.append(pair)
    for pairs in (edges, clashes):
        pairs.sort(key=lambda pair: (pair["atoms"], pair["image"]))
    return edges, clashes


def reference_mapping(atoms, row, lattice, reference):
    mapping = None
    if reference is not None:
        ids = indices(row["reference_map"], len(atoms))
        if sorted(ids) != lattice or len(ids) != len(reference):
            raise ValueError("Reference map must cover every substrate atom exactly once")
        if atoms[ids].get_chemical_symbols() != reference.get_chemical_symbols():
            raise ValueError("Reference atom species mismatch")
        same_cell = bool(np.allclose(reference.cell, atoms.cell, rtol=0, atol=1e-7))
        delta = find_mic(atoms.positions[ids] - reference.positions, atoms.cell, atoms.pbc)[1] if same_cell else None
        mapping = dict(
            reference_to_structure=row["reference_map"], same_cell=same_cell, max_displacement_A=float(max(delta)) if same_cell else None
        )
    return mapping


def measure(atoms, row, reference=None):
    from scripts.adsmind_lite.relaxed_analysis import minimum_cross_distance

    count = len(atoms)
    support = indices(row["support"], count)
    ads = indices(row["adsorbate"], count)
    if set(support) & set(ads) or (row["representation"] == "schematic" and ads):
        raise ValueError("Support and adsorbate roles conflict with coordinate representation")
    lattice = [i for i in range(count) if i not in ads]
    origin = atoms.positions.mean(axis=0)
    if support:
        start = atoms.positions[support[0]]
        origin = start + centered(atoms, start)[support].mean(axis=0)
    if "fractional_xy" in row:
        xy = np.asarray(row["fractional_xy"], dtype=float)
        if xy.shape != (2,) or not np.isfinite(xy).all() or atoms.cell.rank != 3:
            raise ValueError("Invalid fractional site coordinates or cell")
        frac = atoms.cell.scaled_positions([origin])[0]
        origin = np.array([*xy, frac[2]]) @ atoms.cell
    local = centered(atoms, origin)
    normal = axes(atoms)[2]
    side = row.get("face")
    if side not in (None, "positive", "negative"):
        raise ValueError("Invalid exposed face")
    if side == "negative":
        normal = -normal
    overlap = positive(row["minimum_separation_A"], 3)
    edges, clashes = neighbors(atoms, overlap)
    spans = [dict(atoms=[a + 1, b + 1], distance_A=float(atoms.get_distance(a, b, mic=True))) for a, b in combinations(support, 2)]
    angles = []
    for group in row.get("angles", []):
        ids = indices(group, count)
        if len(ids) != 3:
            raise ValueError("An angle needs three distinct atom IDs")
        vec = atoms.get_distances(ids[1], [ids[0], ids[2]], mic=True, vector=True)
        denom = np.linalg.norm(vec[0]) * np.linalg.norm(vec[1])
        angles.append(dict(atoms=group, degrees=float(np.degrees(np.arccos(np.clip(vec[0] @ vec[1] / denom, -1, 1)))) if denom else None))
    approach = None
    if support and side:
        radius = positive(row["approach_radius_A"], 10)
        z = local @ normal
        lateral = np.linalg.norm(local - np.outer(z, normal), axis=1)
        top = max(z[support])
        obstacles = [i + 1 for i in lattice if i not in support and z[i] > top + 1e-6 and lateral[i] < radius]
        approach = dict(
            radius_A=radius, above_support_atoms=obstacles, support_relief_A=float(np.ptp(z[support])), direction=normal.tolist()
        )
    orientation = None
    if "axis" in row:
        ids = indices(row["axis"], count)
        if len(ids) != 2 or not set(ids) <= set(ads) or not side:
            raise ValueError("Orientation requires two ordered adsorbate atoms and a declared face")
        vec = atoms.get_distance(*ids, mic=True, vector=True)
        if np.linalg.norm(vec):
            orientation = float(np.degrees(np.arccos(np.clip(vec @ normal / np.linalg.norm(vec), -1, 1))))
    mapping = reference_mapping(atoms, row, lattice, reference)
    return dict(
        support=row["support"],
        adsorbate=row["adsorbate"],
        center_A=origin.tolist(),
        coordination=edges,
        minimum_separation_A=overlap,
        overlaps=clashes,
        support_distances=spans,
        angles=angles,
        axial_clearance=approach,
        orientation_from_face_deg=orientation,
        reference_mapping=mapping,
        minimum_adsorbate_lattice_A=minimum_cross_distance(atoms, lattice, ads) if ads and lattice else None,
    )
