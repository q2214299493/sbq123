"""Validate raw native streams and compare same-clock patch-scale observables to linear rate equations."""

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.integrate import solve_ivp
from scipy.stats import t as student

from native_study import EXE, PROFILE, digest, save

WINDOWS = [1, 3, 10, 40, 80, 160, 240]
p = argparse.ArgumentParser(__doc__)
p.add_argument("--root", type=Path, required=True)
p.add_argument("--owner", type=Path, required=True)
p.add_argument("--out", type=Path, required=True)
args = p.parse_args()
args.out.mkdir(exist_ok=True, parents=True)
sys.path.insert(0, str(args.owner.resolve()))
from scripts.surface_kmc.trajectory_statistics import process_samples, species_samples  # noqa: E402
from scripts.thermochemistry.harmonic import KB  # noqa: E402

profile = json.loads(PROFILE.read_bytes())
states = list(profile["published_relative_states_eV"])
aliases = {s.replace("_", "plus") + "*": s for s in states}
inventory = {
    "CO_4H": {"CO": 1, "H": 4},
    "C_O_4H": {"C": 1, "O": 1, "H": 4},
    "HCO_3H": {"HCO": 1, "H": 3},
    "CH_O_3H": {"CH": 1, "O": 1, "H": 3},
    "COH_3H": {"COH": 1, "H": 3},
    "C_OH_3H": {"C": 1, "OH": 1, "H": 3},
}
edges = {}
for i, edge in enumerate(profile["derived_edges"]):
    for j, name in enumerate(["forward", "reverse"]):
        a, b = edge["initial"], edge["final"]
        if j:
            a, b = b, a
        key = f"r{2 * i + j + 1}_{name}"
        edges[key] = dict(path=edge["pathway"], direction=name, a=a, b=b, k=math.exp((1.28 - edge[name + "_eV"]) / (600 * KB)))
cleavages = {"A": ("r1_forward", "r2_reverse"), "B": ("r5_forward", "r6_reverse"), "C": ("r9_forward", "r10_reverse")}


def read_native(folder):
    plan = json.loads((folder / "plan.json").read_bytes())
    receipt = json.loads((folder / "receipt.json").read_bytes())
    assert receipt["plan_sha256"] == digest(json.dumps(plan, sort_keys=True).encode())
    assert plan["binary"]["sha256"] == digest(EXE.read_bytes())
    for name, h in receipt["files"].items():
        assert digest((folder / name).read_bytes()) == h
    assert all(receipt["files"][k] == v for k, v in plan["inputs"].items())
    general = (folder / "general_output.txt").read_text(encoding="ascii")
    assert receipt["exit_code"] == 0 and "> Normal termination <" in general
    assert "ABNORMAL TERMINATION" not in general
    assert re.search(r"ZACROS 4.0", general, re.I)
    count_final = int(re.search(r"Events occurred:\s*(\d+)", general).group(1))
    assert count_final < plan["native_max_steps"]
    codes = set(re.findall(r"Warning code (\d+)", general))
    assert "4008" in codes and codes <= ({"4008", "801002"} if plan["absorbing_first_cleavage"] else {"4008"})
    # Reuse the owning record validators one reporting instant at a time. A fixed-time grid can repeat an event index.
    sp = (folder / "specnum_output.txt").read_bytes().splitlines(keepends=True)
    pr = (folder / "procstat_output.txt").read_bytes().splitlines(keepends=True)
    assert len(sp) == 242 and len(pr) == 1 + 241 * 3
    nslots = plan["patch_count"]
    enabled = [k for k in edges if not plan["absorbing_first_cleavage"] or k not in {"r2_reverse", "r6_reverse", "r10_reverse"}]
    assert pr[0].decode().split()[1:] == enabled
    # Qualify the actual staged reduced rates and state identities, independent of their file hashes.
    mechanism = (folder / "mechanism_input.dat").read_text(encoding="ascii")
    pattern = r"^step (\S+)\nsites 1\nsite_types Patch\ninitial\n1 (\S+) 1\nfinal\n1 (\S+) 1\npre_expon (\S+)\nactiv_eng (\S+)\nend_step$"
    found = re.findall(pattern, mechanism, flags=re.M)
    assert [r[0] for r in found] == enabled
    for key, a, b, rate, barrier in found:
        assert aliases[a] == edges[key]["a"] and aliases[b] == edges[key]["b"]
        factor = plan.get("HCO_relative_prefactor", 1) if edges[key]["path"] in ("B1", "B2") else 1
        assert math.isclose(float(rate), edges[key]["k"] * factor, rel_tol=2e-12) and float(barrier) == 0
    prior = dict.fromkeys(enabled, 0)
    previous_n = 0
    rows = []
    for i in range(241):
        (pc,) = process_samples(pr[0] + b"".join(pr[1 + 3 * i : 4 + 3 * i]))
        (sv,) = species_samples(sp[0] + sp[1 + i], aliases, 600)
        n, u, pop = sv
        assert n == pc[0] and u == pc[1] == i and previous_n <= n and u <= plan["until_reduced"]
        counter = pc[2]
        assert all(counter[k] >= prior[k] for k in enabled)
        expected = Counter({"CO_4H": nslots})
        for k, c in counter.items():
            expected[edges[k]["a"]] -= c
            expected[edges[k]["b"]] += c
        assert expected == Counter(pop) and all(x >= 0 for x in pop.values()) and sum(pop.values()) == nslots
        species = Counter()
        for state, molecules in inventory.items():
            species.update({s: v * pop[state] for s, v in molecules.items()})
        atoms = Counter()
        for s, count in species.items():
            atoms.update({e: v * count for e, v in Counter(s).items()})
        assert atoms == {"C": nslots, "O": nslots, "H": 4 * nslots}
        rows.append((u, pop, counter, species))
        previous_n, prior = n, counter
    return plan, receipt, rows


def reference(absorbing):
    # Augment the six state probabilities with integrated counters. Currents and native count differences
    # therefore have identical window/denominator semantics, even if the state changes strongly within a bin.
    matrix = np.zeros((16, 16))
    for row, (k, e) in enumerate(edges.items()):
        if absorbing and k in {"r2_reverse", "r6_reverse", "r10_reverse"}:
            continue
        a, b = states.index(e["a"]), states.index(e["b"])
        matrix[a, a] -= e["k"]
        matrix[b, a] += e["k"]
        matrix[6 + row, a] += e["k"]
    y0 = np.zeros(16)
    y0[states.index("CO_4H")] = 1
    sol = solve_ivp(lambda _, y: matrix @ y, (0, 240), y0, method="Radau", jac=matrix, t_eval=np.arange(241), rtol=1e-10, atol=1e-21)
    assert sol.success
    np.testing.assert_allclose(sol.y[:6].sum(axis=0), 1, atol=1e-9)
    return sol.y


def table(name, rows):
    with (args.out / name).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


summaries, windows, runs = [], [], []
groups = defaultdict(list)
for folder in sorted((args.root / "ensemble").iterdir()):
    if not folder.is_dir():
        continue
    plan, receipt, rows = read_native(folder)
    mode = "first" if plan["absorbing_first_cleavage"] else "reversible"
    size = plan["size"][0]
    groups[mode, size].append(rows)
    runs.append(
        {
            "run": folder.name,
            "mode": mode,
            "size": size,
            "seed": plan["seed"],
            "plan_sha256": receipt["plan_sha256"],
            "raw_folder": str(folder),
            "receipt_sha256": digest((folder / "receipt.json").read_bytes()),
            "native_steps_at_u240": sum(rows[-1][2].values()),
            "wall_s": receipt["elapsed_s"],
        }
    )
    prev = 0
    for u in WINDOWS:
        counts = rows[u][2]
        row = {"mode": mode, "size": size, "seed": plan["seed"], "u_start": prev, "u_end": u, "patches": size * size}
        row.update({s: rows[u][1][s] for s in states})
        for k in edges:
            row[k + "_events"] = counts.get(k, 0) - rows[prev][2].get(k, 0)
        windows.append(row)
        prev = u
assert len(set(row["seed"] for row in runs)) == len(runs) == 36
sensitivity = []
for folder in sorted((args.root / "sensitivity").iterdir()):
    plan, receipt, rows = read_native(folder)
    c = rows[-1][2]
    a, b, c_route = [c[k[0]] for k in cleavages.values()]
    total = a + b + c_route
    sensitivity.append(
        {
            "factor": plan["HCO_relative_prefactor"],
            "seed": plan["seed"],
            "patches": plan["patch_count"],
            "A": a,
            "B": b,
            "C": c_route,
            "censored": plan["patch_count"] - total,
            "HCO_return": c["r4_reverse"],
            "raw_folder": str(folder),
            "receipt_sha256": digest((folder / "receipt.json").read_bytes()),
        }
    )
assert len(sensitivity) == 12
assert len({r["seed"] for r in sensitivity + runs}) == 48
table("native-prefactor-seeds.csv", sensitivity)
table("seed-windows.csv", windows)
table("native-runs.csv", runs)
overview = {}
for (mode, n), series in sorted(groups.items()):
    assert len(series) == 6 and n in [8, 16, 24]
    obs = reference(mode == "first")
    prev = 0
    for u in WINDOWS:
        samples = np.array([[row[u][1][state] / (n * n) for state in states] for row in series])
        mean = samples.mean(axis=0)
        row = {"mode": mode, "size": n, "seeds": len(series), "u_start": prev, "u_end": u}
        for i, state in enumerate(states):
            row[state + "_fraction"] = mean[i]
            row[state + "_reference"] = obs[i, u]
        for s in ["C", "O", "H", "HCO", "COH"]:
            weights = np.array([inventory[state].get(s, 0) for state in states]) / 16
            x = samples @ weights
            row["theta_" + s] = x.mean()
            row["theta_" + s + "_reference"] = obs[:6, u] @ weights
            row["theta_" + s + "_SE"] = x.std(ddof=1) / math.sqrt(len(x))
        for j, (k, e) in enumerate(edges.items()):
            counts = [r[u][2].get(k, 0) - r[prev][2].get(k, 0) for r in series]
            key = f"J_{e['path']}_{e['direction']}"
            row[key] = sum(counts) / (len(series) * 16 * n * n * (u - prev))
            row[key + "_reference"] = (obs[6 + j, u] - obs[6 + j, prev]) / (16 * (u - prev))
        for direction in ["forward", "reverse"]:
            row[f"J_cleavage_{direction}"] = sum(row[f"J_{b}_{direction}"] for b in ["A", "B2", "C2"])
            row[f"J_cleavage_{direction}_reference"] = sum(row[f"J_{b}_{direction}_reference"] for b in ["A", "B2", "C2"])
        row["J_cleavage_net"] = row["J_cleavage_forward"] - row["J_cleavage_reverse"]
        row["J_cleavage_net_reference"] = row["J_cleavage_forward_reference"] - row["J_cleavage_reverse_reference"]
        summaries.append(row)
        prev = u
    if mode == "first":
        count = {label: sum(r[240][2].get(pair[0], 0) for r in series) for label, pair in cleavages.items()}
        total = sum(count.values())
        pooled = len(series) * n * n
        assert total <= pooled
        pA = count["A"] / total
        z = 1.959963984540054
        center = (pA + z * z / (2 * total)) / (1 + z * z / total)
        half = z * math.sqrt(pA * (1 - pA) / total + z * z / (4 * total * total)) / (1 + z * z / total)
        overview[str(n)] = {
            "patches": pooled,
            "censored_at_u240": pooled - total,
            "counts": count,
            "contributions_among_cleaved": {k: v / total for k, v in count.items()},
            "wilson_95_A_given_cleaved": [center - half, center + half],
            "one_sided_95_upper_C_given_zero_and_cleaved": 1 - 0.05 ** (1 / total) if count["C"] == 0 else None,
        }
table("native-ensemble.csv", summaries)
save(args.out / "first-cleavage.json", overview)
rev24 = [r for r in summaries if r["mode"] == "reversible" and r["size"] == 24]
fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), constrained_layout=True)
for s, color in [("C", "#1f78b4"), ("O", "#d95f02")]:
    x = [r["u_end"] for r in rev24]
    axes[0].errorbar(
        x,
        [r["theta_" + s] for r in rev24],
        yerr=[student.ppf(0.975, 5) * r["theta_" + s + "_SE"] for r in rev24],
        fmt="o",
        color=color,
        ms=4,
        label=s + "* native",
    )
    axes[0].plot(x, [r["theta_" + s + "_reference"] for r in rev24], color=color, ls="--", label=s + "* ODE")
axes[0].set(xscale="log", xlabel="Scaled time u", ylabel="Adsorbates per primitive cell", title="24 x 24 patches, six seeds")
for n in [8, 16, 24]:
    rows = [r for r in summaries if r["mode"] == "first" and r["size"] == n]
    axes[1].plot([r["u_end"] for r in rows], [r["C_O_4H_fraction"] for r in rows], marker=".", label=f"{n} x {n}")
rows = [r for r in summaries if r["mode"] == "first" and r["size"] == 24]
axes[1].plot([r["u_end"] for r in rows], [r["C_O_4H_reference"] for r in rows], color="black", ls="--", label="ODE")
axes[1].set(xscale="log", xlabel="Scaled time u", ylabel="First direct cleavages per initial patch", title="First-passage time and size")
for ax in axes:
    ax.legend(fontsize=8)
    ax.grid(alpha=0.2)
fig.savefig(args.out / "native-transient.png", dpi=175)
plt.close(fig)
print(json.dumps(overview, indent=2))
