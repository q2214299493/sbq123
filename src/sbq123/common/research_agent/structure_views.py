"""Coordinate-only orthographic views using ASE element colors and a shared camera."""

from itertools import product

import numpy as np
from ase.data import chemical_symbols
from ase.data.colors import jmol_colors
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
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


def plot_contacts(panel, atoms, geometry, visible, proj, rotation, local):
    for pair in geometry["coordination"]:
        a, b = (i - 1 for i in pair["atoms"])
        if a not in visible or b not in visible:
            continue
        vector = atoms.positions[b] + np.array(pair["image"]) @ atoms.cell - atoms.positions[a]
        end = proj[a] + vector @ rotation.T
        if local and not np.allclose(end, proj[b], atol=1e-5):
            continue
        panel.plot([proj[a, 0], end[0]], [proj[a, 1], end[1]], lw=0.85, color="#93a1a9", zorder=1)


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
            xyz = centered(atoms, origin) if local else atoms.positions
            proj = xyz @ rotation.T
            coord = corners @ atoms.cell @ rotation.T
            support = {i - 1 for i in geometry["support"]}
            ads = {i - 1 for i in geometry["adsorbate"]}
            visible = {i for i in range(len(atoms)) if not local or np.linalg.norm(xyz[i]) <= radius}
            if local:
                visible.update(support | ads)
            else:
                limits.extend(proj[:, :2])
                if atoms.cell.rank:
                    limits.extend(coord[:, :2])
                    for i in range(8):
                        for bit in (1, 2, 4):
                            j = i ^ bit
                            if i < j:
                                panel.plot(*coord[[i, j], :2].T, color="#929ca5", lw=0.7, ls="--", zorder=0)
            plot_contacts(panel, atoms, geometry, visible, proj, rotation, local)
            for i in sorted(visible, key=lambda k: proj[k, 2]):
                xy = proj[i, :2]
                border = "#035eb5" if i in support else ("#a31c78" if i in ads else "#434d53")
                panel.scatter(
                    *xy,
                    s=95 if i in support | ads else 64,
                    c=[jmol_colors[min(atoms.numbers[i], len(jmol_colors) - 1)]],
                    edgecolors=border,
                    linewidths=2.2 if i in support | ads else 0.6,
                    zorder=2,
                )
            for i in sorted(support | ads):
                panel.annotate(
                    f"{atoms[i].symbol}{i + 1}",
                    proj[i, :2],
                    xytext=(5, 5),
                    textcoords="offset points",
                    fontsize=8,
                    zorder=4,
                    bbox=dict(facecolor="white", alpha=0.75, edgecolor="none", pad=0.4),
                )
            if local and row["representation"] == "schematic":
                panel.scatter(0, 0, marker="+", c="#152830", s=85, zorder=5)
            label_panel(panel, row, geometry, view)
            if local:
                limits.extend(proj[sorted(visible), :2])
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
