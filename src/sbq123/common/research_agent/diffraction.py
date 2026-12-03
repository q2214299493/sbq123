"""Bounded numerical XRD analysis of instrument or digitized 2-theta profiles."""
from io import StringIO

import numpy as np

from .contracts import Blocked, fields
from .measurement_images import gray_image, crop, number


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
            dict(max_tick_residual_deg=residual, sampling_half_width_deg=float(slope),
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


def xrd(raw, representation, p):
    from scipy.signal import find_peaks

    fields(p, "wavelength_A", "wavelength_sigma_A", "angle_sigma_deg", "min_prominence",
           "separation_samples", "fit_half_window", "max_peaks", "curve")
    w = number(p["wavelength_A"], 0, 100)
    w_sigma = number(p["wavelength_sigma_A"], -1e-30, w)
    angle_sigma = number(p["angle_sigma_deg"], 0, 20)
    display = representation == "published_figure"
    if display:
        x, y, calibration = display_profile(raw, p["curve"])
    elif representation == "instrument_data" and p["curve"] is None:
        raw_table = np.loadtxt(StringIO(raw.decode("utf-8-sig")), delimiter=",", skiprows=1, ndmin=2)
        if raw.decode("utf-8-sig").splitlines()[0].strip() != "two_theta_deg,intensity":
            raise ValueError("Expected two_theta_deg,intensity CSV header")
        if raw_table.shape[1] != 2:
            raise ValueError("Expected two XRD columns")
        x, y = raw_table.T
        calibration = {}
    else:
        raise ValueError("XRD requires calibrated instrument CSV or a registered display curve")
    if (not 9 <= len(x) <= 250_000 or not np.isfinite(x).all() or not np.isfinite(y).all()
            or np.any(np.diff(x) <= 0) or x[0] <= 0 or x[-1] >= 180):
        raise ValueError("Expected ordered finite XRD samples strictly between 0 and 180 degrees")
    window, separation, maximum = p["fit_half_window"], p["separation_samples"], p["max_peaks"]
    if (type(window) is not int or not 4 <= window <= 60 or type(separation) is not int or separation < 2 * window
            or type(maximum) is not int or not 1 <= maximum <= 40):
        raise ValueError("Choose bounded XRD fit, peak-count and nonoverlapping peak-search windows")
    detected, properties = find_peaks(y, distance=separation, prominence=number(p["min_prominence"], 0, 1e15))
    peaks = []
    unresolved = []
    for idx in sorted(np.argsort(-properties["prominences"], kind="stable")[:maximum], key=lambda i: detected[i]):
        i = detected[idx]
        try:
            center, fit_sigma, width = fit_peak(x, y, i, window)
        except Blocked as exc:
            unresolved.append(dict(two_theta_deg=float(x[i]), reason=str(exc)))
            continue
        bin_width = np.median(np.diff(x[i-window:i+window+1])) / 2
        # Fit scatter is combined with the declared calibration and conservative digitization contribution.
        # A displayed tick fit has a residual floor independent of the pixel sampling.
        sigma = np.sqrt(fit_sigma**2 + angle_sigma**2 + bin_width**2 + calibration.get("max_tick_residual_deg", 0)**2)
        theta = np.deg2rad(center / 2)
        spacing = w / (2 * np.sin(theta))
        spacing_sigma = spacing * np.hypot(w_sigma / w, np.deg2rad(sigma / 2) / np.tan(theta))
        if not np.isfinite([spacing, spacing_sigma]).all():
            raise Blocked("XRD uncertainty propagation produced a non-finite value")
        peaks.append(dict(two_theta_deg=float(center), uncertainty_two_theta_deg=float(sigma),
                          d_A=float(spacing), uncertainty_d_A=float(spacing_sigma), gaussian_sigma_deg=float(width)))
    if not peaks:
        raise Blocked("No quantitatively resolved XRD peaks in the declared domain")
    return dict(method="gaussian_linear_baseline_bragg", peaks=peaks, unfit_peaks=unresolved, calibration=calibration,
                uncertainty_model="fit covariance, declared calibration and sample spacing; assumes independent wavelength error",
                scope="display peak centers only" if display else "peak centers and d-spacings; phase fractions are unresolved")
