"""Render and read back two exploratory decks. This entry point only writes text.

Each event moves a whole independent CO+4H patch between published microstates.
The shared clock is k_B1 * time. A native unit of time denotes one reduced unit.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

SOURCE = Path(__file__).with_name("yin_profile.json")


def preview(workspace, output):
    sys.path.insert(0, str(workspace.resolve()))
    from scripts.baseline_mkm.native import render as render_mkm
    from scripts.kinetic_parameters.export import catkinas_energy_pair
    from scripts.native_validation import cat_readback, zac_readback
    from scripts.surface_kmc.native import render as render_kmc
    from scripts.thermochemistry.harmonic import KB

    profile = json.loads(SOURCE.read_bytes())
    ids = list(profile["published_relative_states_eV"])
    version = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    temperature = 600
    # A reference site here denotes one entire patch, including its spectators.
    species = [dict(species_id=s, phase="surface", site_occupancy={"patch": 1}) for s in ids]
    sites = [{"site_id": "patch"}]
    model = dict(dataset_version=version, species=species, catalog={"sites": sites}, reactions=[])
    alias = {s: s.replace("_", "plus") for s in ids}
    start = {s: float(s == "CO_4H") for s in ids}
    settings = dict(dataset_version=version, partial_pressure_bar={},
                    catkinas=dict(aliases=alias, initial_coverages=start, MaxTime=3, MaxOdeTime=3),
                    zacros=dict(seed=21173, gas={}, surface_aliases=alias, max_steps=100000,
                                max_time_s=3, wall_time_s=30, write_restart=False,
                                site_aliases={"patch": "Patch"}, repeat_cell=[8, 8],
                                cell_sites=[["patch", 0.0, 0.0]], cell_vectors_A=[[1, 0], [0, 1]],
                                links=[[1, 1, "east"], [1, 1, "north"]], clusters=[],
                                reference_sites_per_cell=1, seeds=[["CO_4H", [i]] for i in range(1, 65)]))
    cat_table = dict(rows=[], sites=sites, species=species)
    zac_table = {"events": []}
    reference_barrier = next(e["forward_eV"] for e in profile["derived_edges"] if e["pathway"] == "B1")
    for edge in profile["derived_edges"]:
        key = edge["pathway"]
        left, right = edge["initial"], edge["final"]
        coeff = {}
        directions = {}
        model["reactions"].append(dict(reaction_id=key, model={"local_event": {
            "patterns_per_reference_site": {"forward": 1, "reverse": 1}}}))
        for name, a, b in [("forward", left, right), ("reverse", right, left)]:
            k = math.exp((reference_barrier - edge[name + "_eV"]) / (KB * temperature))
            coeff[name] = {"coefficient": k}
            directions[name] = dict(reactants={a: 1}, products={b: 1}, sites_consumed={}, sites_released={})
            zac_table["events"].append(dict(reaction_id=key, direction=name, T_K=temperature, pressure_bar=0,
                                            reaction=directions[name], site_ids=["patch"], neighbors_zero_based=[],
                                            coverage_fractions={}, gas_partial_pressure_orders={}, initial=[[a, 1]],
                                            final=[[b, 1]], pre_expon=k, activ_eng_eV=0))
        cat_table["rows"].append(dict(reaction_id=key, directions=directions, T_K=temperature, P_bar=0,
                                      coverage_fractions={}, **coeff, fixed_T_energy_input=catkinas_energy_pair(
                                          coeff["forward"], coeff["reverse"], temperature)))
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    for engine, renderer, table in [("catkinas", render_mkm, cat_table), ("zacros", render_kmc, zac_table)]:
        native, details = renderer(table, settings, model)
        checked = (cat_readback(native, table, details, initial_coverages=start) if engine == "catkinas"
                   else zac_readback(native, table, details))
        folder = output / engine
        folder.mkdir(exist_ok=True)
        for name, content in native.items():
            (folder / name).write_bytes(content.encode())
        results[engine] = {"readback": checked, "files": {
            n: hashlib.sha256(v.encode()).hexdigest() for n, v in native.items()}}
    results.update(source_profile_sha256=version, scope="proposal for a dimensionless independent-patch model",
                   native_binary_executed=False, qualified_Fe_dataset=False,
                   limitations=["The lattice spacing is a numerical placeholder without physical length interpretation.",
                                "All rates are relative to forward formyl formation; the solver clock has no seconds calibration.",
                                "Numeric apparent CATKINAS inputs reproduce reduced coefficients, not Gibbs observations."])
    (output / "readback.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("workspace", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    preview(args.workspace, args.output)
