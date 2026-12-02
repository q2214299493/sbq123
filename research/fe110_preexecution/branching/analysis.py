"""First-passage and scoped direct-only diagnostics for the existing Fe(110) model."""
import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRIOR = ROOT.parents[1] / "fe110_transient"
KB_EV = 8.617333262145e-5
R_J_MOL_K = 8.31446261815324


def first_passage(edges, thermal_ev, b1=1.0, b2=1.0, hco_well_shift=0.0):
    """Return-to-CO renews route selection until the first C-O cleavage."""
    def rate(edge, direction, multiplier):
        barrier = edges[edge][direction + "_eV"]
        if (edge, direction) in (("B1", "reverse"), ("B2", "forward")):
            barrier -= hco_well_shift
        return multiplier * math.exp(-barrier / thermal_ev)

    direct = rate("A", "forward", 1)
    hco_back = rate("B1", "reverse", b1)
    hco_cleave = rate("B2", "forward", b2)
    hco_commit = hco_cleave / (hco_cleave + hco_back)
    coh_back = rate("C1", "reverse", 1)
    coh_cleave = rate("C2", "forward", 1)
    coh_commit = coh_cleave / (coh_back + coh_cleave)
    effective = {"A": direct, "B": rate("B1", "forward", b1) * hco_commit,
                 "C": rate("C1", "forward", 1) * coh_commit}
    total = sum(effective.values())
    return {"HCO_cleavage_per_visit": hco_commit, "COH_cleavage_per_visit": coh_commit,
            "B2_to_reverse_B1_rate_ratio": hco_cleave / hco_back,
            **{key: val / total for key, val in effective.items()}}


def write_csv(filename, rows):
    with (ROOT / filename).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    cfg = json.loads((ROOT / "inputs.json").read_bytes())
    profile = json.loads((PRIOR / "director/yin_profile.json").read_bytes())
    prior = json.loads((PRIOR / "kinetics/observables/summary.json").read_bytes())
    assert cfg["source_sha256"] == profile["source_sha256"]
    edges = {edge["pathway"]: edge for edge in profile["derived_edges"]}
    temp = cfg["temperature_K"]
    beta_inv = KB_EV * temp
    base = first_passage(edges, beta_inv)
    for name, expected in prior["yin_first_cleavage"].items():
        assert math.isclose(base[name], expected, rel_tol=1e-10)
    gap = edges["B2"]["forward_eV"] - edges["B1"]["reverse_eV"]
    equal_exits = math.exp(gap / beta_inv)
    entry_ratio = math.exp((edges["A"]["forward_eV"] - edges["B1"]["forward_eV"]) / beta_inv)
    b2_crossover = equal_exits / (entry_ratio - 1)
    both_crossover = base["A"] / base["B"]
    rows = []

    def scenario(parameter, value, units, multiplier=1., b1=1., hco_well_shift=0.):
        probs = first_passage(edges, beta_inv, b1, multiplier, hco_well_shift)
        assert math.isclose(sum(probs[k] for k in "ABC"), 1., abs_tol=1e-14)
        rows.append(dict(parameter=parameter, value=value, units=units, **probs))

    for v in cfg["kinetic_prefactor_ratios"]:
        scenario("TS7_intrinsic_prefactor_ratio", v, "ratio", v)
    for v in cfg["activation_entropy_scenarios_J_mol_K"]:
        scenario("TS7_activation_entropy_minus_reference", v, "J/mol/K", math.exp(v / R_J_MOL_K))
    for v in cfg["exit_path_degeneracy_ratios"]:
        scenario("TS7_path_degeneracy_ratio", v, "ratio", v)
    for v in cfg["barrier_offset_scenarios_eV"]:
        scenario("TS7_energy_shift", v, "eV", math.exp(-v / beta_inv))
        scenario("HCO_well_energy_shift", v, "eV", hco_well_shift=v)
    for p in cfg["saddle_error_bounds_eV"]:
        # Worst cases from two independent bounds. These are deterministic ranges.
        scenario("TS6_higher_TS7_lower", p, "eV_each", math.exp(p / beta_inv), math.exp(-p / beta_inv))
        scenario("TS6_lower_TS7_higher", p, "eV_each", math.exp(-p / beta_inv), math.exp(p / beta_inv))
    scenario("equal_local_exit_hazards", equal_exits, "TS7_multiplier", equal_exits)
    scenario("equal_route_A_B_TS7_only", b2_crossover, "TS7_multiplier", b2_crossover)
    scenario("equal_route_A_B_scale_both", both_crossover, "both_B_TS_multiplier", both_crossover, both_crossover)
    assert math.isclose(rows[-3]["HCO_cleavage_per_visit"], .5)
    for rec in rows[-2:]:
        assert math.isclose(rec["A"], rec["B"], rel_tol=1e-12)
    for rec in rows:
        if rec["parameter"] == "HCO_well_energy_shift":
            assert math.isclose(rec["HCO_cleavage_per_visit"], base["HCO_cleavage_per_visit"])
    write_csv("sensitivity.csv", rows)

    # Only the paper's conditionally assigned, irreversible direct step. A continually
    # eligible single prepared CO-vacancy pair counts once. No gas uptake or recrossing.
    source = cfg["S5_direct"]
    k = source["k_per_second_600K"]
    direct_only = []
    for time in cfg["direct_only_times_s"]:
        survival = math.exp(-k * time)
        direct_only.append(dict(time_s=time, CO_survives=survival, C_produced_per_pair=1-survival,
                                O_produced_per_pair=1-survival, first_cleavage_density_per_pair_s=k*survival))
    write_csv("direct-only-conditional.csv", direct_only)
    delta_s = R_J_MOL_K * math.log(equal_exits)
    summary = {
        "temperature_K": temp, "thermal_energy_eV": beta_inv, "reference": base,
        "HCO_TS7_minus_TS6_eV": gap, "local_equal_exits_total_prefactor_ratio": equal_exits,
        "local_equal_exits_entropy_only_J_mol_K": delta_s, "entry_B1_over_direct": entry_ratio,
        "B2_only_pair_multiplier_at_equal_A_B": b2_crossover,
        "B2_only_entropy_at_equal_A_B_J_mol_K": R_J_MOL_K * math.log(b2_crossover),
        "B2_only_TS_shift_at_equal_A_B_eV": -beta_inv * math.log(b2_crossover),
        "joint_B1_B2_multiplier_at_equal_A_B": both_crossover,
        "d_log_B_over_A_d_log_pair_multiplier": {"A": -1.0, "B1": base["HCO_cleavage_per_visit"],
                                                   "B2": 1 - base["HCO_cleavage_per_visit"]},
        "HCO_well_only_shift": "Cancels in the local exit probability and eventual A/B/C fractions. Its residence time can still change.",
        "S5_same_paper_conditional_direct": {
            "implied_A_s_inverse_if_S4_Ea_applies": k * math.exp(edges["A"]["forward_eV"] / beta_inv),
            "paper_k_thetaCO_thetav_site_inverse_s": k * source["thetaCO_600K"] * source["theta_v_600K"],
            "published_r_site_inverse_s": source["r_per_site_s_600K"],
            "conditional_direct_half_life_s": math.log(2)/k,
            "qualification": "One already eligible pair and direct-only absorption; row assignment inferred. Does not calibrate a physical-clock four-H reversible network."
        },
        "record_scope": "Rates in first_passage use a common unknown frequency and cancel in fractions. Entropy, multiplicity and saddle scenarios each vary one physical factor unless identified as a pair.",
    }
    (ROOT / "results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
