"""Reproduce the two separate conditional experiments without assigning missing physical inputs."""

import argparse
import csv
import hashlib
import json
import math
import platform
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import scipy
from scipy.integrate import solve_ivp
from scipy.constants import physical_constants

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--out", type=Path, required=True)
out = parser.parse_args().out
out.mkdir(exist_ok=True, parents=True)
model = json.loads((ROOT / "model-input.json").read_bytes())
thermal_eV = physical_constants["Boltzmann constant in eV/K"][0] * model["temperature_K"]

profile = json.loads((ROOT.parent / "director" / "yin_profile.json").read_bytes())
assert model["yin"]["source_sha256"] == profile["source_sha256"]
for edge, check in zip(model["yin"]["edges"], profile["derived_edges"], strict=True):
    name, reactant, product, ts, energy = edge
    assert name == check["pathway"] and ts == check["transition"]
    assert energy == profile["published_relative_TS_eV"][ts]
    assert model["yin"]["state_eV"][reactant] == profile["published_relative_states_eV"][check["initial"]]
    assert model["yin"]["state_eV"][product] == profile["published_relative_states_eV"][check["final"]]


def write_table(name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def yin_rates(shift_edge=None, shift=0.0):
    source = model["yin"]
    states = list(source["state_eV"])
    rates = {}
    generator = np.zeros((len(states), len(states)))
    for edge, lhs, rhs, _, ts in source["edges"]:
        saddle = ts + (shift if edge == shift_edge else 0.0)
        i, j = states.index(lhs), states.index(rhs)
        f, r = [math.exp((1.28 - (saddle - source["state_eV"][s])) / thermal_eV) for s in (lhs, rhs)]
        rates[edge] = (i, j, f, r)
        generator[j, i] += f
        generator[i, i] -= f
        generator[i, j] += r
        generator[j, j] -= r
        assert math.isclose(f / r, math.exp((source["state_eV"][lhs] - source["state_eV"][rhs]) / thermal_eV), rel_tol=1e-12)
    return rates, generator


def first_cleavage(rates):
    # Each return to CO renews the competition. For HCO/COH, cleavage must beat return.
    effective = {"A": rates["A"][2]}
    for branch in ["B", "C"]:
        first, second = rates[branch + "1"], rates[branch + "2"]
        effective[branch] = first[2] * second[2] / (first[3] + second[2])
    return {k: v / sum(effective.values()) for k, v in effective.items()}


def yin():
    rates, gen = yin_rates()
    chances = first_cleavage(rates)
    times = np.r_[0.0, np.geomspace(1e-9, 400, 150)]
    start = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    solution = solve_ivp(lambda _, p: gen @ p, [0.0, times[-1]], start, method="Radau", jac=gen, t_eval=times, rtol=2e-10, atol=1e-22)
    assert solution.success, solution.message
    p = solution.y
    residual = float(np.max(np.abs(p.sum(axis=0) - 1)))
    assert residual < 2e-8 and np.min(p) > -1e-12
    # State order CO+4H, C+O+4H, HCO+3H, CH+O+3H, COH+3H, C+OH+3H
    species = np.array(
        [
            [1, 0, 0, 0, 0, 0, 0, 4],
            [0, 1, 1, 0, 0, 0, 0, 4],
            [0, 0, 0, 1, 0, 0, 0, 3],
            [0, 0, 1, 0, 0, 1, 0, 3],
            [0, 0, 0, 0, 1, 0, 0, 3],
            [0, 1, 0, 0, 0, 0, 1, 3],
        ]
    )
    labels = ["CO", "C", "O", "HCO", "COH", "CH", "OH", "H"]
    composition = np.array([[1, 1, 0], [1, 0, 0], [0, 1, 0], [1, 1, 1], [1, 1, 1], [1, 0, 1], [0, 1, 1], [0, 0, 1]])
    np.testing.assert_array_equal(species @ composition, np.tile([1, 1, 4], (6, 1)))
    concentrations = species.T @ p
    vacancies = 16 - concentrations.sum(axis=0)
    rows = []
    for fraction in model["eligible_tile_fractions"]:
        density = fraction / 16
        for n, u in enumerate(times):
            row = {"u_dimensionless": u, "tile_fraction": fraction}
            row.update({f"theta_{sid}": density * concentrations[i, n] for i, sid in enumerate(labels)})
            row["theta_effective_vacancy"] = 1 - fraction + density * vacancies[n]
            for key, (i, j, f, r) in rates.items():
                row[f"J_{key}_forward_per_cell_per_u"] = density * p[i, n] * f
                row[f"J_{key}_reverse_per_cell_per_u"] = density * p[j, n] * r
            row["J_cleavage_net_per_cell_per_u"] = sum(
                row[f"J_{k}_forward_per_cell_per_u"] - row[f"J_{k}_reverse_per_cell_per_u"] for k in ("A", "B2", "C2")
            )
            rows.append(row)
    write_table("yin-reversible.csv", rows)
    scenarios = []
    for edge in rates:
        for delta in model["yin"]["sensitivity_TS_shift_eV"]:
            probs = first_cleavage(yin_rates(edge, delta)[0])
            scenarios.append({"shifted_TS": edge, "shift_eV": delta, **probs})
    write_table("yin-first-cleavage-sensitivity.csv", scenarios)
    # Speed up both directions of both HCO edges. Ratios and hence stationary populations are unchanged.
    multipliers = []
    for factor in model["yin"]["HCO_prefactor_pair_multipliers"]:
        changed = rates.copy()
        for key in ["B1", "B2"]:
            i, j, forward, reverse = rates[key]
            changed[key] = (i, j, factor * forward, factor * reverse)
        multipliers.append({"relative_HCO_prefactor": factor, **first_cleavage(changed)})
    write_table("yin-prefactor-sensitivity.csv", multipliers)
    return chances, residual, rows, scenarios


def gong_population(t):
    # Exact Bateman solution for the consecutive forward steps with unequal rates.
    k1, k2, k3 = model["gong"]["forward_s_inv"]
    a, b, c = (np.exp(-k * t) for k in (k1, k2, k3))
    p0 = a
    p1 = k1 * (a - b) / (k2 - k1)
    p2 = k1 * k2 / (k2 - k1) * ((a - c) / (k3 - k1) - (b - c) / (k3 - k2))
    p3 = 1 - (p0 + p1 + p2)
    p = np.array([p0, p1, p2, p3])
    assert p.min() > -2e-15
    p[p < 0] = 0  # suppress sub-ulp cancellation of zero at very early times
    return p


def gong():
    data = model["gong"]
    times = np.unique(np.r_[0.0, np.geomspace(1e-10, 1, 150), data["window_s"]])
    p = gong_population(times)
    k1, k2, k3 = data["forward_s_inv"]
    rows = []
    for fraction in model["eligible_tile_fractions"]:
        density = fraction / 16
        for n, t in enumerate(times):
            co, hco, ch, carbon = p[:, n]
            oxygen = ch + carbon
            h_atom = 2 * co + hco + ch + 2 * carbon
            assert np.allclose([co + hco + ch + carbon, co + hco + oxygen, h_atom + hco + ch], [1, 1, 2], rtol=0, atol=2e-14)
            slots = co + hco + ch + carbon + oxygen + h_atom
            rows.append(
                {
                    "t_s": t,
                    "tile_fraction": fraction,
                    "theta_CO": density * co,
                    "theta_H": density * h_atom,
                    "theta_HCO": density * hco,
                    "theta_CH": density * ch,
                    "theta_C": density * carbon,
                    "theta_O": density * oxygen,
                    "theta_effective_vacancy": 1 - density * slots,
                    "J_B1_forward_per_cell_s": density * k1 * co,
                    "J_B2_forward_per_cell_s": density * k2 * hco,
                    "J_dehydrogenation_forward_per_cell_s": density * k3 * ch,
                }
            )
    write_table("gong-forward.csv", rows)
    # Exact independent per-domain event times, sampled from the same forward chain.
    # This is an independent stochastic reference; there is no Fe lattice in this sampler.
    seeds = np.random.SeedSequence(data["trajectory_seed_root"]).spawn(len(data["domain_counts"]) * data["seeds_per_size"])
    samples = []
    windows = np.array(data["window_s"])
    reference = gong_population(windows)
    for idx, size in enumerate(data["domain_counts"]):
        for repeat in range(data["seeds_per_size"]):
            seed = int(seeds[idx * data["seeds_per_size"] + repeat].generate_state(1)[0])
            rng = np.random.default_rng(seed)
            event_times = np.cumsum(rng.exponential(scale=np.reciprocal(data["forward_s_inv"]), size=(size, 3)), axis=1)
            for i, t in enumerate(windows):
                n1, n2, n3 = (event_times <= t).sum(axis=0)
                assert size >= n1 >= n2 >= n3
                samples.append(
                    {
                        "domains": size,
                        "seed": seed,
                        "time_s": t,
                        "HCO_formed": n1,
                        "O_formed": n2,
                        "C_formed": n3,
                        "O_fraction": n2 / size,
                        "C_fraction": n3 / size,
                        "expected_O_fraction": sum(reference[2:, i]),
                        "expected_C_fraction": reference[3, i],
                    }
                )
    write_table("gong-independent-samples.csv", samples)
    metrics = []
    for size in data["domain_counts"]:
        for t in windows:
            group = [r for r in samples if r["domains"] == size and r["time_s"] == t]
            freq = np.array([r["O_fraction"] for r in group])
            true = group[0]["expected_O_fraction"]
            se = math.sqrt(true * (1 - true) / (size * len(group)))
            metrics.append(
                {
                    "domains": size,
                    "independent_seeds": len(group),
                    "window_s": t,
                    "mean_O_fraction": np.mean(freq),
                    "sample_SD_between_seeds": np.std(freq, ddof=1),
                    "exact_O_fraction": true,
                    "theory_SE_of_mean": se,
                    "deviation_in_SE": (np.mean(freq) - true) / se,
                }
            )
    write_table("gong-size-window.csv", metrics)
    return rows, metrics


chances, residual, yin_rows, perturbed = yin()
gong_rows, sampling = gong()
fig, ax = plt.subplots(2, 2, figsize=(10, 7), constrained_layout=True)
for ix, (rows, xlabel, xkey) in enumerate([(yin_rows, "Scaled time u", "u_dimensionless"), (gong_rows, "Time (s)", "t_s")]):
    selected = [r for r in rows if r["tile_fraction"] == 1.0 and r[xkey] > 0]
    x = [r[xkey] for r in selected]
    for species, color in [("C", "#225ea8"), ("O", "#d95f0e"), ("CO", "#4d9221")]:
        ax[0, ix].semilogx(x, [r["theta_" + species] for r in selected], label=species + "*", color=color)
    flux = (
        ["J_A_forward_per_cell_per_u", "J_B2_forward_per_cell_per_u", "J_C2_forward_per_cell_per_u"]
        if ix == 0
        else ["J_B1_forward_per_cell_s", "J_B2_forward_per_cell_s"]
    )
    for label, key in zip((["A", "B cleavage", "C cleavage"] if ix == 0 else ["HCO formation", "B cleavage"]), flux, strict=True):
        ax[1, ix].loglog(x, [max(r[key], np.finfo(float).tiny) for r in selected], label=label)
    for panel in ax[:, ix]:
        panel.set_xlabel(xlabel)
        panel.grid(alpha=0.15)
        panel.legend(fontsize=8)
    ax[0, ix].set_ylabel("Adsorbates per (1x1) cell")
    ax[1, ix].set_ylabel("Forward events per cell per " + ("u" if ix == 0 else "s"))
ax[0, 0].set_title("Yin | reversible A/B/C | 1 CO + 4 H")
ax[0, 1].set_title("Gong | forward HCO chain | 1 CO + 2 H")
ax[1, 0].set_ylim(1e-32, 1)
ax[1, 1].set_ylim(1e-4, 1)
fig.savefig(out / "transient.png", dpi=175)
plt.close(fig)
summary = {
    "temperature_K": model["temperature_K"],
    "yin_first_cleavage": chances,
    "relative_HCO_prefactor_at_equal_A_B_first_cleavage": chances["A"] / chances["B"],
    "yin_max_abs_probability_residual": residual,
    "yin_direct_range_single_TS_changes": [min(r["A"] for r in perturbed), max(r["A"] for r in perturbed)],
    "gong_sample_max_abs_deviation_SE": max(abs(r["deviation_in_SE"]) for r in sampling),
    "gong_selected": [r for r in gong_rows if r["tile_fraction"] == 1.0 and r["t_s"] in model["gong"]["window_s"]],
    "scope": "Independent-complex reference models; elapsed physical seconds apply to Gong forward path only. No native outputs.",
    "python": platform.python_version(),
    "numpy": np.__version__,
    "scipy": scipy.__version__,
    "matplotlib": matplotlib.__version__,
    "seed_generator": "NumPy SeedSequence spawn and PCG64",
    "model_sha256": hashlib.sha256((ROOT / "model-input.json").read_bytes()).hexdigest(),
}
(out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
print(
    json.dumps(
        {
            k: summary[k]
            for k in (
                "yin_first_cleavage",
                "yin_max_abs_probability_residual",
                "yin_direct_range_single_TS_changes",
                "gong_sample_max_abs_deviation_SE",
            )
        },
        indent=2,
    )
)
