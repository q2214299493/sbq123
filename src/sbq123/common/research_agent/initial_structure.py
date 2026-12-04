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
    if source.get("doi") is None and "bibliography" in source:
        fields(source, "doi", "locator", "bibliography")
        fields(source["bibliography"], "title", "journal", "year")
        if any(excluded_dois):
            raise Blocked("DOI-less prior cannot be cleared against publication exclusions")
        if not re.fullmatch(r"COD:[0-9]{7}", string(source["locator"])):
            raise ValueError("Bibliographic fallback requires a COD accession")
        string(source["bibliography"]["title"])
        string(source["bibliography"]["journal"])
        if type(source["bibliography"]["year"]) is not int:
            raise ValueError("Bibliographic fallback requires a publication year")
    else:
        fields(source, "doi", "locator")
        doi = string(source["doi"]).lower()
        if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            raise ValueError("Structural prior requires a bare source DOI")
        if doi in excluded_dois:
            raise Blocked("Target publication cannot supply the structural prior")
    string(source["locator"])


def prior_origin(source):
    """Describe the reviewed prior without inventing a DOI."""
    if source["doi"]:
        return "https://doi.org/" + source["doi"]
    return "https://www.crystallography.net/cod/" + source["locator"].removeprefix("COD:") + ".html"


def prototype(entry, excluded_dois):
    from .construction_geometry import expand_ordered_crystal

    optional_axes = [key for key in ("axis_convention", "beta_deg") if key in entry]
    fields(entry, "role", "source", "formula", "space_group", "setting", "cell_A", "sites",
           "relative_cell_bound", "surfaces", *optional_axes)
    prior_source(entry["source"], excluded_dois)
    if entry["role"] not in ("sample", "substrate"):
        raise ValueError("Prototype role must be sample or substrate")
    group, setting = entry["space_group"], entry["setting"]
    if type(group) is not int or not 3 <= group <= 230:
        raise Blocked("Unsupported ordered prototype crystal system")
    if type(setting) is not int or setting not in (1, 2):
        raise ValueError("Expected an explicit space-group setting")
    hex_axes = 143 <= group <= 194
    if hex_axes and (entry.get("axis_convention") != "hexagonal" or setting != 1):
        raise Blocked("Trigonal and hexagonal prototypes require setting 1 and explicit hexagonal axes")
    monoclinic = group < 16
    beta = 90
    if monoclinic:
        if entry.get("axis_convention") != "unique_b_fixed_beta" or setting != 1:
            raise Blocked("Monoclinic priors require unique b, setting 1 and explicit fixed beta")
        beta = number(entry.get("beta_deg"), 55, 125)
    elif (not hex_axes and entry.get("axis_convention", "orthogonal") != "orthogonal") or "beta_deg" in entry:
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
        entry["formula"], group, setting, [*axes.tolist(), 90, beta, 120 if hex_axes else 90], entry["sites"])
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
    beta = atoms.cell.angles()[1]
    if atoms.info.get("spacegroup").no < 16:
        h, k, ell = planes.T
        cos_beta = np.cos(np.deg2rad(beta))
        sin_sq = 1 - cos_beta**2
        metrics = np.column_stack((h*h/sin_sq, k*k, ell*ell/sin_sq, -2*h*ell*cos_beta/sin_sq))
    elif hex_axes:
        h, k, ell = planes.T
        # In conventional hexagonal axes: |g|² = 4(h²+hk+k²)/(3a²) + l²/c².
        metrics = np.column_stack((4*(h*h+h*k+k*k)/3, ell*ell))
    else:
        metrics = planes**2 @ transform
    coefficients, names = np.unique(metrics, axis=0, return_index=True)
    return coefficients, planes[names]



def line_d(coefficients, lengths):
    inv = lengths**-1
    weights = inv**2
    if coefficients.shape[-1] == 4:
        weights = np.r_[weights, inv[0]*inv[2]]
    return 1 / np.sqrt(coefficients @ weights)


def metric_rank(coefficients, lengths):
    if coefficients.shape[1] != 4:
        return np.linalg.matrix_rank(coefficients)
    a, _, c = lengths
    slopes = -2*np.diag(lengths**-3)
    slopes = np.vstack((slopes, [-1/(a*a*c), 0, -1/(a*c*c)]))
    return np.linalg.matrix_rank(coefficients @ slopes)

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
    prior_d = line_d(coefficients, lengths)
    assignments = [(i, int(matches[0])) for i,matches in enumerate(possible_lines(rows,prior_d,bound))
                   if len(matches)==1]
    frequency = Counter(j for _,j in assignments)
    pairs = [(i,j) for i,j in assignments if frequency[j]==1]
    min_lines = max(3,len(lengths)+1)
    if len(pairs)<min_lines:
        return None, {}, "Insufficient uniquely indexable diffraction lines", None
    observation, line = np.asarray(pairs).T
    design = coefficients[line]
    if metric_rank(design, lengths)!=len(lengths):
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
        return line_d(design, cell) - measured

    def residual(cell, indices, factor):
        return solve_triangular(factor,difference(cell)[indices],lower=True)

    all_rows = np.arange(len(pairs))
    limits = lengths * (1-bound), lengths * (1+bound)
    estimate = least_squares(residual,lengths,args=(all_rows,cholesky),bounds=limits,loss="soft_l1")
    inliers = np.flatnonzero(np.abs(difference(estimate.x)/sigma)<=2)
    if not estimate.success or len(inliers)<min_lines or metric_rank(design[inliers], estimate.x)!=len(lengths):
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
    expected = line_d(coefficients, fit_cell)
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



def intensity_screen(atoms, diffraction, profile, attribution, name):
    """Screen observed integrated lines with an explicit, reviewed kinematic powder model."""
    from sbq123.common.artifacts.artifact_io import require_sha256

    fields(profile, "measurement_sha256", "source", "domain", "lines", "max_reduced_chi2")
    if profile["domain"] != "isolated_integrated_kinematic_powder_corrected":
        raise Blocked("Intensity comparison requires resolved integrated random-powder lines and reviewed corrections")
    source = fields(profile["source"], "locator", "sha256", "correction_scope", "scattering_factors_scope")
    require_sha256(source["sha256"], label="intensity review source")
    for key in source.keys() - {"sha256"}:
        string(source[key])
    require_sha256(profile["measurement_sha256"], label="diffraction measurement record")
    limit = number(profile["max_reduced_chi2"], 0, 100)
    lines = profile["lines"]
    if not isinstance(lines, dict) or not 3 <= len(lines) <= 16:
        raise Blocked("Intensity screening needs 3–16 independent integrated reflection families")
    sg = atoms.info["spacegroup"]
    rotations = sg.get_rotations()
    fractional = atoms.get_scaled_positions()
    elements = np.array(atoms.get_chemical_symbols())
    calculated, used, omitted, families = [], [], {}, set()
    for key, spec in lines.items():
        fields(spec, "factor", "f0_e")
        row = diffraction.get(key)
        if not row or row.get("measurement_sha256") != profile["measurement_sha256"] or "integrated_intensity" not in row:
            raise Blocked("Intensity review does not bind the measured acquisition and integrated line: " + key)
        assignment = attribution[key]
        if assignment["possible_substrates"] or not assignment["compatible_candidates"].get(name):
            omitted[key] = "unassigned or substrate-overlapped"
            continue
        matches = np.asarray(assignment["compatible_candidates"][name], dtype=int)
        family = {tuple(h) for h in matches[0] @ rotations}
        family |= {tuple(-np.asarray(h)) for h in family}
        # Enumerate all reflections at this measured spacing, including accidentally degenerate families.
        d, uncertainty = row["value"], row["uncertainty"]
        if d <= 2*uncertainty:
            omitted[key] = "no positive lower spacing bound"
            continue
        bounds = np.floor(atoms.cell.lengths()/(d-2*uncertainty)).astype(int)
        if max(bounds) > DIFFRACTION_INDEX_LIMIT:
            omitted[key] = "reflection search exceeds bounds"
            continue
        hkls = np.array(list(product(*(range(-x,x+1) for x in bounds))), dtype=int)
        lengths = np.linalg.norm(hkls @ atoms.cell.reciprocal(), axis=1)
        near = hkls[(lengths >= 1/(d+2*uncertainty)) & (lengths <= 1/(d-2*uncertainty))]
        allowed = {tuple(h) for h in near[reflection_allowed(atoms, near)]}
        if not allowed or not allowed <= family:
            omitted[key] = "overlapping powder families"
            continue
        family_key = frozenset(family)
        if family_key in families:
            raise Blocked("Resolved intensity inputs count the same reflection family twice")
        families.add(family_key)
        f0 = spec["f0_e"]
        if not isinstance(f0, dict) or not set(elements) <= set(f0):
            raise Blocked("Missing reviewed scattering factors for candidate elements")
        f = np.array([number(f0[e], 0, 130) for e in elements])
        factor = number(spec["factor"], 0, 1e8)
        # The supplied factor covers geometric/instrument corrections, excluding powder multiplicity.
        F = np.exp(2j*np.pi*np.asarray(sorted(family)) @ fractional.T) @ f
        calculated.append(float(factor*np.sum(np.abs(F)**2)))
        used.append(key)
    if len(used) < 3:
        raise Blocked("Fewer than three isolated and correctly assigned integrated reflection families")
    measured = np.array([diffraction[k]["integrated_intensity"] for k in used])
    sigma = np.array([diffraction[k]["uncertainty_intensity"] for k in used])
    expected = np.asarray(calculated)
    weights = expected/sigma
    if not np.any(weights):
        raise Blocked("Intensity model produced no nonzero assigned reflection")
    scale = max(0, float(weights @ (measured/sigma)/(weights @ weights)))
    residual = (measured - scale*expected)/sigma
    reduced = float(residual @ residual/(len(used)-1))
    return dict(outcome="compatible" if reduced <= limit else "rejected",
                scope="kinematic integrated intensities with one scale; no site refinement or phase fractions",
                source=source, measurement_sha256=profile["measurement_sha256"],
                reflection_keys=used, omitted=omitted, scale=scale, reduced_chi2=reduced,
                residual_sigma_units=dict(zip(used,residual.tolist(),strict=True)))


def apply_intensity_screen(row, atoms, diffraction, profile, attribution, name, *, ambiguous_phases):
    if profile is None:
        return True
    if ambiguous_phases:
        row["intensity_screen"] = dict(outcome="abstained", reason="Multiphase or substrate overlap remains")
        return True
    try:
        row["intensity_screen"] = intensity_screen(atoms,diffraction,profile,attribution,name)
    except Blocked as exc:
        row["intensity_screen"] = dict(outcome="abstained",reason=str(exc))
    if row["intensity_screen"]["outcome"] != "rejected":
        return True
    row.update(outcome="rejected_in_scope", reason="Reviewed integrated intensities contradict the ordered prototype")
    return False

def screen_prototypes(entries, excluded_dois, smallest, formulas, diffraction, attribution, records, unscreened, substrate):
    from .structure_recovery import formula_counts

    prototypes = {}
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
            expected = line_d(coefficients, lengths)
            for key, measured in diffraction.items():
                matching = (np.abs(expected - measured["value"]) <= 2 * measured["uncertainty"] + bound * expected)
                if np.any(matching):
                    substrate.setdefault(key, {})[name] = planes[matching].tolist()
                    attribution[key]["possible_substrates"][name] = substrate[key][name]
            row.update(outcome="substrate_mask", reason="Potential overlap only; no exclusive attribution")
        else:
            if formula_counts(entry["formula"]) not in formulas:
                row.update(outcome="rejected_in_scope", reason="Composition differs from the declared sample formula prior")
                continue
            prototypes[name] = atoms, lengths, transform, bound, coefficients, planes
    return prototypes


def attribute_nominal_phases(entries, prototypes, diffraction, attribution, phase_overlap):
    from .structure_recovery import formula_counts

    nominal_lines, compositions = {}, {}
    for name, (_, lengths, _, bound, coefficients, planes) in prototypes.items():
        prior_d = line_d(coefficients, lengths)
        matches = dict(zip(diffraction, possible_lines(diffraction, prior_d, bound), strict=True))
        nominal_lines[name] = matches
        compositions[name] = formula_counts(entries[name]["formula"])
        for key, indices in matches.items():
            if len(indices):
                attribution[key]["possible_sample_candidates"][name] = planes[indices].tolist()
    for key, observation in attribution.items():
        names = list(observation["possible_sample_candidates"])
        if names and any(compositions[name] != compositions[names[0]] for name in names[1:]):
            phase_overlap[key] = names

    return nominal_lines


def generate(out, entries, constraints, *, sample_formula, excluded_dois=(), holdout=(), intensity_evidence=None):
    """Prepare provenance-bound construction proposals without reading any reference coordinates."""
    from ase.io import write
    from .structure_recovery import formula_counts

    if not isinstance(entries, dict) or not 1 <= len(entries) <= 5:
        raise ValueError("Supply 1–5 declared prototype priors")
    formulas = sample_formula if isinstance(sample_formula, list) else [sample_formula]
    if not 1 <= len(formulas) <= 5:
        raise ValueError("Supply 1–5 declared sample formula priors")
    formulas = [formula_counts(value) for value in formulas]
    records, references, proposals, substrate = {}, {}, [], {}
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
    prototypes = screen_prototypes(entries,excluded_dois,smallest,formulas,diffraction,attribution,records,unscreened,substrate)
    if any(entry["role"] == "substrate" and records[name]["outcome"] != "substrate_mask"
           for name, entry in entries.items() if entry.get("role") == "substrate"):
        return dict(summary, outcome="abstained", reason="A declared substrate contribution could not be screened"), proposals, references

    nominal_lines = attribute_nominal_phases(entries,prototypes,diffraction,attribution,phase_overlap)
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
        residuals = {key: float(diffraction[key]["value"] - line_d(reflections[tuple(hkl)], cell))
                     for key, hkl in indexed.items()}
        row.update(outcome="indexed_hypothesis", reflection_residual_d_A=residuals, cell_A=(transform @ cell).tolist(),
                   holdout_family_exclusions=masked,
                   cell_covariance_A2=None if cell_covariance is None else (transform@cell_covariance@transform.T).tolist(),
                   cell_covariance_scope="first-order conditional on indexing and acquisition budget",
                   allowed_relative_cell_change=bound, indexed=indexed,
                   unmatched=[key for key in diffraction if key not in indexed],
                   lattice_uncertainty="conditional indexing; angle and wavelength calibration may be shared")
        row["cell_angles_deg"] = atoms.cell.angles().tolist()
        if entry.get("axis_convention") == "unique_b_fixed_beta":
            row["angle_scope"] = "beta fixed to the independent prototype"
        atoms.set_cell([*(transform @ cell), *atoms.cell.angles()], scale_atoms=True)
        assess_fitted_peaks(name, row, atoms, transform, diffraction, cell, attribution)
        if not apply_intensity_screen(row, atoms, diffraction, intensity_evidence, attribution, name,
                                      ambiguous_phases=bool(phase_overlap or substrate)):
            continue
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
                                format="vasp", origin=prior_origin(source),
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
                                               "Facet prior " + prior_origin(surface["source"]) + " " + surface["source"]["locator"],
                                               "Bragg comparison concerns parent bulk; surface and termination remain unverified"]))
    annotate_phase_support(records, attribution, unscreened)
    summary["unexplained_peak_keys"] = [key for key, row in attribution.items()
                                       if not (row["possible_sample_candidates"] or row["compatible_candidates"]
                                               or row["possible_substrates"])]
    return dict(summary, outcome="proposals_generated" if proposals else "abstained"), proposals, references
