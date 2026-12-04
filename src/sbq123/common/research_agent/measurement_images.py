"""Calibrated raster measurements with ROI and acquisition-specific limits."""
from io import BytesIO, StringIO
import re

import numpy as np

from .contracts import Blocked, fields


PIXEL_EDGE_TOLERANCE = 1e-7


def number(value, lower, upper):
    if type(value) not in (int, float) or not lower < value <= upper:
        raise ValueError(f"Expected a finite number in ({lower}, {upper}]")
    return value


def crop(image, box):
    if (not isinstance(box, list) or len(box) != 4 or any(type(x) is not int for x in box)
            or not (0 <= box[0] < box[2] <= image.shape[1] and 0 <= box[1] < box[3] <= image.shape[0])):
        raise ValueError("ROI is outside the original array")
    x0, y0, x1, y1 = box
    return image[y0:y1, x0:x1]


def gray_image(raw, color=False):
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "TIFF")) as image:
            if image.width * image.height > 16_000_000 or getattr(image, "n_frames", 1) != 1:
                raise Blocked("Expected one image with no more than 16 million pixels")
            if color:
                return np.array(image.convert("RGB"), dtype=np.float32)
            if image.mode in ("L", "I", "F", "I;16", "I;16B", "I;16L"):
                values = np.array(image, dtype=np.float32)
            else:
                values = np.array(image.convert("RGB"), dtype=np.float32).mean(axis=2)
            if not np.isfinite(values).all():
                raise ValueError("Image contains non-finite intensities")
            return values
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("Unsupported or unsafe microscopy image") from exc


def pixel_calibration(scale, image):
    fields(scale, "bar_roi", "length_nm", "length_sigma_nm", "threshold", "endpoint_sigma_px")
    patch = crop(image, scale["bar_roi"])
    threshold = number(scale["threshold"], -1e-30, 1e9)
    length = number(scale["length_nm"], 0, 1e9)
    length_sigma = number(scale["length_sigma_nm"], -1e-30, length)
    endpoint_sigma = number(scale["endpoint_sigma_px"], 0, 1e3)
    width, y, x = 0, 0, 0
    for row_id, row in enumerate(patch):
        eligible = np.flatnonzero(row >= threshold)
        runs = np.split(eligible, np.flatnonzero(np.diff(eligible) > 1) + 1)
        run = max(runs, key=len)
        if len(run) > width:
            width, y, x = len(run), row_id, int(run[0])
    if width < 8 or width <= 2 * endpoint_sigma or width == patch.shape[1] or x == 0 or x + width == patch.shape[1]:
        raise Blocked("Scale bar unresolved or touches its ROI boundary")
    factor = length / width
    return dict(nm_per_px=factor, uncertainty_nm_per_px=float(factor * np.hypot(length_sigma / length, endpoint_sigma / width)),
                measured_px=width, annotated_length_nm=length, roi=scale["bar_roi"],
                endpoints_px=[[x + scale["bar_roi"][0], y + scale["bar_roi"][1]],
                              [x + width - 1 + scale["bar_roi"][0], y + scale["bar_roi"][1]]])


def calibration(settings, image):
    if isinstance(settings, dict) and "bar_roi" in settings:
        return pixel_calibration(settings, image)
    fields(settings, "nm_per_px", "uncertainty_nm_per_px", "reference")
    factor = number(settings["nm_per_px"], 0, 1e9)
    number(settings["uncertainty_nm_per_px"], 0, factor)
    from .contracts import string
    string(settings["reference"])
    return settings


FFT_CONTROLS = ("rois", "minimum_peak_to_median", "minimum_cycles", "peaks_per_roi")


def lattice(raw, p, *, pixel_only=False):
    """Measure projected periods, retaining pixel units if no physical scale is available."""
    image = gray_image(raw)
    if pixel_only:
        if p is not None and (not isinstance(p, dict) or p.keys() - set(FFT_CONTROLS)):
            raise ValueError("Pixel preview accepts only FFT analysis controls")
        ny, nx = image.shape
        width, height = min(nx, 512), min(ny, 512)
        if min(width, height) < 16:
            raise Blocked("Image is too small for a projected-period FFT")
        x, y = (nx - width) // 2, (ny - height) // 2
        p = dict(calibration=None, rois=[[x, y, x+width, y+height]], d_range_nm=[3, 80],
                 minimum_peak_to_median=20, minimum_cycles=5, peaks_per_roi=2) | (p or {})
    fields(p, "calibration", "rois", "d_range_nm", "minimum_peak_to_median", "minimum_cycles",
           *(["peaks_per_roi"] if "peaks_per_roi" in p else []))
    maximum = p.get("peaks_per_roi", 1)
    if type(maximum) is not int or not 1 <= maximum <= 4:
        raise ValueError("Specify 1–4 projected maxima per ROI")
    scale = None if pixel_only else calibration(p["calibration"], image)
    factor = 1 if pixel_only else scale["nm_per_px"]
    ticks = p["d_range_nm"]
    if not isinstance(ticks, list) or len(ticks) != 2:
        raise ValueError("Declare the two d-spacing interval endpoints")
    low = number(ticks[0], 2 * factor, 1e8)
    high = number(ticks[1], low, 1e9)
    confidence = number(p["minimum_peak_to_median"], 1, 1e10)
    cycles = number(p["minimum_cycles"], 1, 200)
    if not isinstance(p["rois"], list) or not 1 <= len(p["rois"]) <= 32:
        raise ValueError("Give 1–32 HRTEM ROIs")
    rows = []
    for box in p["rois"]:
        patch = crop(image, box)
        ny, nx = patch.shape
        if min(nx, ny) < 16 or max(nx, ny) > 1024:
            raise ValueError("HRTEM ROI dimensions must be 16–1024 pixels")
        fft_size = max(512, 2**int(np.ceil(np.log2(max(nx, ny)))))
        fx, fy = np.meshgrid(np.fft.fftfreq(fft_size), np.fft.fftfreq(fft_size))
        k = np.hypot(fx, fy)
        band = (k >= max(factor / high, cycles / min(nx, ny))) & (k <= factor / low)
        band &= (fy > 0) | ((fy == 0) & (fx > 0))
        data = (patch - patch.mean()) * np.outer(np.hanning(ny), np.hanning(nx))
        power = np.abs(np.fft.fft2(data, s=(fft_size, fft_size))) ** 2
        if not band.any() or not power[band].any():
            rows.append(dict(roi=box, status="unresolved", reason="No signal in the resolved frequency band"))
            continue
        m = np.unravel_index(np.argmax(np.where(band, power, -1)), power.shape)
        # The unmasked FFT neighbors must fall away in both dimensions, including across index zero.
        iy, ix = m
        neighbors = [power[(iy + dy) % fft_size, (ix + dx) % fft_size]
                     for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]
        if not all(power[m] > value for value in neighbors):
            rows.append(dict(roi=box, status="unresolved", reason="No strict two-dimensional FFT peak"))
            continue
        median = float(np.median(power[band]))
        ratio = float(power[m] / median) if median > 0 else None
        if ratio is None or ratio < confidence:
            rows.append(dict(roi=box, status="unresolved", reason="Insufficient FFT peak-to-background ratio"))
            continue
        selected = [m] if maximum == 1 else independent_fft_maxima(power, band, fx, fy, m, nx, ny,
                                                                  maximum, median*confidence)
        for peak in selected:
            spacing = factor / k[peak]
            sigma_scale = 0 if pixel_only else scale["uncertainty_nm_per_px"] / factor
            uncertainty = spacing * np.hypot(sigma_scale, .5 / (min(nx, ny) * k[peak]))
            units = (dict(period_px=float(spacing), uncertainty_period_px=float(uncertainty)) if pixel_only else
                     dict(d_A=float(10 * spacing), uncertainty_d_A=float(10 * uncertainty)))
            # Propagate native half-bin resolutions along both image axes.
            angular = np.rad2deg(np.hypot(fy[peak] * (.5 / nx), fx[peak] * (.5 / ny)) / k[peak]**2)
            rows.append(dict(roi=box, status="measured", **units,
                             projected_normal_deg=float(np.rad2deg(np.arctan2(fy[peak], fx[peak])) % 180),
                             uncertainty_projected_normal_deg=float(angular),
                             peak_to_median=float(power[peak] / median), frequency_cycles_per_px=float(k[peak])))
        if maximum > 1 and len(selected) < maximum:
            rows.append(dict(roi=box, status="unresolved", reason="No further independent FFT maxima above the resolution and power limits"))
    return dict(method="windowed_fft_isotropic_pixels", calibration=scale, fringes=rows,
                exposed_facet_status="unresolved_without_indexing_zone_axis_and_surface_boundary",
                scope="projected pixel periods and directions" if pixel_only else "projected fringe spacings and directions",
                **({"preview_period_range_px": [low, high], "minimum_cycles": cycles,
                    "minimum_peak_to_median": confidence,
                    "settings": {**{key: p[key] for key in FFT_CONTROLS}, "period_range_px": [low, high]}}
                   if pixel_only else {}))


def independent_fft_maxima(power, band, fx, fy, strongest, nx, ny, maximum, noise_floor):
    from scipy.ndimage import maximum_filter

    # A separable Hann window has far weaker sidelobes. The relative threshold also bounds
    # the interpretation of the faint residual from a non-periodic feature or strong fringe.
    floor = max(noise_floor, .08 * power[strongest])
    footprint = np.ones((3,3), dtype=bool)
    footprint[1,1] = False
    eligible = band & (power >= floor) & (power > maximum_filter(power, footprint=footprint, mode="wrap"))
    candidates = sorted(zip(*np.nonzero(eligible)), key=lambda ij: (-power[ij], ij))
    selected = []
    vectors = []
    for index in candidates:
        vector = np.array([nx*fx[index], ny*fy[index]])
        if any(min(np.linalg.norm(vector-ref), np.linalg.norm(vector+ref)) <= 2 for ref in vectors):
            continue
        selected.append(index)
        vectors.append(vector)
        if len(selected) == maximum:
            break
    return selected


def count_maps(raw):
    stream = BytesIO(raw)
    if stream.read(6) != b"\x93NUMPY":
        raise ValueError("Instrument EDS requires an aligned nonnegative NPY count cube")
    version = np.lib.format.read_magic(BytesIO(raw))
    stream.seek(8)
    if version not in ((1, 0), (2, 0)):
        raise ValueError("Use NPY 1.0 or 2.0")
    header = np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0
    shape, _, dtype = header(stream)
    if (len(shape) != 3 or any(x < 1 for x in shape) or np.prod(shape, dtype=object) > 4_000_000
            or dtype.kind not in "uif" or dtype.itemsize > 8 or stream.tell() + dtype.itemsize * np.prod(shape) != len(raw)):
        raise ValueError("Unbounded or malformed EDS count cube")
    cube = np.load(BytesIO(raw), allow_pickle=False)
    if not np.isfinite(cube).all() or np.any(cube < 0):
        raise ValueError("EDS count channels need finite nonnegative values")
    return cube


def display_maps(raw, panels):
    image = gray_image(raw, color=True)
    maps = []
    for panel in panels:
        fields(panel, "roi", "signal", "background")
        channels = panel["signal"] + panel["background"]
        if not channels or not panel["signal"] or not panel["background"] or any(type(k) is not int or k not in range(3) for k in channels):
            raise ValueError("Specify one or more signal and background RGB channels")
        patch = crop(image, panel["roi"])
        maps.append(np.maximum(0, patch[:, :, panel["signal"]].min(axis=2)
                               - patch[:, :, panel["background"]].max(axis=2)))
    return maps


def projected_iou(a, b, shift_limit):
    values = []
    for dx in range(-shift_limit, shift_limit + 1, max(1, shift_limit)):
        for dy in range(-shift_limit, shift_limit + 1, max(1, shift_limit)):
            h, w = a.shape
            if abs(dx) >= w or abs(dy) >= h:
                continue
            aa = a[max(0, dy):min(h, h+dy), max(0, dx):min(w, w+dx)]
            bb = b[max(0, -dy):min(h, h-dy), max(0, -dx):min(w, w-dx)]
            union = np.count_nonzero(aa | bb)
            if union:
                values.append(float(np.count_nonzero(aa & bb)/union))
    nominal = float(np.count_nonzero(a & b) / np.count_nonzero(a | b))
    return dict(iou=nominal, iou_translation_sensitivity=[min(values), max(values)])



def elemental_signals(raw, representation, settings):
    panels = settings["panels"]
    if representation == "published_figure" and isinstance(panels,list) and len(panels)==len(settings["elements"]):
        return display_maps(raw,panels)
    if representation == "instrument_data" and panels is None:
        return list(count_maps(raw))
    raise ValueError("EDS representation and channel map settings differ")


def registration_frame(acquisition, raw, values, settings):
    """Native x/y pixel-center axes, with EDS channel crops in their shared map frame."""
    is_eds = acquisition["modality"] == "stem_eds"
    maps = elemental_signals(raw,acquisition["representation"],settings) if is_eds else None
    image = np.max(np.stack(maps),axis=0) if maps is not None else gray_image(raw)
    scale = values.get("calibration")
    if not scale or type(scale.get("uncertainty_nm_per_px")) not in (int,float):
        raise Blocked("Registration requires calibrated pixels with uncertainty for both acquisitions")
    if image.size > 4_000_000:
        raise Blocked("Spatial registration grid exceeds the bounded pixel count")
    return image,scale,maps


def fit_registration(matrix, points, source_shape, target_shape, residual, source_scale, target_scale):
    """Verify the submitted forward transform against native pixel centers and physical scales."""
    if not isinstance(points,list) or not 3<=len(points)<=64:
        raise Blocked("Registration requires at least three corresponding independent landmarks")
    for item in points:
        fields(item,"from_xy","to_xy")
    source,target = (np.asarray([point[key] for point in points],dtype=float) for key in ("from_xy","to_xy"))
    for xy,shape in ((source,source_shape),(target,target_shape)):
        if xy.shape!=(len(points),2) or not np.isfinite(xy).all() or np.any(xy<0) or np.any(xy>np.array(shape[::-1])-1):
            raise Blocked("Registration landmarks lie outside their declared native coordinates")
        if np.linalg.matrix_rank(xy-xy.mean(axis=0))!=2:
            raise Blocked("Registration landmarks must span both image dimensions")
    a,b = matrix[:,:2],matrix[:,2]
    observed = float(np.sqrt(np.mean(np.sum((source@a.T+b-target)**2,axis=1))))
    if observed>residual+1e-7:
        raise Blocked("Forward registration fails its declared landmark residual")
    baseline = float(np.linalg.svd(target-target.mean(axis=0),compute_uv=False)[-1]/np.sqrt(len(points)))
    if baseline<2 or residual >= .25*baseline:
        raise Blocked("Registration precision is insufficient for the landmark baseline")
    ss,ts = (scale["nm_per_px"] for scale in (source_scale,target_scale))
    sigma = sum(scale["uncertainty_nm_per_px"]/scale["nm_per_px"] for scale in (source_scale,target_scale))
    singular = np.linalg.svd(a*ts/ss,compute_uv=False)
    if np.max(np.abs(singular-1))>3*sigma+2*residual/baseline+1e-6:
        raise Blocked("Affine metric disagrees with the independent physical pixel scales")
    return dict(observed_rms_px=observed,declared_rms_px=residual,landmark_baseline_px=baseline,
                registration_fractional_bound=float(2*residual/baseline),physical_stretches=singular.tolist())


def resample_registration(image, matrix, target_shape):
    """Resample forward x/y registration to a target raster using inverse y/x sampling."""
    from scipy.ndimage import affine_transform

    a,b = matrix[:,:2],matrix[:,2]
    inv = np.linalg.inv(a)
    return affine_transform(image.astype("float32"),inv[::-1,::-1],offset=(-inv@b)[::-1],
                            output_shape=target_shape,order=1,mode="constant",cval=np.nan)


def mapped_fringe(row, matrix, shapes, source_scale, target_scale, fit):
    """Transform an FFT reciprocal vector and the ROI from the original image."""
    x0,y0,x1,y1 = row["roi"]
    corners = np.asarray([[x0,y0],[x1-1,y0],[x1-1,y1-1],[x0,y1-1]],dtype=float)
    a,b = matrix[:,:2],matrix[:,2]
    mapped = corners@a.T+b
    result = dict(roi_polygon_target_px=mapped.tolist(),
                  roi_polygon_target_nm=(mapped*target_scale["nm_per_px"]).tolist())
    residual = fit["declared_rms_px"]
    if (np.any(mapped < residual - PIXEL_EDGE_TOLERANCE)
            or np.any(mapped > np.asarray(shapes[1][::-1]) - 1 - residual + PIXEL_EDGE_TOLERANCE)):
        return result|dict(status="out_of_target_field")
    theta=np.deg2rad(row["normal_deg"])
    q=np.linalg.solve(a.T,np.array([np.cos(theta),np.sin(theta)]))
    ratio=target_scale["nm_per_px"]/source_scale["nm_per_px"]
    length=float(row["value"]*ratio/np.linalg.norm(q))
    condition=float(np.linalg.cond(a))
    metric_bound=fit["registration_fractional_bound"]
    relative_bound = (row["uncertainty"]/row["value"] +
                      source_scale["uncertainty_nm_per_px"]/source_scale["nm_per_px"] +
                      target_scale["uncertainty_nm_per_px"]/target_scale["nm_per_px"] +
                      condition*(np.deg2rad(row["uncertainty_normal_deg"])+metric_bound))
    return result|dict(status="registered", projected_center_target_px=mapped.mean(axis=0).tolist(),
                       spacing_A=length, uncertainty_A=float(length*relative_bound),
                       normal_deg=float(np.rad2deg(np.arctan2(q[1],q[0]))%180),
                       uncertainty_normal_deg=float(condition*(row["uncertainty_normal_deg"] + np.rad2deg(metric_bound))),
                       uncertainty_scope="conservative sum of native fringe, both scale terms and registration bounds")


def registered_element_support(maps, settings, projected, matrix, original_roi, residual):
    """Assess the observed channels only inside a registered fringe footprint."""
    if maps is None:
        return None
    # Use the same clipped pixel window for coordinates and channel slices.
    x0,y0 = np.maximum(0, np.floor(np.min(projected,axis=0)).astype(int))
    x1,y1 = np.minimum(maps[0].shape[::-1], np.ceil(np.max(projected,axis=0)).astype(int)+1)
    if x0 >= x1 or y0 >= y1:
        return dict(status="no_valid_overlap",elements=[])
    yy,xx=np.mgrid[y0:y1,x0:x1]
    a,b=matrix[:,:2],matrix[:,2]
    inverse=np.linalg.inv(a)
    native=(np.column_stack((xx.ravel(),yy.ravel()))-b)@inverse.T
    shrink=residual*np.linalg.norm(inverse,axis=1)
    valid=np.all((native >= np.asarray(original_roi[:2])+shrink-PIXEL_EDGE_TOLERANCE) &
                 (native <= np.asarray(original_roi[2:])-1-shrink+PIXEL_EDGE_TOLERANCE),axis=1)
    if not valid.any():
        return dict(status="no_valid_overlap",elements=[])
    fractions={}
    for name,signal in zip(settings["elements"],maps,strict=True):
        if np.ptp(signal)<=0:
            continue
        threshold=max(settings["thresholds_q95"])*np.quantile(signal,.95)
        values=signal[y0:y1,x0:x1].ravel()[valid]
        fractions[name]=float(np.mean(values>=threshold))
    return dict(status="registered_projection",elements=[e for e,v in fractions.items() if v>0],
                support_fraction=fractions, pixel_count=int(valid.sum()),
                interpretation="signal overlap within the footprint; interface binding and depth unresolved")

def elemental(raw, source, p):
    fields(p, "elements", "panels", "thresholds_q95", "registration", "registration_sigma_px",
           *(p.keys() & {"calibration"}))
    from .contracts import string

    elements = p["elements"]
    if (not isinstance(elements, list) or not 2 <= len(elements) <= 8
            or any(not isinstance(v, str) or not re.fullmatch(r"[A-Z][a-z]?", v) for v in elements)
            or len(set(elements)) != len(elements)):
        raise ValueError("Supply distinct elemental channel names")
    string(p["registration"])
    error = number(p["registration_sigma_px"], -1e-30, 128)
    maps = elemental_signals(raw,source,p)
    if len(maps) != len(elements) or len({a.shape for a in maps}) != 1 or any(min(a.shape) < 3 for a in maps):
        raise ValueError("Supply shape-matched registered EDS channels")
    if not isinstance(p["thresholds_q95"], list) or not 2 <= len(p["thresholds_q95"]) <= 8:
        raise ValueError("Supply threshold sensitivity values")
    thresholds = [number(x, 0, 1) for x in p["thresholds_q95"]]
    levels = [float(np.quantile(x, .95)) for x in maps]
    if any(level <= 0 for level in levels):
        raise Blocked("Elemental channel has an unresolved upper intensity quantile")
    masks = []
    for t in thresholds:
        binary = [x >= t * level for x, level in zip(maps, levels, strict=True)]
        overlap = []
        for i, a in enumerate(binary):
            for j, b in enumerate(binary[:i]):
                overlap.append(dict(elements=[elements[j], elements[i]], **projected_iou(a, b, int(np.ceil(error)))))
        masks.append(dict(threshold_fraction_q95=t, masks=[dict(element=name, support_fraction=float(np.mean(x)))
                          for name, x in zip(elements, binary, strict=True)], overlaps=overlap))
    uniform = [element for element, field in zip(elements, maps, strict=True) if np.ptp(field) == 0]
    scale = calibration(p["calibration"],maps[0]) if "calibration" in p else None
    return dict(method="registered_channel_relative_segmentation", shape_px=list(maps[0].shape),
                **({"calibration":scale} if scale else {}),
                thresholds=masks, registration=p["registration"], registration_sigma_px=error,
                **({"unresolved_channels": uniform} if uniform else {}),
                scope="projected display signal" if source == "published_figure" else "projected count-channel signals",
                interface_status="unresolved_in_three_dimensions")


def diameter_summary(values, uncertainty, units="nm"):
    if not len(values):
        raise Blocked("No bounded particle measurements")
    return dict(n=len(values), units=units, quantiles=np.quantile(values, [.1, .5, .9]).tolist(),
                sigma_per_object=uncertainty, scope="number-weighted projected area-equivalent diameter")


def measurement_csv(raw, header):
    with StringIO(raw.decode("utf-8-sig"), newline=None) as stream:
        first_line = stream.readline().strip()
        data = stream.read()
    if first_line and first_line != header:
        raise ValueError("Expected " + header + " CSV header")
    if not first_line or not data.strip():
        raise ValueError("CSV contains no measurement data")
    return np.loadtxt(StringIO(data), delimiter=",", ndmin=2)


def particles(raw, representation, p):
    from scipy.ndimage import label

    if representation == "reviewed_measurement":
        fields(p)
        a = measurement_csv(raw, "diameter_nm,uncertainty_nm")
        if a.shape[1] != 2 or not 1 <= len(a) <= 50_000 or not np.isfinite(a).all() or np.any(a <= 0):
            raise ValueError("Expected finite positive diameters and uncertainties")
        return dict(method="reviewed_particle_table", **diameter_summary(a[:, 0], a[:, 1].tolist()))
    fields(p, "calibration", "fields", "min_area_px", "threshold_delta")
    image = gray_image(raw)
    scale = calibration(p["calibration"], image)
    delta = number(p["threshold_delta"], 0, 1e6)
    minimum = p["min_area_px"]
    if type(minimum) is not int or minimum < 2 or not isinstance(p["fields"], list) or not 1 <= len(p["fields"]) <= 32:
        raise ValueError("Expected minimum component area and 1–32 distinct fields")
    unique_regions = set()
    scans = []
    for field in p["fields"]:
        fields(field, "roi", "cutoff", "polarity")
        patch = crop(image, field["roi"])
        region = tuple(field["roi"])
        for x0, y0, x1, y1 in unique_regions:
            if min(x1, region[2]) > max(x0, region[0]) and min(y1, region[3]) > max(y0, region[1]):
                raise ValueError("Particle fields overlap")
        unique_regions.add(region)
        cutoff = number(field["cutoff"], 0, 1e9)
        if field["polarity"] not in ("bright", "dark"):
            raise ValueError("Declare bright or dark objects")
        counts = []
        for value in (cutoff - delta, cutoff, cutoff + delta):
            components, n = label(patch >= value if field["polarity"] == "bright" else patch <= value)
            sizes = np.bincount(components.ravel(), minlength=n+1)
            excluded = np.unique(np.r_[components[0, :], components[-1, :], components[:, 0], components[:, -1], 0])
            admitted = sizes >= minimum
            admitted[excluded] = False
            if np.count_nonzero(admitted) > 10_000:
                raise Blocked("Particle components exceed the per-field reporting limit")
            measured = 2 * np.sqrt(sizes[admitted] / np.pi) * scale["nm_per_px"]
            counts.append(dict(threshold=value, diameter_nm=measured.tolist(), edge_components=len(excluded)-1))
        scans.append(dict(roi=field["roi"], sensitivity=counts))
    sizes_by_threshold = [[v for scan in scans for v in scan["sensitivity"][i]["diameter_nm"]] for i in range(3)]
    threshold_counts = [len(values) for values in sizes_by_threshold]
    threshold_medians = [float(np.median(values)) if values else None for values in sizes_by_threshold]
    sensitivity = dict(status="resolved" if all(threshold_counts) else "unresolved", counts=threshold_counts,
                       medians_nm=threshold_medians)
    values = sizes_by_threshold[1]
    if not values:
        raise Blocked("No bounded particle measurements at the nominal threshold; sensitivity unresolved")
    if len(values) > 50_000:
        raise Blocked("Particle components exceed the total reporting limit")
    uncertainty = [v * scale["uncertainty_nm_per_px"] / scale["nm_per_px"] for v in values]
    return dict(method="connected_component_area_equivalent_diameter", calibration=scale,
                fields=scans, n_fields=len(scans), threshold_sensitivity=sensitivity,
                **diameter_summary(values, uncertainty),
                uncertainty_scope="per-object calibration; segmentation sensitivity retained by threshold and field")
