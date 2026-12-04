"""Bind measured constraints to bounded Atomistic Strategy construction requests."""
from io import StringIO
from itertools import combinations, product

import numpy as np

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json
from .atomistic_contract import source_bytes
from .construction_geometry import construct, group_species, read_bulk, reviewed_adsorption, slab_from_bulk
from .contracts import Blocked, MAX_STRUCTURE_ATOMS, fields, identifier, string
from .measurement_images import number
from .qualification import experimental_decision


DIFFRACTION_INDEX_LIMIT = 16


def integer_plane(value, *, limit=12):
    if (not isinstance(value, list) or len(value) != 3 or any(type(x) is not int or abs(x) > limit for x in value)
            or not any(value)):
        raise ValueError("Expected an indexed nonzero three-vector")
    return np.asarray(value)


def angle(a, b):
    cos = abs(float(a @ b)) / (np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.rad2deg(np.arccos(np.clip(cos, 0, 1))))


def compare_numeric(measured, model, sigma, model_sigma):
    tolerance = 2 * np.hypot(sigma, model_sigma)
    return dict(measured=measured, model=float(model), residual=float(model - measured), tolerance_2sigma=float(tolerance),
                status="consistent" if abs(model - measured) <= tolerance else "inconsistent")


def reflection_allowed(bulk, planes):
    """Use an ordered-basis cancellation screen, without modeling intensities."""
    amplitude = np.exp(2j * np.pi * (np.asarray(planes) @ bulk.get_scaled_positions().T)) @ bulk.numbers
    return np.abs(amplitude) >= 1e-7 * bulk.numbers.sum()


def check_spacing(constraint, bulk, check):
    is_diffraction = constraint["kind"] == "diffraction_spacing"
    hkl = integer_plane(check["hkl"], limit=DIFFRACTION_INDEX_LIMIT if is_diffraction else 12)
    plane = hkl @ bulk.cell.reciprocal()
    if is_diffraction:
        # Screen near-systematic absences of the ordered basis. Atomic numbers are weights, not a diffraction refinement.
        if not reflection_allowed(bulk, hkl):
            return dict(status="inconsistent", reason="indexed reflection cancels for the ordered reference basis")
    return compare_numeric(constraint["value"], 1 / np.linalg.norm(plane), constraint["uncertainty"],
                           number(check["model_sigma"], -1e-30, 50))


def projected_orientation(pair, bulk, checks, constraints, assessed):
    from math import gcd

    by_key = {row["constraint"]: row for row in checks}
    if (not isinstance(pair, list) or len(pair) != 2 or any(string(k) not in by_key for k in pair)
            or pair[0] == pair[1]):
        raise ValueError("Orientation requires two named fringe checks in this model")
    rows = [constraints[key] for key in pair]
    same_field = (all(row["kind"] == "fringe_spacing" for row in rows)
                  and all(rows[0].get(key) is not None and rows[0][key] == rows[1].get(key)
                          for key in ("acquisition", "raw_source", "roi", "calibration")))
    if not same_field or bulk is None:
        raise Blocked("Orientation requires two indexed fringes from the same calibrated image and ROI")
    spacing = {key: assessed[key]["status"] for key in pair}
    if any(status != "consistent" for status in spacing.values()):
        return dict(status="unresolved", reason_code="indexed_spacing_not_consistent",
                    input_constraints=pair, spacing_status=spacing, zone_axis_hypothesis=None)
    a, b = [number(row["normal_deg"], -1e-30, 180) for row in rows]
    measured = abs((a-b+90) % 180 - 90)
    # Same raster: unknown covariance. Sum the marginal errors as an upper bound.
    sigma = sum(number(row["uncertainty_normal_deg"], 0, 90) for row in rows)
    if measured <= 2 * sigma:
        raise Blocked("Two independent projected normals are not resolved")
    planes = np.array([integer_plane(by_key[key]["hkl"]) for key in pair])
    zone = np.cross(*planes)
    divisor = gcd(*map(int, zone))
    tested = compare_numeric(measured, angle(*(planes @ bulk.cell.reciprocal())), sigma, 0)
    if divisor:
        zone //= divisor
        if next(component for component in zone if component) < 0:
            zone = -zone
    else:
        tested["status"] = "inconsistent"
    return dict(tested, input_constraints=pair, angular_sigma_upper_deg=sigma,
                zone_axis_hypothesis=zone.tolist() if divisor and tested["status"] == "consistent" else None,
                scope="Unoriented zone line conditional on both assigned in-zone reflections; no atomic positions in depth")


def facet_result(constraint, bulk, hkl, proposed, review):
    fields(review, "zone", "edge_direction_deg", "angle_sigma_deg", "locator")
    string(review["locator"])
    zone, fringe, face = map(integer_plane, (review["zone"], hkl, proposed))
    if (fringe @ zone != 0 or face @ zone != 0):
        return dict(status="inconsistent", reason="fringe or facet is outside the independently indexed zone")
    phi = np.deg2rad(number(review["edge_direction_deg"], -1e-30, 180) - constraint["normal_deg"])
    observed = float(np.rad2deg(np.arccos(abs(np.cos(phi)))))
    assert 0 <= observed <= 90
    edge = np.cross(zone @ bulk.cell, face @ bulk.cell.reciprocal())
    predicted = angle(edge, fringe @ bulk.cell.reciprocal())
    edge_sigma = number(review["angle_sigma_deg"], 0, 90)
    fft_sigma = number(constraint["uncertainty_normal_deg"], 0, 90)
    combined = float(np.hypot(edge_sigma, fft_sigma))
    return dict(compare_numeric(observed, predicted, combined, 0),
                edge_uncertainty_deg=edge_sigma, fft_uncertainty_deg=fft_sigma, combined_uncertainty_deg=combined)


def check_observation(constraint, atoms, bulk, recipe, check):
    from ase.data import covalent_radii

    kind = constraint["kind"]
    if kind in ("diffraction_spacing", "fringe_spacing"):
        fields(check, "constraint", "hkl", "model_sigma", *(["facet_review"] if "facet_review" in check else []))
        if bulk is None:
            raise ValueError("Spacing comparison requires a reviewed bulk reference")
        result = check_spacing(constraint, bulk, check)
        if "facet_review" in check:
            if kind != "fringe_spacing" or recipe["kind"] != "slab":
                raise ValueError("Facet comparison requires fringe and slab evidence")
            result["facet_projection"] = facet_result(constraint, bulk, check["hkl"], recipe["miller"],
                                                      check["facet_review"])
            if result["facet_projection"]["status"] != "consistent":
                result["status"] = "inconsistent"
        return result
    if kind == "element_distribution":
        fields(check, "constraint", "modeled_elements")
        values = check["modeled_elements"]
        if (not isinstance(values, list) or not values or not set(values) <= set(constraint["value"])):
            raise ValueError("Declare modeled channels within the measured EDS channels")
        status = "consistent" if set(values) <= set(atoms.get_chemical_symbols()) else "inconsistent"
        if status == "consistent" and recipe["kind"] == "interface":
            return interface_projection(constraint, values)
        if set(values) & set(constraint.get("unresolved_channels", [])):
            return dict(status="unresolved", evidence_scope="At least one selected EDS channel lacks resolved spatial contrast")
        return dict(status=status, evidence_scope="element compatibility in a projection; interface connectivity unresolved")
    fields(check, "constraint", "model_sigma")
    model_sigma = number(check["model_sigma"], -1e-30, 1000)
    if kind == "particle_diameter":
        if atoms.pbc.any():
            return dict(status="inapplicable", reason="projected particle diameter requires a finite candidate")
        if recipe["kind"] != "particle":
            return dict(status="inapplicable", reason="finite reference lacks a registered spherical envelope model")
        # A radius-inflated x/y envelope is a model approximation, not a direct microscopy observable.
        xy = atoms.positions[:, :2]
        radius = covalent_radii[atoms.numbers, None]
        sides = (xy + radius).max(axis=0) - (xy - radius).min(axis=0)
        result = compare_numeric(constraint["value"], np.sqrt(np.prod(sides)) / 10, constraint["uncertainty"], model_sigma)
        return dict(result, model_geometry="projected equivalent diameter of ellipse spanning atomic radii")
    if kind == "oxygen_vacancy_fraction":
        return check_oxygen_fraction(constraint, atoms, recipe, model_sigma)
    return dict(status="unresolved", reason="No matching validated forward observable for this candidate")


def check_oxygen_fraction(constraint, atoms, recipe, model_sigma):
    if recipe["kind"] == "vacancy" and atoms.info["vacancy"]["removed_element"] == "O":
        return compare_numeric(constraint["value"], 1 / atoms.info["vacancy"]["parent_element_count"],
                               constraint["uncertainty"], model_sigma)
    if recipe["kind"] != "slab":
        return dict(status="inapplicable", reason="Oxygen vacancy fractions require a verified oxygen removal recipe")
    sites = recipe.get("oxygen_sites")
    if sites is None:
        return dict(status="unresolved", reason="No matching validated forward observable for this candidate")
    remaining = atoms.get_chemical_symbols().count("O")
    removed = len(recipe["removals"])
    if type(sites) is not int or not 1 <= sites <= MAX_STRUCTURE_ATOMS or sites != remaining + removed:
        raise ValueError("Oxygen-site denominator differs from the stoichiometric slab and declared removals")
    return compare_numeric(constraint["value"], removed / sites, constraint["uncertainty"], model_sigma)


def interface_projection(constraint, elements):
    if set(elements) & set(constraint.get("unresolved_channels", [])):
        return dict(status="unresolved", projected_overlap="unresolved_spatial_contrast",
                    evidence_scope="At least one requested channel has no measured spatial contrast")
    requested = {frozenset(pair) for pair in combinations(set(elements), 2)}
    thresholds = constraint.get("uncertainty", {}).get("threshold_checks", ())
    projected = bool(requested and thresholds) and all(
        requested <= {frozenset(pair["elements"]) for pair in threshold["overlaps"] if pair["iou"] > 0}
        for threshold in thresholds
    )
    return dict(status="consistent" if projected else "unresolved",
                projected_overlap="detected_at_tested_thresholds" if projected else "not_established",
                evidence_scope="element compatibility in a projection; interface connectivity unresolved")


def particle(bulk, recipe):
    diameter = number(recipe["diameter_A"], 0, 100)
    center = np.asarray(recipe["center_fractional"], dtype=float)
    if center.shape != (3,) or not np.isfinite(center).all() or np.any((center < 0) | (center >= 1)):
        raise ValueError("Declare a finite particle center within the reference cell")
    bounds = np.ceil(.5 * diameter * np.linalg.norm(bulk.cell.reciprocal(), axis=1) + 1).astype(int)
    if np.prod(2 * bounds + 1) * len(bulk) > 1_000_000:
        raise Blocked("Particle enumeration exceeds the bounded construction domain")
    shifts = np.asarray(list(product(*(range(-n, n + 1) for n in bounds)))) @ bulk.cell
    bulk = bulk.copy()
    bulk.wrap()
    offsets = bulk.positions - center @ bulk.cell
    distances = np.linalg.norm(shifts[:, None] + offsets, axis=2)
    cell_ids, atom_ids = np.where(distances <= .5 * diameter)
    if not 2 <= len(atom_ids) <= MAX_STRUCTURE_ATOMS:
        raise Blocked("Particle size outside the bounded cooperative atom budget")
    atoms = bulk[atom_ids]
    atoms.positions += shifts[cell_ids]
    atoms.pbc = False
    atoms.set_cell([diameter+16] * 3)
    atoms.center()
    return atoms


def prepare(root, recipe, references):
    from .configuration_geometry import indices, structure

    kind = recipe.get("kind")
    required = {
        "slab": ("reference", "miller", "cut", "family", "pair", "removals"),
        "reference": ("reference", "pbc"),
        "particle": ("reference", "diameter_A", "center_fractional"),
        "vacancy": ("reference", "defect"),
        "interface": ("lower", "upper", "gap_A", "max_strain_fraction", "shift_fractional"),
    }
    if kind not in required:
        raise ValueError("Unknown bounded candidate geometry")
    if "oxygen_sites" in recipe and kind != "slab":
        raise Blocked("Oxygen-site counts require a verified slab removal recipe")
    fields(recipe, "kind", *required[kind], *(["oxygen_sites"] if "oxygen_sites" in recipe else []))
    keys = [recipe[k] for k in ("lower", "upper")] if kind == "interface" else [recipe["reference"]]
    refs = [references[identifier(key)] for key in keys]
    data = [source_bytes(root, ref["artifact"]) for ref in refs]
    sources = [dict(id=key, **ref) for key, ref in zip(keys, refs, strict=True)]
    bulk = None
    if kind == "interface":
        atoms = stack_interface(data, refs, recipe)
    elif kind == "reference":
        atoms = structure(data[0], refs[0]["format"], recipe["pbc"])
    else:
        bulk = read_bulk(data[0], refs[0]["format"])
        if kind == "particle":
            atoms = particle(bulk, recipe)
        elif kind == "vacancy":
            atoms = locate_vacancy(bulk, recipe["defect"])
        else:
            atoms, _ = slab_from_bulk(bulk, recipe["miller"], recipe["cut"])
            drops = indices(recipe["removals"], len(atoms))
            if any(atoms[i].symbol != "O" for i in drops):
                raise ValueError("Oxygen-vacancy recipes may remove only indexed oxygen atoms")
            if drops:
                del atoms[drops]
    validate_geometry(atoms)
    return atoms, bulk, sources, data[0]


def locate_vacancy(parent, defect):
    """Use explicit local constraints to find a single vacancy in an assigned ordered cell."""
    from collections import Counter
    from ase.formula import Formula

    fields(defect, "parent_formula", "formula", "vacancy", "anchors_A")
    parent_symbols = parent.get_chemical_symbols()
    composition = Counter(parent_symbols)
    element = string(defect["vacancy"])
    if (not parent.pbc.all() or not 3 <= len(parent) <= 128 or
            not composition[element] or Formula(string(defect["parent_formula"])).count() != dict(composition)):
        raise Blocked("Vacancy requires the exact ordered parent cell composition")
    expected = composition.copy()
    expected[element] -= 1
    if (+expected) != Counter(Formula(string(defect["formula"])).count()):
        raise Blocked("Defect composition must conserve every site except one declared vacancy")
    validate_geometry(parent)
    anchors = defect["anchors_A"]
    if not isinstance(anchors, list) or not 1 <= len(anchors) <= 8:
        raise Blocked("Supply 1–8 explicit local distance constraints to numbered parent atoms")
    candidates = np.flatnonzero(np.asarray(parent_symbols) == element)
    observations = {}
    for anchor in anchors:
        fields(anchor, "parent_index", "distance_A", "uncertainty_A")
        index = anchor["parent_index"]
        if type(index) is not int or not 1 <= index <= len(parent) or index in observations:
            raise ValueError("Use unique one-based anchor indices in the assigned parent")
        distance = number(anchor["distance_A"], 0, 30)
        sigma = number(anchor["uncertainty_A"], 0, 5)
        measured = parent.get_distances(index - 1, candidates, mic=True)
        observations[index] = dict(zip(candidates.tolist(), measured.tolist(), strict=True))
        candidates = candidates[(candidates != index - 1) & (np.abs(measured - distance) <= 2 * sigma)]
    if len(candidates) != 1:
        raise Blocked(f"Vacancy site unresolved; matching one-based parent indices: {(candidates + 1).tolist()}")
    removed = int(candidates[0])
    kept = [i for i in range(len(parent)) if i != removed]
    atoms = parent[kept]
    validate_geometry(atoms)
    atoms.info["vacancy"] = dict(removed_element=element, parent_element_count=composition[element],
                                 removed_parent_index_1based=removed + 1, generated_to_parent_index=kept,
                                 parent_distances_A=[dict(parent_index=index, distance_A=distances[removed])
                                                     for index, distances in observations.items()])
    return atoms



def oxide_defect_inputs(parent, plan):
    from collections import Counter
    from ase.data import atomic_numbers
    from .structure_recovery import formula_counts

    fields(plan, "repeat", "substitution", "oxygen_vacancies", "formal_valences", "electron_compensation",
           "composition", "source", "max_candidates")
    string(plan["source"])
    repeat = plan["repeat"]
    if (not isinstance(repeat, list) or len(repeat) != 3 or any(type(x) is not int or not 1 <= x <= 5 for x in repeat)
            or not parent.pbc.all() or len(parent)*np.prod(repeat) > MAX_STRUCTURE_ATOMS):
        raise Blocked("Expected a fully periodic bounded oxide supercell")
    validate_geometry(parent)
    sup = parent.repeat(repeat)
    sup.wrap()
    elements = np.asarray(sup.get_chemical_symbols())
    base = Counter(elements.tolist())
    if "O" not in base or len(base) < 2:
        raise Blocked("Expected an explicitly ordered oxide parent")
    substitution = fields(plan["substitution"], "host", "dopant", "count")
    host, dopant, n_sub = (substitution[k] for k in ("host","dopant","count"))
    n_vac = plan["oxygen_vacancies"]
    limit = plan["max_candidates"]
    electrons = plan["electron_compensation"]
    if (type(n_sub) is not int or not 0 <= n_sub <= 4 or type(n_vac) is not int or not 0 <= n_vac <= 4
            or not n_sub+n_vac or type(limit) is not int or not 1 <= limit <= 64
            or type(electrons) is not int or abs(electrons) > 32):
        raise ValueError("Declare bounded whole-atom edits, signed electron compensation and output limit")
    if n_sub and (host in ("O", dopant) or host not in base or dopant not in atomic_numbers
                  or dopant in ("X", "O") or base[host] < n_sub):
        raise Blocked("Invalid oxide substitution identities or counts")
    if not n_sub and (host is not None or dopant is not None):
        raise ValueError("Use null host and dopant when no substitution is requested")
    if n_vac >= base["O"]:
        raise Blocked("Vacancies must leave part of the oxygen sublattice occupied")
    valences = plan["formal_valences"]
    required = set(base) | ({dopant} if n_sub else set())
    if (not isinstance(valences,dict) or set(valences) != required or valences.get("O") != -2
            or any(type(q) is not int or (e != "O" and not 1 <= q <= 8) for e,q in valences.items())):
        raise Blocked("Formal oxidation assumptions require every element; oxygen is -2")
    if sum(n*valences[e] for e,n in base.items()) != 0:
        raise Blocked("Declared valences do not describe a neutral ordered parent")
    expected = base.copy()
    expected["O"] -= n_vac
    if n_sub:
        expected[host] -= n_sub
        expected[dopant] += n_sub
    expected = +expected
    if expected != Counter(formula_counts(plan["composition"], reduce=False)):
        raise Blocked("Constructed stoichiometry does not match the declared exact cell composition")
    if sum(n*valences[e] for e,n in expected.items()) != electrons:
        raise Blocked("Formal ionic and electronic compensation are not charge neutral")
    return sup, elements, expected, repeat, n_sub, n_vac, host, dopant, limit


def oxide_site_operations(sup, tolerance):
    import spglib

    elements = np.asarray(sup.get_chemical_symbols())
    positions = sup.get_scaled_positions()
    cell = np.asarray(sup.cell)
    symmetry = spglib.get_symmetry((cell, positions, sup.numbers), symprec=tolerance)
    if symmetry is None:
        raise Blocked("Cannot establish parent supercell symmetry")
    operations = set()
    for rotation, translation in zip(symmetry["rotations"],symmetry["translations"],strict=True):
        delta = (positions @ rotation.T + translation)[:,None,:] - positions[None,:,:]
        distances = np.linalg.norm((delta - np.rint(delta)) @ cell, axis=2)
        distances[elements[:,None] != elements[None,:]] = np.inf
        mapping = np.argmin(distances, axis=1)
        if len(set(mapping)) != len(sup) or np.any(distances[np.arange(len(sup)),mapping] > tolerance):
            raise Blocked("Parent symmetry lacks a verified species-preserving site permutation")
        operations.add(tuple(mapping))
    return operations


def oxide_defect_candidates(parent, plan):
    """Enumerate orbits of explicitly charge-compensated ordered oxide realizations."""
    from math import comb

    try:
        tolerance = 1e-4
        sup, elements, expected, repeat, n_sub, n_vac, host, dopant, limit = oxide_defect_inputs(parent,plan)
        operations = oxide_site_operations(sup,tolerance)
    except ImportError as exc:
        raise Blocked("Install the common oxide-defects extra for symmetry enumeration") from exc
    cations = np.flatnonzero(elements == host).tolist() if n_sub else []
    oxygen = np.flatnonzero(elements == "O").tolist()
    workload = comb(len(cations), n_sub)*comb(len(oxygen), n_vac)
    if workload > 50_000:
        raise Blocked("Defect configuration space exceeds the bounded symmetric enumeration budget")
    orbits = defect_orbits(cations, oxygen, n_sub, n_vac, operations)
    candidates, geometry_failures = materialize_defect_orbits(sup, orbits, dopant, expected, limit)
    mapping = [dict(parent_index_0based=i, translation_cell=list(cell_index))
               for cell_index in product(*(range(n) for n in repeat)) for i in range(len(parent))]
    return candidates, dict(symmetry_tolerance_A=tolerance, symmetry_operations=len(operations), cell_repeat=repeat,
                            total_orbits=len(orbits), occupancy_models_saved=len(candidates), orbits=orbits,
                            selection="no truncation" if len(orbits) <= limit else
                            "round robin across dopant-pair distance strata, then across vacancy-environment strata; no energy ranking",
                            enumerated_configuration_count=workload, geometry_failures=geometry_failures,
                            composition=dict(expected), supercell_to_parent=mapping, charge_model=plan,
                            interpretation="Ordered realizations of an assumed composition; no determined vacancy location")


def defect_orbits(cations, oxygen, n_sub, n_vac, operations):
    seen, records = set(), []
    for replacements in combinations(cations,n_sub):
        for removals in combinations(oxygen,n_vac):
            state = (replacements,removals)
            if state in seen:
                continue
            orbit = {(tuple(sorted(op[i] for i in replacements)), tuple(sorted(op[i] for i in removals)))
                     for op in operations}
            seen.update(orbit)
            records.append(dict(orbit_id=f"orbit_{len(records):05}", multiplicity=len(orbit),
                                substituted_supercell_indices_0based=replacements,
                                removed_oxygen_supercell_indices_0based=removals))
    return records


def diverse_defect_order(orbits, distances):
    from .structure_recovery import diversified_rows

    def signature(pairs):
        return tuple(sorted(round(float(distances[i,j]),4) for i,j in pairs))

    groups = {}
    for row in orbits:
        dopants = row["substituted_supercell_indices_0based"]
        vacancies = row["removed_oxygen_supercell_indices_0based"]
        row["dopant_pair_distances_A"] = signature(combinations(dopants,2))
        row["dopant_vacancy_distances_A"] = signature(product(dopants,vacancies))
        row["vacancy_pair_distances_A"] = signature(combinations(vacancies,2))
        groups.setdefault(row["dopant_pair_distances_A"],[]).append(row)
    by_environment = [diversified_rows(rows,lambda row:(row["dopant_vacancy_distances_A"],row["vacancy_pair_distances_A"]))
                      for rows in groups.values()]
    return [group[i] for i in range(max(map(len,by_environment),default=0)) for group in by_environment if i<len(group)]


def materialize_defect_orbits(supercell, orbits, dopant, expected, limit):
    from collections import Counter

    diversified = diverse_defect_order(orbits,supercell.get_all_distances(mic=True))
    ordered = orbits if len(orbits)<=limit else diversified
    candidates, failures = [], []
    for row in ordered:
        row["status"] = "not_exported_limit"
        if len(candidates) >= limit:
            continue
        replacements = row["substituted_supercell_indices_0based"]
        removals = row["removed_oxygen_supercell_indices_0based"]
        keep = [i for i in range(len(supercell)) if i not in removals]
        atoms = supercell.copy()
        for i in replacements:
            atoms[i].symbol=dopant
        atoms=atoms[keep]
        try:
            validate_geometry(atoms)
        except Blocked as exc:
            row.update(status="geometry_rejected",reason=str(exc))
            failures.append(row.copy())
            continue
        if Counter(atoms.get_chemical_symbols()) != expected:
            raise ValueError("Internal composition and mapping error")
        row["status"]="exported"
        candidates.append((atoms,dict(row,generated_to_supercell_0based=keep)))
    return candidates,failures

MIN_COVALENT_DISTANCE_FRACTION = .55


def validate_geometry(atoms):
    from ase.data import covalent_radii
    from .configuration_geometry import neighbors

    if not 2 <= len(atoms) <= MAX_STRUCTURE_ATOMS or not np.isfinite(atoms.positions).all():
        raise Blocked("Candidate geometry outside bounded atom or coordinate domain")
    edges, clashes = neighbors(atoms, .65)
    radii = covalent_radii[atoms.numbers]
    too_close = any(edge["distance_A"] < MIN_COVALENT_DISTANCE_FRACTION *
                    sum(radii[index - 1] for index in edge["atoms"]) for edge in edges)
    if clashes or too_close:
        raise Blocked("Severe interatomic overlaps in candidate coordinates")


def stack_interface(data, refs, recipe):
    from .configuration_geometry import structure

    a, b = [structure(raw, ref["format"], [True, True, False]) for raw, ref in zip(data, refs, strict=True)]
    directions = []
    for layer in (a, b):
        cell = np.asarray(layer.cell)
        if np.linalg.det(cell) <= 0 or cell[2, 2] <= 0:
            raise Blocked("Interface cells must be right-handed with positive volume and upward c")
        unit = cell / layer.cell.lengths()[:, None]
        if not np.allclose(unit[:2, 2], 0) or not np.allclose(unit[2, :2], 0):
            raise Blocked("Interface cells require an xy plane and an orthogonal c vector")
        directions.append(unit[:2])
    a_xy, b_xy = directions
    # The ordered in-plane bases may differ by a proper rotation, but not by reflection or shear.
    if (not np.allclose(a_xy @ a_xy.T, b_xy @ b_xy.T, atol=.01)
            or np.any(np.abs(a.cell.lengths()[:2] / b.cell.lengths()[:2] - 1)
                      > number(recipe["max_strain_fraction"], -1e-30, .08))):
        raise Blocked("Interface exceeds the reviewed in-plane cell mismatch limit")
    shift = recipe["shift_fractional"]
    if not isinstance(shift, list) or len(shift) != 2:
        raise ValueError("Declare two in-plane fractional translation components")
    u, v = [number(x, -1.000001, 1) for x in shift]
    b.set_cell([*a.cell[:2], b.cell[2]], scale_atoms=True)
    b.translate(u*a.cell[0] + v*a.cell[1])
    b.translate([0, 0, a.positions[:, 2].max() - b.positions[:, 2].min() + number(recipe["gap_A"], 0, 12)])
    a += b
    a.center(vacuum=8, axis=2)
    a.wrap()
    return a


def model(out, root, proposal, references, constraints):
    fields(proposal, "id", "hypothesis", "assumptions", "recipe", "checks", "adsorption",
           *(["orientation_pair"] if "orientation_pair" in proposal else []))
    key = identifier(proposal["id"])
    string(proposal["hypothesis"])
    if not isinstance(proposal["assumptions"], list) or len(proposal["assumptions"]) > 16:
        raise ValueError("Declare bounded model assumptions")
    for assumption in proposal["assumptions"]:
        string(assumption)
    if not isinstance(proposal["checks"], list) or not 1 <= len(proposal["checks"]) <= 64:
        raise ValueError("Each candidate needs explicit observable bindings")
    recipe = proposal["recipe"]
    atoms, bulk, sources, raw = prepare(root, recipe, references)
    if (recipe["kind"] == "reference" and atoms.pbc.all()
            and any(constraints.get(check["constraint"], {}).get("kind") in ("diffraction_spacing", "fringe_spacing")
                    for check in proposal["checks"])):
        bulk = atoms
    assessed = {}
    for check in proposal["checks"]:
        ref = string(check["constraint"])
        if ref in assessed or ref not in constraints:
            raise ValueError("Unknown or duplicate candidate constraint: " + ref)
        evidence = constraints[ref]
        assessed[ref] = dict(check_observation(evidence, atoms, bulk, recipe, check),
                             measurement_sha256=evidence["measurement_sha256"], source=evidence["raw_source"])
        if "spatial_registration" in evidence:
            assessed[ref]["spatial_registration"] = evidence["spatial_registration"]
        if "registered_projection" in evidence:
            assessed[ref]["registered_projection"] = evidence["registered_projection"]
    if "orientation_pair" in proposal:
        pair = proposal["orientation_pair"]
        orientation = projected_orientation(pair, bulk, proposal["checks"], constraints, assessed)
        assessed[pair[0]]["projected_orientation"] = orientation
        if orientation["status"] == "inconsistent":
            assessed[pair[0]]["status"] = "inconsistent"
    lattice = indexed_lattice(bulk, proposal["checks"], constraints, assessed)
    verdict = experimental_decision(assessed)
    geometry = None
    placements = None
    if verdict["outcome"] == "consistent_hypothesis":
        geometry = export(out, key, atoms, raw, sources, recipe)
        if proposal["adsorption"] is not None:
            placement = fields(proposal["adsorption"], "assignment", "snapshot")
            snapshot = fields(placement["snapshot"], "path", "sha256")
            source_bytes(root, snapshot)
            placements = reviewed_adsorption(placement["assignment"], root / snapshot["path"], out, geometry)
    return dict(id=key, hypothesis=proposal["hypothesis"], assumptions=proposal["assumptions"], recipe=recipe,
                parents=sources, constraints=assessed, remaining_constraints=sorted(set(constraints)-assessed.keys()),
                geometry=geometry, lattice=lattice, qualification=verdict, adsmind=placements,
                identity_sha256=sha256_json(dict(proposal=proposal, parents=sources, constraints=assessed,
                                                geometry=geometry)))


def indexed_lattice(bulk, checks, constraints, assessed):
    if bulk is None:
        return None
    cell = bulk.cell.cellpar()
    result = dict(reference_cell_A_deg=cell.tolist(), scope="indexed reference comparison")
    if not np.allclose(cell[:3], cell[0]) or not np.allclose(cell[3:], 90):
        return result
    hits = []
    for check in checks:
        key = check["constraint"]
        row = constraints[key]
        if row["kind"] == "diffraction_spacing" and assessed[key]["status"] == "consistent":
            norm = np.linalg.norm(integer_plane(check["hkl"], limit=DIFFRACTION_INDEX_LIMIT))
            hits.append(dict(constraint=key, a_A=float(row["value"]*norm), uncertainty_A=float(row["uncertainty"]*norm)))
    if len(hits) >= 2:
        result["cubic_a_A"] = float(np.median([row["a_A"] for row in hits]))
        result["reflections"] = hits
        result["uncertainty_scope"] = "individual reflection intervals; shared calibration prevents independent averaging"
    return result


def export(out, key, atoms, bulk_raw, sources, recipe):
    from ase.io import write
    from .configuration_geometry import structure

    if recipe["kind"] == "slab" and not recipe["removals"]:
        # Preserve the existing reviewed slab serialization and AdsMind site routing.
        family = None if recipe["family"] is None else identifier(recipe["family"])
        return construct(bulk_raw, sources[0]["format"], family, recipe["pair"],
                         recipe["miller"], recipe["cut"], out)
    grouped, order = group_species(atoms)
    stream = StringIO()
    fmt = "vasp" if any(atoms.pbc) else "xyz"
    write(stream, grouped, format=fmt)
    raw = stream.getvalue().encode("utf-8")
    recovered = structure(raw, fmt, grouped.pbc.tolist())
    if (recovered.get_chemical_symbols() != grouped.get_chemical_symbols()
            or not np.allclose(recovered.positions, grouped.positions, atol=1e-6, rtol=0)
            or (grouped.pbc.any() and not np.allclose(recovered.cell, grouped.cell, atol=1e-6, rtol=0))):
        raise Blocked("Candidate export failed atomic-identity or coordinate round trip")
    name = key + "." + fmt
    with (out / name).open("xb") as output:
        output.write(raw)
    result = dict(id=key, path=name, sha256=sha256_bytes(raw), atom_count=len(atoms), formula=atoms.get_chemical_formula(),
                  pbc=grouped.pbc.tolist(), cell_A=grouped.cell.tolist() if grouped.pbc.any() else None,
                  output_to_generated_index_0based=order, geometry="unrelaxed", overlap_check="pass")
    if recipe["kind"] == "vacancy":
        remap = dict(atoms.info["vacancy"])
        kept = remap.pop("generated_to_parent_index")
        result.update(remap, output_to_parent_index_0based=[kept[i] for i in order])
    return result
