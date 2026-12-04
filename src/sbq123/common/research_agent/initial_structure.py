"""Seed ordered crystal hypotheses from admitted diffraction and explicit prototype priors."""
from collections import Counter
from io import StringIO
from itertools import product
import re

import numpy as np

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json
from .contracts import Blocked, fields, identifier, string
from .experimental_models import DIFFRACTION_INDEX_LIMIT, reflection_allowed, validate_geometry
from .measurement_images import number


METHOD = "bounded_ordered_prototype_indexing/2"


def prior_source(source, excluded_dois):
    fields(source, "doi", "locator")
    doi = string(source["doi"]).lower()
    if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        raise ValueError("Structural prior requires a bare source DOI")
    if doi in excluded_dois:
        raise Blocked("Target publication cannot supply the structural prior")
    string(source["locator"])


def prototype(entry, excluded_dois):
    from .construction_geometry import expand_ordered_crystal

    optional_axes = ["axis_convention"] if isinstance(entry, dict) and "axis_convention" in entry else []
    fields(entry, "role", "source", "formula", "space_group", "setting", "cell_A", "sites",
           "relative_cell_bound", "surfaces", *optional_axes)
    prior_source(entry["source"], excluded_dois)
    if entry["role"] not in ("sample", "substrate"):
        raise ValueError("Prototype role must be sample or substrate")
    group, setting = entry["space_group"], entry["setting"]
    if type(group) is not int or not 16 <= group <= 230:
        raise Blocked("Unsupported ordered prototype crystal system")
    if type(setting) is not int or setting not in (1, 2):
        raise ValueError("Expected an explicit space-group setting")
    hex_axes = 143 <= group <= 194
    if hex_axes and (entry.get("axis_convention") != "hexagonal" or setting != 1):
        raise Blocked("Trigonal and hexagonal prototypes require setting 1 and explicit hexagonal axes")
    if not hex_axes and entry.get("axis_convention", "orthogonal") != "orthogonal":
        raise ValueError("Prototype axis convention disagrees with its crystal system")
    axes = np.asarray(entry["cell_A"], dtype=float)
    if axes.shape != (3,) or not np.isfinite(axes).all() or np.any((axes < 1) | (axes > 35)):
        raise ValueError("Expected three finite cell lengths in angstroms")
    groups = ([0, 0, 0] if group >= 195 else [0, 0, 1] if group >= 75 else [0, 1, 2])
    transform = np.eye(max(groups) + 1)[groups]
    lengths = axes[np.unique(groups, return_index=True)[1]]
    if not np.allclose(transform @ lengths, axes, rtol=0, atol=1e-8):
        raise ValueError("Cell lengths disagree with the prototype symmetry")
    atoms = expand_ordered_crystal(
        entry["formula"], group, setting, [*axes.tolist(), 90, 90, 120 if hex_axes else 90], entry["sites"])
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
    hex_axes = np.isclose(atoms.cell.angles()[2], 120)
    lengths = atoms.cell.lengths()
    limits = np.floor(lengths*(1+bound)/smallest_d).astype(int)
    if max(limits) > (DIFFRACTION_INDEX_LIMIT if hex_axes else 12):
        raise Blocked("Measured reflection range exceeds the supported Miller-index domain")
    axes = [list(range(limit+1))+list(range(-1,-limit-1,-1)) for limit in limits]
    planes = np.array(list(product(*axes)),dtype=int).reshape(-1,3)[1:]
    reciprocal = np.linalg.norm(planes @ atoms.cell.reciprocal(), axis=1)
    planes = planes[reciprocal * smallest_d <= 1 + bound]
    planes = planes[reflection_allowed(atoms, planes)]
    if hex_axes:
        h, k, ell = planes.T
        # In conventional hexagonal axes: |g|² = 4(h²+hk+k²)/(3a²) + l²/c².
        metrics = np.column_stack((4*(h*h+h*k+k*k)/3, ell*ell))
    else:
        metrics = planes**2 @ transform
    coefficients, names = np.unique(metrics, axis=0, return_index=True)
    return coefficients, planes[names]


def possible_lines(rows, prior_d, bound):
    return [np.flatnonzero(np.abs(prior_d-row["value"]) <= 2*row["uncertainty"]+bound*prior_d)
            for row in rows.values()]


def measurement_covariance(rows):
    budgets = [row.get("uncertainty_budget") for row in rows]
    if not any(b is not None for b in budgets):
        return np.diag([row["uncertainty"]**2 for row in rows]), False
    if any(b is None for b in budgets):
        raise Blocked("Cannot combine partial acquisition uncertainty budgets")
    covariance = np.asarray(budgets[0]["shared_covariance"], dtype=float)
    if (len({row.get("measurement") for row in rows}) > 1
        or any(not np.array_equal(b["shared_covariance"], covariance) for b in budgets)):
        raise Blocked("Shared XRD uncertainties require one acquisition covariance")
    sensitivity = np.asarray([b["shared_sensitivity"] for b in budgets], dtype=float)
    point = np.asarray([b["independent_sigma_A"] for b in budgets], dtype=float)
    return np.diag(point**2)+sensitivity@covariance@sensitivity.T, True


def index_prototype(rows, lengths, coefficients, planes, bound):
    from scipy.linalg import solve_triangular
    from scipy.optimize import least_squares

    observed = list(rows.values())
    prior_d = 1 / np.sqrt(coefficients @ (lengths**-2))
    assignments = [(i, int(matches[0])) for i,matches in enumerate(possible_lines(rows,prior_d,bound))
                   if len(matches)==1]
    frequency = Counter(j for _,j in assignments)
    pairs = [(i,j) for i,j in assignments if frequency[j]==1]
    min_lines = max(3,len(lengths)+1)
    if len(pairs)<min_lines:
        return None, {}, "Insufficient uniquely indexable diffraction lines", None
    observation, line = np.asarray(pairs).T
    design = coefficients[line]
    if np.linalg.matrix_rank(design)!=len(lengths):
        return None, {}, "Diffraction lines do not constrain all independent cell axes", None

    chosen = [observed[i] for i in observation]
    measured = np.array([row["value"] for row in chosen])
    try:
        covariance, explicit = measurement_covariance(chosen)
        cholesky = np.linalg.cholesky(covariance)
    except (Blocked, np.linalg.LinAlgError) as error:
        return None, {}, f"Diffraction covariance unresolved: {error}", None
    sigma = np.sqrt(np.diag(covariance))

    def difference(cell):
        return 1 / np.sqrt(design @ (cell**-2)) - measured

    def residual(cell, indices, factor):
        return solve_triangular(factor,difference(cell)[indices],lower=True)

    all_rows = np.arange(len(pairs))
    limits = lengths * (1-bound), lengths * (1+bound)
    estimate = least_squares(residual,lengths,args=(all_rows,cholesky),bounds=limits,loss="soft_l1")
    inliers = np.flatnonzero(np.abs(difference(estimate.x)/sigma)<=2)
    if not estimate.success or len(inliers)<min_lines or np.linalg.matrix_rank(design[inliers])!=len(lengths):
        return None, {}, "Prototype has insufficient independent lines within measurement uncertainty", None
    cholesky = np.linalg.cholesky(covariance[np.ix_(inliers,inliers)])
    fit = least_squares(residual,estimate.x,args=(inliers,cholesky),bounds=limits)
    if not fit.success or np.any(np.abs(difference(fit.x)[inliers]/sigma[inliers])>2):
        return None, {}, "Retained reflections fail the joint cell fit", None
    keys = list(rows)
    indexed = {keys[observation[i]]:planes[line[i]].tolist() for i in inliers}
    fit_covariance = None
    if explicit and not np.any(fit.active_mask) and np.linalg.matrix_rank(fit.jac)==len(lengths):
        fit_covariance = np.linalg.inv(fit.jac.T@fit.jac)
    return fit.x,indexed,None,fit_covariance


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
    keys = list(diffraction)
    def family(key):
        row = diffraction[key]
        return row.get("measurement", key.rpartition("/")[0]), row.get("reflection_family",key)
    held_families = {family(keys[i]) for i in holdout}
    held_keys = {key for key in keys if family(key) in held_families}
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
    fitted = {tuple(hkl) for hkl in record["indexed"].values()}
    held = {key:matches for key,matches in predicted.items() if matches and attribution[key]["partition"]=="holdout"}
    record["held_out_compatible"] = [key for key,matches in held.items() if not fitted.intersection(map(tuple,matches))]
    record["held_out_overlap_with_training"] = [key for key in held if key not in record["held_out_compatible"]]


def annotate_phase_support(records, attribution, unscreened):
    for name,record in records.items():
        if record["outcome"] != "indexed_hypothesis":
            continue
        compatible = [key for key,row in attribution.items() if name in row["compatible_candidates"]]

        def exclusive(key):
            row = attribution[key]
            return (not unscreened and not row["possible_substrates"]
                    and set(row["possible_sample_candidates"]) == {name}
                    and set(row["compatible_candidates"]) == {name})

        record["phase_support"] = dict(
            unique_training=[key for key in record["indexed"] if exclusive(key)],
            unique_holdout=[key for key in record["held_out_compatible"] if exclusive(key)],
            overlapping=[key for key in compatible if (len(attribution[key]["possible_sample_candidates"]) > 1
                                                        or attribution[key]["possible_substrates"])],
            evaluation="positional support within the declared prototype catalog; no phase fractions")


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
    for row in attribution.values():
        row.update(possible_sample_candidates={}, possible_substrates={})
    phase_overlap, unscreened = {}, []
    summary = dict(method=METHOD, phase_overlap=phase_overlap, unscreened_candidates=unscreened, prototypes=records, possible_substrate_peaks=substrate,
                   peak_attribution=attribution, holdout_scope="same-scan peak split" if holdout else "none",
                   sample_formula_prior=sample_formula,
                   scope="ordered prototype indexing from peak centers; no phase fractions or texture fit")
    if len(training) < 3:
        return dict(summary, outcome="abstained", reason="At least three XRD training lines are required"), proposals, references

    smallest = min(row["value"] - 2 * row["uncertainty"] for row in diffraction.values())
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
            unscreened.append(name)
            continue
        if entry["role"] == "substrate":
            expected = 1 / np.sqrt(coefficients @ (lengths**-2))
            for key, measured in diffraction.items():
                matching = (np.abs(expected - measured["value"]) <= 2 * measured["uncertainty"] + bound * expected)
                if np.any(matching):
                    substrate.setdefault(key, {})[name] = planes[matching].tolist()
                    attribution[key]["possible_substrates"][name] = substrate[key][name]
            row.update(outcome="substrate_mask", reason="Potential overlap only; no exclusive attribution")
        else:
            if Formula(entry["formula"]).reduce()[0].count() not in formulas:
                row.update(outcome="rejected_in_scope", reason="Composition differs from the declared sample formula prior")
                continue
            prototypes[name] = atoms, lengths, transform, bound, coefficients, planes
    if any(entry["role"] == "substrate" and records[name]["outcome"] != "substrate_mask"
           for name, entry in entries.items() if entry.get("role") == "substrate"):
        return dict(summary, outcome="abstained", reason="A declared substrate contribution could not be screened"), proposals, references

    nominal_lines, compositions = {}, {}
    for name, (_, lengths, _, bound, coefficients, planes) in prototypes.items():
        prior_d = 1 / np.sqrt(coefficients @ (lengths**-2))
        matches = dict(zip(diffraction, possible_lines(diffraction, prior_d, bound), strict=True))
        nominal_lines[name] = matches
        compositions[name] = Formula(entries[name]["formula"]).reduce()[0].count()
        for key, indices in matches.items():
            if len(indices):
                attribution[key]["possible_sample_candidates"][name] = planes[indices].tolist()
    for key, observation in attribution.items():
        names = list(observation["possible_sample_candidates"])
        if names and any(compositions[name] != compositions[names[0]] for name in names[1:]):
            phase_overlap[key] = names

    usable = {key: row for key, row in training.items() if key not in substrate and key not in phase_overlap}
    for name, (atoms, lengths, transform, bound, coefficients, planes) in prototypes.items():
        # Keep same-composition alternatives as conditional hypotheses. An ambiguous
        # held line masks every nominal family it could represent in the training fit.
        matches = nominal_lines[name]
        held_lines = {int(index) for key, row in attribution.items() if row["partition"] == "holdout"
                      for index in matches[key]}
        masked = [key for key in usable if held_lines.intersection(matches[key])]
        independent = {key:row for key,row in usable.items() if key not in masked}
        cell,indexed,reason,cell_covariance = index_prototype(independent,lengths,coefficients,planes,bound)
        row, entry = records[name], entries[name]
        if reason:
            row.update(outcome="rejected_in_scope", reason=reason, measured_keys=list(independent),
                       holdout_family_exclusions=masked)
            continue
        reflections = {tuple(hkl): coeff for hkl, coeff in zip(planes, coefficients, strict=True)}
        residuals = {key: float(diffraction[key]["value"] - 1 / np.sqrt(reflections[tuple(hkl)] @ (cell**-2)))
                     for key, hkl in indexed.items()}
        row.update(outcome="indexed_hypothesis", reflection_residual_d_A=residuals, cell_A=(transform @ cell).tolist(),
                   holdout_family_exclusions=masked,
                   cell_covariance_A2=None if cell_covariance is None else (transform@cell_covariance@transform.T).tolist(),
                   cell_covariance_scope="first-order conditional on indexing and acquisition budget",
                   allowed_relative_cell_change=bound, indexed=indexed,
                   unmatched=[key for key in diffraction if key not in indexed],
                   lattice_uncertainty="conditional indexing; angle and wavelength calibration may be shared")
        atoms.set_cell([*(transform @ cell), *atoms.cell.angles()], scale_atoms=True)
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
    annotate_phase_support(records, attribution, unscreened)
    summary["unexplained_peak_keys"] = [key for key, row in attribution.items()
                                       if not (row["possible_sample_candidates"] or row["compatible_candidates"]
                                               or row["possible_substrates"])]
    return dict(summary, outcome="proposals_generated" if proposals else "abstained"), proposals, references
