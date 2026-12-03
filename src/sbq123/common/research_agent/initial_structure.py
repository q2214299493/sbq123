"""Seed ordered crystal hypotheses from admitted diffraction and explicit prototype priors."""
from collections import Counter
from io import StringIO
from itertools import product
import re

import numpy as np

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json
from .contracts import Blocked, fields, identifier, string
from .experimental_models import reflection_allowed, validate_geometry
from .measurement_images import number


METHOD = "bounded_ordered_prototype_indexing/1"


def prior_source(source, excluded_dois):
    fields(source, "doi", "locator")
    doi = string(source["doi"]).lower()
    if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        raise ValueError("Structural prior requires a bare source DOI")
    if doi in excluded_dois:
        raise Blocked("Target publication cannot supply the structural prior")
    string(source["locator"])


def prototype(entry, excluded_dois):
    from ase.data import atomic_numbers
    from ase.formula import Formula
    from ase.spacegroup import crystal

    fields(entry, "role", "source", "formula", "space_group", "setting", "cell_A", "sites",
           "relative_cell_bound", "surfaces")
    prior_source(entry["source"], excluded_dois)
    if entry["role"] not in ("sample", "substrate"):
        raise ValueError("Prototype role must be sample or substrate")
    group, setting = entry["space_group"], entry["setting"]
    if type(group) is not int or not (16 <= group <= 74 or 75 <= group <= 142 or 195 <= group <= 230):
        raise Blocked("Indexing supports ordered orthorhombic, tetragonal and cubic prototypes")
    if type(setting) is not int or setting not in (1, 2):
        raise ValueError("Expected an explicit space-group setting")
    axes = np.asarray(entry["cell_A"], dtype=float)
    if axes.shape != (3,) or not np.isfinite(axes).all() or np.any((axes < 1) | (axes > 35)):
        raise ValueError("Expected three finite orthogonal cell lengths in angstroms")
    groups = ([0, 0, 0] if group >= 195 else [0, 0, 1] if group >= 75 else [0, 1, 2])
    transform = np.eye(max(groups) + 1)[groups]
    lengths = axes[np.unique(groups, return_index=True)[1]]
    if not np.allclose(transform @ lengths, axes, rtol=0, atol=1e-8):
        raise ValueError("Cell lengths disagree with the prototype symmetry")
    sites = entry["sites"]
    if not isinstance(sites, list) or not 1 <= len(sites) <= 8:
        raise ValueError("Supply 1–8 ordered asymmetric-unit sites")
    symbols, positions = [], []
    for site in sites:
        fields(site, "element", "fractional")
        symbol, xyz = site["element"], site["fractional"]
        if symbol not in atomic_numbers or symbol == "X":
            raise ValueError("Prototype site requires a real element")
        if not isinstance(xyz, list) or len(xyz) != 3:
            raise ValueError("Expected a fractional site triple")
        symbols.append(symbol)
        positions.append([number(value, -1e-30, 1) for value in xyz])
    atoms = crystal(symbols, positions, spacegroup=group, setting=setting,
                    cellpar=[*axes, 90, 90, 90], onduplicates="error")
    composition = Formula(atoms.get_chemical_formula()).reduce()[0].count()
    if composition != Formula(string(entry["formula"])).reduce()[0].count() or not 2 <= len(atoms) <= 128:
        raise Blocked("Expanded prototype fails its declared composition or atom-count domain")
    validate_geometry(atoms)
    bound = number(entry["relative_cell_bound"], 0, .025)
    surfaces = entry["surfaces"]
    if not isinstance(surfaces, list) or len(surfaces) > 2 or (surfaces and entry["role"] != "sample"):
        raise ValueError("Supply up to two independently sourced sample facet priors")
    for surface in surfaces:
        from .construction_geometry import parameters
        fields(surface, "miller", "source")
        parameters(surface["miller"], 0)
        prior_source(surface["source"], excluded_dois)
    return atoms, lengths, transform, bound


def reflection_lines(atoms, transform, smallest_d, bound):
    largest = atoms.cell.lengths().max()
    limit = int(np.floor(largest * (1 + bound) / smallest_d))
    if limit > 12:
        raise Blocked("Measured reflection range exceeds the supported Miller-index domain")
    axis = list(range(limit + 1)) + list(range(-1, -limit - 1, -1))
    planes = np.array(list(product(axis, repeat=3)), dtype=int)[1:]
    reciprocal = np.linalg.norm(planes @ atoms.cell.reciprocal(), axis=1)
    planes = planes[reciprocal * smallest_d <= 1 + bound]
    planes = planes[reflection_allowed(atoms, planes)]
    coefficients, names = np.unique(planes**2 @ transform, axis=0, return_index=True)
    return coefficients, planes[names]


def index_prototype(rows, lengths, coefficients, planes, bound):
    from scipy.optimize import least_squares

    measured = np.array([row["value"] for row in rows.values()])
    sigma = np.array([row["uncertainty"] for row in rows.values()])
    prior_d = 1 / np.sqrt(coefficients @ (lengths**-2))
    assignments = []
    for i, (d, error) in enumerate(zip(measured, sigma, strict=True)):
        nearby = np.flatnonzero(np.abs(prior_d - d) <= 2 * error + bound * prior_d)
        if len(nearby) == 1:
            assignments.append((i, int(nearby[0])))
    frequency = Counter(j for _, j in assignments)
    pairs = [(i, j) for i, j in assignments if frequency[j] == 1]
    min_lines = max(3, len(lengths) + 1)
    if len(pairs) < min_lines:
        return None, {}, "Insufficient uniquely indexable diffraction lines"
    observation, line = np.asarray(pairs).T
    design = coefficients[line]
    if np.linalg.matrix_rank(design) != len(lengths):
        return None, {}, "Diffraction lines do not constrain all independent cell axes"

    def residual(cell, indices):
        return ((1 / np.sqrt(design[indices] @ (cell**-2)) - measured[observation[indices]])
                / sigma[observation[indices]])

    all_rows = np.arange(len(pairs))
    limits = lengths * (1 - bound), lengths * (1 + bound)
    estimate = least_squares(residual, lengths, args=(all_rows,), bounds=limits, loss="soft_l1")
    inliers = np.flatnonzero(np.abs(residual(estimate.x, all_rows)) <= 2)
    if not estimate.success or len(inliers) < min_lines or np.linalg.matrix_rank(design[inliers]) != len(lengths):
        return None, {}, "Prototype has insufficient independent lines within measurement uncertainty"
    fit = least_squares(residual, estimate.x, args=(inliers,), bounds=limits)
    if not fit.success or np.any(np.abs(residual(fit.x, inliers)) > 2):
        return None, {}, "Retained reflections fail the joint cell fit"
    keys = list(rows)
    indexed = {keys[observation[i]]: planes[line[i]].tolist() for i in inliers}
    return fit.x, indexed, None


def peak_attribution(atoms, transform, diffraction, fit_cell):
    """Compare peak centers at the frozen cell without re-indexing or fitting it."""
    smallest = min(row["value"] - 2 * row["uncertainty"] for row in diffraction.values())
    if smallest <= 0:
        raise Blocked("Nonpositive lower diffraction-spacing bound")
    coefficients, planes = reflection_lines(atoms, transform, smallest, 0)
    expected = 1 / np.sqrt(coefficients @ (fit_cell**-2))
    return {key: planes[np.abs(expected - row["value"]) <= 2 * row["uncertainty"]].tolist()
            for key, row in diffraction.items()}


def partition_peaks(constraints, holdout):
    diffraction = {key: row for key, row in constraints.items() if row["kind"] == "diffraction_spacing"}
    if (not isinstance(holdout, (tuple, list)) or any(type(i) is not int or not 0 <= i < len(diffraction) for i in holdout)
            or len(set(holdout)) != len(holdout)):
        raise ValueError("Holdout peaks must be distinct zero-based positions in the resolved XRD peak list")
    held_keys = {key for i, key in enumerate(diffraction) if i in holdout}
    training = {key: row for key, row in diffraction.items() if key not in held_keys}
    attribution = {key: dict(partition="holdout" if key in held_keys else "training_pool",
                             compatible_candidates={}) for key in diffraction}
    if any(not np.isfinite([row["value"], row["uncertainty"]]).all() or row["uncertainty"] <= 0
           for row in diffraction.values()):
        raise ValueError("Expected finite XRD spacings and positive uncertainties")
    return diffraction, training, attribution


def assess_fitted_peaks(name, record, atoms, transform, diffraction, cell, attribution):
    try:
        predicted = peak_attribution(atoms, transform, diffraction, cell)
    except Blocked as exc:
        record["peak_attribution_unresolved"] = str(exc)
        return
    for key, compatible in predicted.items():
        if compatible:
            attribution[key]["compatible_candidates"][name] = compatible
    record["held_out_compatible"] = [key for key, matches in predicted.items()
                                     if matches and attribution[key]["partition"] == "holdout"]


def generate(out, entries, constraints, *, sample_formula, excluded_dois=(), holdout=()):
    """Prepare provenance-bound construction proposals without reading any reference coordinates."""
    from ase.formula import Formula
    from ase.io import write

    if not isinstance(entries, dict) or not 1 <= len(entries) <= 5:
        raise ValueError("Supply 1–5 declared prototype priors")
    formulas = sample_formula if isinstance(sample_formula, list) else [sample_formula]
    if not 1 <= len(formulas) <= 5:
        raise ValueError("Supply 1–5 declared sample formula priors")
    formulas = [Formula(string(value)).reduce()[0].count() for value in formulas]
    prototypes, records, references, proposals, substrate = {}, {}, {}, [], {}
    diffraction, training, attribution = partition_peaks(constraints, holdout)
    summary = dict(method=METHOD, prototypes=records, possible_substrate_peaks=substrate,
                   peak_attribution=attribution, holdout_scope="same-scan peak split" if holdout else "none",
                   sample_formula_prior=sample_formula,
                   scope="ordered prototype indexing from peak centers; no phase fractions or texture fit")
    if len(training) < 3:
        return dict(summary, outcome="abstained", reason="At least three XRD training lines are required"), proposals, references

    smallest = min(row["value"] - 2 * row["uncertainty"] for row in training.values())
    if smallest <= 0:
        return dict(summary, outcome="abstained", reason="Nonpositive lower diffraction-spacing bound"), proposals, references
    for name, entry in entries.items():
        identifier("slab1_" + identifier(name))
        row = records[name] = dict(prior=entry, prior_sha256=sha256_json(entry))
        try:
            atoms, lengths, transform, bound = prototype(entry, excluded_dois)
            coefficients, planes = reflection_lines(atoms, transform, smallest, bound)
        except Blocked as exc:
            row.update(outcome="abstained", reason=str(exc))
            continue
        if entry["role"] == "substrate":
            expected = 1 / np.sqrt(coefficients @ (lengths**-2))
            for key, measured in diffraction.items():
                matching = (np.abs(expected - measured["value"]) <= 2 * measured["uncertainty"] + bound * expected)
                if np.any(matching):
                    substrate.setdefault(key, {})[name] = planes[matching].tolist()
            row.update(outcome="substrate_mask", reason="Potential overlap only; no exclusive attribution")
        else:
            if Formula(entry["formula"]).reduce()[0].count() not in formulas:
                row.update(outcome="rejected_in_scope", reason="Composition differs from the declared sample formula prior")
                continue
            prototypes[name] = atoms, lengths, transform, bound, coefficients, planes
    if any(entry["role"] == "substrate" and records[name]["outcome"] != "substrate_mask"
           for name, entry in entries.items() if entry.get("role") == "substrate"):
        return dict(summary, outcome="abstained", reason="A declared substrate contribution could not be screened"), proposals, references

    usable = {key: row for key, row in training.items() if key not in substrate}
    for name, (atoms, lengths, transform, bound, coefficients, planes) in prototypes.items():
        cell, indexed, reason = index_prototype(usable, lengths, coefficients, planes, bound)
        row, entry = records[name], entries[name]
        if reason:
            row.update(outcome="rejected_in_scope", reason=reason, measured_keys=list(usable))
            continue
        row.update(outcome="indexed_hypothesis", cell_A=(transform @ cell).tolist(),
                   allowed_relative_cell_change=bound, indexed=indexed,
                   unmatched=[key for key in diffraction if key not in indexed],
                   lattice_uncertainty="conditional indexing; angle and wavelength calibration may be shared")
        atoms.set_cell(np.diag(transform @ cell), scale_atoms=True)
        assess_fitted_peaks(name, row, atoms, transform, diffraction, cell, attribution)
        stream = StringIO()
        write(stream, atoms, format="vasp", direct=True)
        raw = stream.getvalue().encode("utf-8")
        stage = out / "prototype-seeds"
        stage.mkdir(exist_ok=True)
        path = stage / (name + ".vasp")
        with path.open("xb") as output:
            output.write(raw)
        source = entry["source"]
        references[name] = dict(artifact=dict(path=path.relative_to(out).as_posix(), sha256=sha256_bytes(raw)),
                                format="vasp", origin="https://doi.org/" + source["doi"],
                                review="Symmetry-expanded prior; cell fitted to observed peak centers")
        checks = [dict(constraint=key, hkl=hkl, model_sigma=0) for key, hkl in indexed.items()]
        proposal = dict(id="bulk_" + name, hypothesis="Ordered bulk " + name,
                        assumptions=["Ordered occupied sites from independent prototype prior",
                                     "Orientation and phase fractions are unresolved"],
                        recipe=dict(kind="reference", reference=name, pbc=[True, True, True]),
                        checks=checks, adsorption=None)
        proposals.append(proposal)
        species = list(dict.fromkeys(atoms.get_chemical_symbols()))
        for i, surface in enumerate(entry["surfaces"], 1):
            proposals.append(dict(proposal, id=f"slab{i}_{name}", hypothesis="Exploratory truncation of " + name,
                                  recipe=dict(kind="slab", reference=name, miller=surface["miller"], cut=0,
                                              family=None, pair=[species[0], species[-1]], removals=[]),
                                  assumptions=[*proposal["assumptions"],
                                               "Facet prior https://doi.org/" + surface["source"]["doi"] + " " + surface["source"]["locator"],
                                               "Bragg comparison concerns parent bulk; surface and termination remain unverified"]))
    return dict(summary, outcome="proposals_generated" if proposals else "abstained"), proposals, references
