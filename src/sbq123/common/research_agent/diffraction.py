"""Bounded numerical XRD analysis of instrument or digitized 2-theta profiles."""
import numpy as np

from .contracts import Blocked, fields
from .measurement_images import crop, gray_image, measurement_csv, number


def display_profile(raw, settings):
    fields(settings, "roi", "axis_ticks", "channel", "contrast_min", "minimum_coverage")
    img = gray_image(raw, color=True)
    roi = crop(img, settings["roi"])
    ticks = np.asarray(settings["axis_ticks"], dtype=float)
    if (ticks.ndim != 2 or ticks.shape[1] != 2 or len(ticks) < 3
            or not np.isfinite(ticks).all() or np.any(np.diff(ticks, axis=0) <= 0)
            or np.any(ticks[:, 0] < 0) or np.any(ticks[:, 0] >= img.shape[1])
            or np.any((ticks[:, 1] <= 0) | (ticks[:, 1] >= 180))):
        raise ValueError("Give at least three ordered in-image pixel/2-theta calibration pairs")
    slope, offset = np.polyfit(ticks[:, 0], ticks[:, 1], 1)
    residual = float(np.max(np.abs(slope * ticks[:, 0] + offset - ticks[:, 1])))
    channel = settings["channel"]
    if type(channel) is not int or not 0 <= channel <= 2:
        raise ValueError("Specify RGB channel 0, 1 or 2")
    contrast = roi[:, :, channel] - np.max(np.delete(roi, channel, axis=2), axis=2)
    mask = contrast >= number(settings["contrast_min"], 0, 255)
    present = mask.any(axis=0)
    if present.mean() < number(settings["minimum_coverage"], 0, 1) or np.count_nonzero(present) < 3:
        raise Blocked("Insufficient digitized XRD curve coverage")
    profile = np.array([len(mask) - np.flatnonzero(col).mean() if col.any() else np.nan for col in mask.T])
    pixels = np.arange(settings["roi"][0], settings["roi"][2])
    return (slope * pixels + offset, np.interp(pixels, pixels[present], profile[present]),
            dict(max_tick_residual_deg=residual, sampling_half_width_deg=float(slope / 2),
                 digitization_coverage=float(present.mean())))


def fit_peak(x, y, peak, width):
    from scipy.optimize import curve_fit

    lo, hi = peak - width, peak + width + 1
    if lo < 0 or hi > len(x):
        raise Blocked("Peak lies too close to the scan boundary")
    xx, yy = x[lo:hi] - x[peak], y[lo:hi]
    dx = np.median(np.diff(xx))

    def gaussian(t, baseline, gradient, amplitude, center, sigma):
        return baseline + gradient * t + amplitude * np.exp(-0.5 * ((t - center) / sigma) ** 2)

    try:
        params, covariance = curve_fit(
            gaussian, xx, yy, p0=[min(yy), 0, yy.max() - yy.min(), 0, dx * 1.5],
            bounds=([-np.inf, -np.inf, 0, xx[1], .25 * dx],
                    [np.inf, np.inf, np.inf, xx[-2], max(-xx[0], xx[-1])]),
            maxfev=3000,
        )
    except (RuntimeError, ValueError) as exc:
        raise Blocked("XRD fit unresolved: " + str(exc)) from exc
    if not np.isfinite(covariance[3, 3]) or covariance[3, 3] < 0:
        raise Blocked("XRD fit center uncertainty is unresolved")
    center_sigma = np.sqrt(covariance[3, 3])
    if center_sigma >= min(-xx[0], xx[-1]):
        raise Blocked("XRD fit center uncertainty exceeds its local window")
    return x[peak] + params[3], center_sigma, params[4]


def radiation_contract(settings, wavelength, wavelength_sigma):
    """Validate radiation and uncertainties for an angle axis supplied by acquisition."""
    radiation, instrument = settings.get("radiation"), settings.get("instrument")
    if radiation is None and instrument is None:
        return None, None
    fields(radiation, "mode", "components", "source")
    if not isinstance(radiation["source"], str) or not radiation["source"].strip():
        raise ValueError("Radiation source provenance is required")
    mode, components = radiation["mode"], radiation["components"]
    if mode not in ("single", "cu_ka_doublet") or not isinstance(components, list):
        raise ValueError("Use single radiation or an explicit Cu Kalpha doublet")
    expected = 1 if mode == "single" else 2
    if len(components) != expected:
        raise ValueError("Radiation component count disagrees with radiation mode")
    for component in components:
        fields(component, "label", "wavelength_A")
        number(component["wavelength_A"], 0, 100)
        if not isinstance(component["label"], str) or not component["label"].strip():
            raise ValueError("Radiation component needs a name")
    if not np.isclose(components[0]["wavelength_A"], wavelength, rtol=0, atol=1e-12):
        raise ValueError("Declared primary wavelength disagrees with wavelength_A")
    if mode == "cu_ka_doublet" and (
        [c["label"] for c in components] != ["CuKa1", "CuKa2"]
        or not 1.539 < wavelength < 1.542
        or not 1.543 < components[1]["wavelength_A"] < 1.546
    ):
        raise ValueError("Give ordered, physically applicable Cu Kalpha1 and Kalpha2 wavelengths")

    fields(instrument, "axis", "source", "geometry", "radius_mm", "shared_covariance")
    if instrument["axis"] not in ("externally_corrected", "as_measured", "unknown"):
        raise ValueError("Declare how the 2theta axis was obtained")
    if not isinstance(instrument["source"], str) or not instrument["source"].strip():
        raise ValueError("Instrument correction provenance is required")
    covariance = np.asarray(instrument["shared_covariance"], dtype=float)
    if (covariance.shape != (3, 3) or not np.isfinite(covariance).all()
        or not np.allclose(covariance, covariance.T, rtol=0, atol=1e-16)
        or np.min(np.linalg.eigvalsh(covariance)) < -1e-16
        or not np.isclose(covariance[0, 0], (wavelength_sigma / wavelength)**2, rtol=1e-6, atol=1e-18)):
        raise ValueError("Shared covariance must be symmetric PSD and agree with wavelength_sigma_A")
    if instrument["geometry"] == "bragg_brentano":
        number(instrument["radius_mm"], 0, 100000)
    elif (instrument["geometry"] != "other" or instrument["radius_mm"] is not None
          or np.any(covariance[2] != 0)):
        raise ValueError("Specimen-height uncertainty requires Bragg-Brentano geometry and radius")
    return radiation, instrument


def fit_doublet(x, y, left, right, width, ratio):
    from scipy.optimize import curve_fit

    lo, hi = left["index"] - width, right["index"] + width + 1
    xx, yy = x[lo:hi], y[lo:hi]
    origin = left["center"]
    dx = np.median(np.diff(xx))

    def profile(t, baseline, slope, a1, a2, center, sigma):
        second = np.rad2deg(2 * np.arcsin(ratio * np.sin(np.deg2rad(center / 2))))
        return (baseline + slope * (t-origin) + a1 * np.exp(-.5*((t-center)/sigma)**2)
                + a2 * np.exp(-.5*((t-second)/sigma)**2))

    baseline = float(np.min(yy))
    upper_center = min(origin+width*dx/2, np.rad2deg(2*np.arcsin(np.nextafter(1/ratio,0))))
    try:
        params, covariance = curve_fit(
            profile, xx, yy,
            p0=[baseline, 0, max(1e-12,y[left["index"]]-baseline), max(1e-12,y[right["index"]]-baseline),
                origin, min(left["width"], right["width"])],
            bounds=([-np.inf,-np.inf,0,0,origin-width*dx/2,.25*dx],
                    [np.inf,np.inf,np.inf,np.inf,upper_center,width*dx]), maxfev=3000)
    except (ValueError, RuntimeError) as exc:
        raise Blocked("Constrained doublet fit unresolved") from exc
    if not np.isfinite(covariance[4,4]) or not 0 <= covariance[4,4] < (width*dx/2)**2:
        raise Blocked("Constrained doublet center uncertainty unresolved")
    return float(params[4]), float(np.sqrt(covariance[4,4])), float(params[5])


def group_doublets(resolved, ratio, x, y, width):
    """Keep only isolated resolved pairs. Unresolved blends cannot masquerade as Kalpha1."""
    edges = []
    for i, (left, right) in enumerate(zip(resolved, resolved[1:])):
        theta = np.deg2rad(left["center"]/2)
        if ratio * np.sin(theta) >= 1:
            continue
        expected = np.rad2deg(2*np.arcsin(ratio*np.sin(theta)))
        sampling = np.median(np.diff(x[left["index"]-width:left["index"]+width+1]))
        tolerance = max(2*sampling, 3*np.hypot(left["sigma"], right["sigma"]))
        if abs(right["center"] - expected) <= tolerance and right["center"] - left["center"] > 2*max(left["width"],right["width"]):
            edges.append(i)
    paired, ambiguous = set(), set(edges)
    families, excluded = [], []
    for i in edges:
        if i-1 in ambiguous or i+1 in ambiguous:
            continue
        left, right = resolved[i:i+2]
        if (i > 0 and resolved[i-1]["index"] >= left["index"]-width
            or i+2 < len(resolved) and resolved[i+2]["index"] <= right["index"]+width):
            continue
        try:
            center, sigma, width_sigma = fit_doublet(x, y, left, right, width, ratio)
        except Blocked:
            continue
        paired.update((i,i+1))
        families.append(dict(index=left["index"], center=center, sigma=sigma, width=width_sigma,
            members=[dict(label="CuKa1", observed_two_theta_deg=float(left["center"])),
                     dict(label="CuKa2", observed_two_theta_deg=float(right["center"]))]))
    for i, row in enumerate(resolved):
        if i not in paired:
            competitors = [other for j, other in enumerate(resolved) if j != i]
            try:
                families.append(fit_overlapping_doublet(x, y, row, competitors, width, ratio))
            except Blocked as exc:
                excluded.append(dict(two_theta_deg=float(row["center"]), reason=str(exc)))
    return sorted(families, key=lambda row: row["center"]), excluded


def fit_overlapping_doublet(x, y, seed, competitors, width, ratio):
    """Fit one isolated envelope with two Bragg-linked components and a single-line control."""
    from scipy.optimize import curve_fit

    index = seed["index"]
    origin = x[index]
    dx = np.median(np.diff(x[index-width:index+width+1]))

    def secondary(primary):
        argument = ratio * np.sin(np.deg2rad(primary/2))
        return np.rad2deg(2 * np.arcsin(np.clip(argument, -1, 1)))

    separation = secondary(origin)-origin
    # A configured peak-search separation can suppress the sharper secondary
    # maximum. Test the raw profile instead of rejecting it by the seed width.
    if separation < 1.5*dx or secondary(origin) >= 179.:
        raise Blocked("Cu Kalpha blend not identifiable at the sampled separation and width")
    span = max(width, int(np.ceil(4.0*seed["width"]/dx + separation/dx)))
    if span > 180 or index-span < 0 or index+span >= len(x) or any(
            abs(other["index"]-index) <= span for other in competitors):
        raise Blocked("Cu Kalpha blend lacks an isolated fitting interval")
    t = x[index-span:index+span+1]-origin
    values = y[index-span:index+span+1]
    amplitude = float(np.ptp(values))
    baseline = float(np.min(values))

    def line(t, base, slope, amp, center, sigma):
        return base + slope*t + amp*np.exp(-.5*((t-center)/sigma)**2)

    def blend(t, base, slope, amp1, amp2, center, sigma):
        second = secondary(center+origin)-origin
        return line(t, base, slope, amp1, center, sigma) + amp2*np.exp(-.5*((t-second)/sigma)**2)

    limit = 1.5*separation
    upper_sigma = min(t[-1], -t[0])/2
    try:
        single, _ = curve_fit(line, t, values, p0=[baseline,0,amplitude,0,seed["width"]],
                              bounds=([-np.inf,-np.inf,0,-limit,.5*dx], [np.inf,np.inf,np.inf,limit,upper_sigma]),
                              maxfev=3000, x_scale="jac")
        params, covariance = curve_fit(blend, t, values, p0=[baseline,0,.7*amplitude,.35*amplitude,0,seed["width"]],
                                       bounds=([-np.inf,-np.inf,0,0,-limit,.5*dx],
                                               [np.inf,np.inf,np.inf,np.inf,limit,upper_sigma]), maxfev=3000, x_scale="jac")
    except (RuntimeError, ValueError) as exc:
        raise Blocked("Constrained Cu Kalpha blend fit is unresolved") from exc
    errors = np.sqrt(np.maximum(0, np.diag(covariance)))
    single_sse = float(np.sum((values-line(t,*single))**2))
    blend_sse = float(np.sum((values-blend(t,*params))**2))
    # Require both components and a primary center to be individually supported, with
    # strong improvement over one peak at the same sampling. No prescribed intensity ratio.
    gain_needed = max(amplitude**2 * 1e-10 * len(t), 9*blend_sse/(len(t)-6))
    if (not np.isfinite(errors).all() or errors[4] >= separation/3 or params[5] < .65*dx
            or min(params[2:4]) <= max(.025*amplitude,3*max(errors[2:4]))
            or single_sse-blend_sse <= gain_needed):
        raise Blocked("Cu Kalpha components are not distinguishable from one peak")
    center = origin+params[4]
    return dict(index=index, center=center, sigma=errors[4], width=params[5],
                members=[dict(label="CuKa1", fitted_two_theta_deg=float(center)),
                         dict(label="CuKa2", fitted_two_theta_deg=float(secondary(center)))],
                fit_diagnostics=dict(method="overlapping_bragg_linked_gaussians", single_sse=single_sse,
                                     doublet_sse=blend_sse, sampling_deg=float(dx), component_amplitudes=params[2:4].tolist()))


def spacing_uncertainty(center, independent_sigma, wavelength, instrument):
    theta = np.deg2rad(center/2)
    spacing = wavelength/(2*np.sin(theta))
    angle_derivative = -spacing/np.tan(theta)*np.pi/360
    # Shared axes are fractional wavelength scale, residual axis offset (deg),
    # and height (mm, sign defined by +2h*cos(theta)/R axis displacement).
    height = 0 if instrument["radius_mm"] is None else np.rad2deg(2*np.cos(theta)/instrument["radius_mm"])
    sensitivities = np.array([spacing,angle_derivative,angle_derivative*height])
    covariance = np.asarray(instrument["shared_covariance"])
    independent = abs(angle_derivative)*independent_sigma
    marginal = float(np.sqrt(independent**2+max(0,sensitivities@covariance@sensitivities)))
    return marginal, dict(independent_sigma_A=independent, shared_sensitivity=sensitivities.tolist(),
                          shared_covariance=covariance.tolist())


def fitted_angle_profile(raw, representation, p, *, angular_only):
    from scipy.signal import find_peaks

    display = representation == "published_figure"
    if display:
        x, y, calibration = display_profile(raw, p["curve"])
    elif representation == "instrument_data" and p["curve"] is None:
        raw_table = measurement_csv(raw, "two_theta_deg,intensity")
        if raw_table.shape[1] != 2:
            raise ValueError("Expected two XRD columns")
        x, y = raw_table.T
        calibration = {}
    else:
        raise ValueError("XRD requires calibrated instrument CSV or a registered display curve")
    if (not 9 <= len(x) <= 250_000 or not np.isfinite(x).all() or not np.isfinite(y).all()
            or np.any(np.diff(x) <= 0) or x[0] <= 0 or x[-1] >= 180):
        raise ValueError("Expected ordered finite XRD samples strictly between 0 and 180 degrees")
    if angular_only and "min_prominence" not in p:
        p["min_prominence"] = max(float(np.ptp(y)) * .02, np.finfo(float).tiny)
    window, separation, maximum = p["fit_half_window"], p["separation_samples"], p["max_peaks"]
    if (type(window) is not int or not 4 <= window <= 60 or type(separation) is not int or separation < 2 * window
            or type(maximum) is not int or not 1 <= maximum <= 40):
        raise ValueError("Choose bounded XRD fit, peak-count and nonoverlapping peak-search windows")
    detected, properties = find_peaks(y, distance=separation, prominence=number(p["min_prominence"], 0, 1e15))
    resolved, unresolved = [], []
    for idx in sorted(np.argsort(-properties["prominences"], kind="stable")[:maximum], key=lambda i: detected[i]):
        i = detected[idx]
        try:
            center, fit_sigma, width = fit_peak(x, y, i, window)
        except Blocked as exc:
            unresolved.append(dict(two_theta_deg=float(x[i]), reason=str(exc)))
            continue
        resolved.append(dict(index=i, center=center, sigma=fit_sigma, width=width))
    return x, y, calibration, resolved, unresolved


XRD_CONTROLS = ("min_prominence", "separation_samples", "fit_half_window", "max_peaks")


def xrd(raw, representation, p, *, angular_only=False):
    if angular_only:
        if p is not None and (not isinstance(p, dict) or p.keys() - {*XRD_CONTROLS, "curve"}):
            raise ValueError("Angular preview accepts only XRD analysis controls and a calibrated angle axis")
        p = dict(curve=None, fit_half_window=5, max_peaks=40) | (p or {})
        if "separation_samples" not in p:
            window = p["fit_half_window"]
            if type(window) is not int:
                raise ValueError("XRD fit_half_window must be an integer")
            p["separation_samples"] = 2 * window
        radiation = instrument = None
    else:
        optional = [key for key in ("radiation", "instrument") if isinstance(p, dict) and key in p]
        fields(p, "wavelength_A", "wavelength_sigma_A", "angle_sigma_deg", "min_prominence",
               "separation_samples", "fit_half_window", "max_peaks", "curve", *optional)
        w = number(p["wavelength_A"], 0, 100)
        w_sigma = number(p["wavelength_sigma_A"], -1e-30, w)
        angle_sigma = number(p["angle_sigma_deg"], 0, 20)
        radiation, instrument = radiation_contract(p, w, w_sigma)
    x, y, calibration, resolved, unresolved = fitted_angle_profile(raw, representation, p, angular_only=angular_only)
    window = p["fit_half_window"]
    peaks = []
    if angular_only:
        return dict(method="gaussian_linear_baseline_angular_preview",
                    peaks=[dict(two_theta_deg=row["center"], fit_sigma_deg=row["sigma"]) for row in resolved],
                    unfit_peaks=unresolved, settings=p,
                    scope="angular centers only; radiation, calibration and reflection families unresolved")
    doublet = radiation is not None and radiation["mode"] == "cu_ka_doublet"
    if doublet:
        ratio = radiation["components"][1]["wavelength_A"]/w
        resolved, excluded = group_doublets(resolved, ratio, x, y, window)
        unresolved.extend(excluded)
    for row in resolved:
        i, center, fit_sigma, width = (row[key] for key in ("index", "center", "sigma", "width"))
        bin_width = np.median(np.diff(x[i-window:i+window+1])) / 2
        # Fit scatter is combined with the declared calibration and conservative digitization contribution.
        # A displayed tick fit has a residual floor independent of the pixel sampling.
        sigma = np.sqrt(fit_sigma**2 + angle_sigma**2 + bin_width**2 + calibration.get("max_tick_residual_deg", 0)**2)
        theta = np.deg2rad(center / 2)
        spacing = w / (2 * np.sin(theta))
        spacing_sigma = spacing * np.hypot(w_sigma / w, np.deg2rad(sigma / 2) / np.tan(theta))
        if not np.isfinite([spacing, spacing_sigma]).all():
            raise Blocked("XRD uncertainty propagation produced a non-finite value")
        extra = {}
        if instrument is not None:
            spacing_sigma, budget = spacing_uncertainty(center, sigma, w, instrument)
            members = row.get("members", [dict(label=radiation["components"][0]["label"], observed_two_theta_deg=float(center))])
            extra = dict(reflection_family=f"profile_peak_{i}", components=members, uncertainty_budget=budget)
            if "fit_diagnostics" in row:
                extra["fit_diagnostics"] = row["fit_diagnostics"]
        peaks.append(dict(two_theta_deg=float(center), uncertainty_two_theta_deg=float(sigma),
                          d_A=float(spacing), uncertainty_d_A=float(spacing_sigma), gaussian_sigma_deg=float(width), **extra))
    if not peaks:
        raise Blocked("No quantitatively resolved XRD peaks in the declared domain")
    if instrument is not None:
        calibration.update(radiation=radiation, instrument=instrument, angle_axis_action="supplied coordinates used unchanged",
                           shared_covariance_axes=["fractional_wavelength_scale", "zero_deg", "specimen_height_mm"])
    return dict(method="joint_cu_ka_profile_bragg" if doublet else "gaussian_linear_baseline_bragg", peaks=peaks,
                unfit_peaks=unresolved, calibration=calibration,
                uncertainty_model=("point scatter and a shared acquisition covariance; zero and height are residual axis errors"
                    if instrument is not None else "legacy per-peak marginal uncertainty; shared acquisition covariance unavailable"),
                scope="display peak centers only" if representation == "published_figure" else "peak centers and d-spacings; phase fractions are unresolved")
