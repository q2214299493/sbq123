"""Coordinate-only orthographic views using ASE element colors and a shared camera."""

from itertools import product

import numpy as np
from ase.data import chemical_symbols
from ase.data.colors import jmol_colors
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D

from .configuration_geometry import axes, centered

VIEWS = ("global_top", "global_side", "local_top", "local_side", "local_3d", "comparison")


def camera(frame, view):
    x, y, z = frame
    if view.endswith("top"):
        return np.array([x, y, z])
    if view.endswith("side"):
        return np.array([x, z, -y])
    horizontal = (y - x) / np.sqrt(2)
    depth = (x + y + z) / np.sqrt(3)
    return np.array([horizontal, np.cross(depth, horizontal), depth])


ZERO = (0, 0, 0)


def view_instances(atoms, origin, radius, selected, local):
    """Map (one-based source atom, lattice translation) to Cartesian display coordinates."""
    if not local:
        return {(i, ZERO): pos for i, pos in enumerate(atoms.positions, 1)}
    delta = atoms.positions - origin
    reciprocal = atoms.cell.reciprocal()
    fractional = delta @ reciprocal.T
    bounds = radius * reciprocal.lengths()
    nearest = centered(atoms, origin)
    points = {}
    for i, pos in enumerate(delta, 1):
        # A sphere projects to +/- radius * |reciprocal axis| in fractional coordinates.
        lo = np.ceil(-fractional[i - 1] - bounds - 1e-10).astype(int)
        hi = np.floor(-fractional[i - 1] + bounds + 1e-10).astype(int)
        ranges = [range(low, high + 1) if periodic else (0,) for low, high, periodic in zip(lo, hi, atoms.pbc, strict=True)]
        for image in product(*ranges):
            point = pos + image @ atoms.cell
            if np.linalg.norm(point) <= radius + 1e-10:
                points[i, image] = point
        if i in selected and np.linalg.norm(nearest[i - 1]) > radius + 1e-10:
            shift = tuple(np.rint((nearest[i - 1] - pos) @ reciprocal.T).astype(int))
            points[i, shift] = nearest[i - 1]
    return points


def contact_instances(points, coordination):
    """Yield only pairs with both endpoints present, respecting the original ASE offset."""
    neighbors = {}
    for edge in coordination:
        a, b = edge["atoms"]
        neighbors.setdefault(a, []).append((b, edge["image"]))
    for start in points:
        atom, shift = start
        for other, offset in neighbors.get(atom, ()):
            end = (other, tuple(s + t for s, t in zip(shift, offset, strict=True)))
            if end in points:
                yield start, end


def draw_instances(panel, atoms, points, rotation, support, ads, coordination):
    proj = {key: pos @ rotation.T for key, pos in points.items()}
    segments = [[proj[a][:2], proj[b][:2]] for a, b in contact_instances(points, coordination)]
    panel.add_collection(LineCollection(segments, linewidths=0.85, colors="#93a1a9", zorder=1))
    for (i, shift), projected in sorted(proj.items(), key=lambda item: item[1][2]):
        copy = shift != ZERO
        highlight = i in support or i in ads
        border = "#035eb5" if i in support else ("#a31c78" if i in ads else "#434d53")
        panel.scatter(
            *projected[:2],
            s=95 if highlight else 64,
            c=[jmol_colors[min(atoms.numbers[i - 1], len(jmol_colors) - 1)]],
            marker="D" if copy else "o",
            edgecolors=border,
            linewidths=2.2 if highlight else 0.6,
            zorder=2,
        )
        if highlight:
            suffix = "[" + ",".join(map(str, shift)) + "]" if copy else ""
            panel.annotate(
                f"{atoms[i - 1].symbol}{i}{suffix}",
                projected[:2],
                xytext=(5, 5),
                textcoords="offset points",
                fontsize=8,
                zorder=4,
                bbox=dict(facecolor="white", alpha=0.75, edgecolor="none", pad=0.4),
            )
    return [xy[:2] for xy in proj.values()]


def label_panel(panel, row, geometry, view):
    title = row["id"].replace("_", " ")
    status = "support schematic · no adsorbate" if row["representation"] == "schematic" else "coordinate structure"
    if row.get("fixture"):
        status = "transfer fixture · " + status
    if view == "comparison":
        title += "  ·  " + row["disposition"].replace("_", " ")
    periodic = "".join(axis for axis, flag in zip("abc", row["pbc"], strict=True) if flag) or "none"
    panel.set_title(f"{title}\n{status} · PBC {periodic}", fontsize=9)
    labels = [f"{a['atoms'][0]}–{a['atoms'][1]}  {a['distance_A']:.2f} Å" for a in geometry["support_distances"][:2]]
    labels += [f"∠{'–'.join(map(str, a['atoms']))}  {a['degrees']:.1f}°" for a in geometry["angles"][:2] if a["degrees"] is not None]
    panel.set_xlabel("   ".join(labels) or "projected distance (Å)", fontsize=8)
    panel.tick_params(labelsize=7)
    panel.set_aspect("equal")


def plot_views(items, views, radius, output):
    frame = axes(items[0][0])
    written = {}
    corners = np.array(list(product((0, 1), repeat=3)))
    for view in views:
        local = view.startswith("local") or view == "comparison"
        rotation = camera(frame, view)
        fig = Figure(figsize=(4.35 * len(items), 5.25), dpi=140)
        FigureCanvasAgg(fig)
        grid = fig.subplots(1, len(items), squeeze=False)[0]
        limits = []
        for panel, (atoms, row, geometry) in zip(grid, items, strict=True):
            origin = np.array(geometry["center_A"])
            support = set(geometry["support"])
            ads = set(geometry["adsorbate"])
            points = view_instances(atoms, origin, radius, support | ads, local)
            limits.extend(draw_instances(panel, atoms, points, rotation, support, ads, geometry["coordination"]))
            if not local:
                coord = corners @ atoms.cell @ rotation.T
                if atoms.cell.rank:
                    limits.extend(coord[:, :2])
                    for i in range(8):
                        for bit in (1, 2, 4):
                            j = i ^ bit
                            if i < j:
                                panel.plot(*coord[[i, j], :2].T, color="#929ca5", lw=0.7, ls="--", zorder=0)
            if local and row["representation"] == "schematic":
                panel.scatter(0, 0, marker="+", c="#152830", s=85, zorder=5)
            label_panel(panel, row, geometry, view)
        lim = np.array(limits)
        if local:
            half = max(radius, float(np.max(np.abs(lim))) + 0.4 if len(lim) else radius)
            middle = np.zeros(2)
        else:
            middle = (lim.min(axis=0) + lim.max(axis=0)) / 2
            half = max(1, float(np.ptp(lim, axis=0).max() / 2) + 1)
        for panel in grid:
            panel.set_xlim(middle[0] - half, middle[0] + half)
            panel.set_ylim(middle[1] - half, middle[1] + half)
        fig.suptitle(view.replace("_", " ").title() + "  ·  Å", x=0.05, ha="left", fontweight="bold")
        handles = [
            Line2D([], [], marker="o", ls="", mfc="white", mec=c, mew=2, label=label)
            for c, label in [("#035eb5", "support"), ("#a31c78", "adsorbate")]
        ]
        if local:
            handles.append(Line2D([], [], marker="D", ls="", mfc="white", mec="#444", label="periodic copy"))
        elements = sorted({int(z) for atoms, _, _ in items for z in atoms.numbers})
        handles.extend(
            Line2D([], [], marker="o", ls="", mfc=jmol_colors[min(z, len(jmol_colors) - 1)], mec="#444", label=chemical_symbols[z])
            for z in elements
        )
        fig.legend(handles=handles, loc="lower center", ncol=min(8, len(handles)), frameon=False, fontsize=8)
        fig.subplots_adjust(left=0.10 / len(items), right=1 - 0.04 / len(items), bottom=0.21, top=0.80, wspace=0.21)
        fig.savefig(output / (view + ".png"))
        written[view] = dict(
            file=view + ".png",
            camera_rows=rotation.tolist(),
            center_xy_A=middle.tolist(),
            half_width_A=half,
            panels=[row["id"] for _, row, _ in items],
        )
    return written
