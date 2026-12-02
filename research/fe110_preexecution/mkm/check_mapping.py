"""Verify each diagnosed mapping issue and isolate the effect of supplying conditions."""
import argparse
import ast
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = HERE.parents[1] / "fe110_transient" / "kinetics/gates"


def read(path):
    return json.loads(path.read_bytes())


def issues(report):
    result = {}
    for row in report["issues"]:
        raw = row["reason"]
        reasons = ast.literal_eval(raw) if raw.startswith("['") else [raw]
        for reason in reasons:
            result.setdefault(reason, set()).add(row["id"])
    return {r: sorted(ids) for r, ids in result.items()}


def check(owner):
    sys.path.insert(0, str(owner.resolve()))
    from scripts.baseline_mkm.network_mapping import map_network
    net = read(PARENT / "network.json")
    dataset = read(PARENT / "shared-native-dataset.json")
    old = issues(read(PARENT / "catkinas-mapping.json"))
    _, baseline = map_network(net, dataset)
    assert issues(baseline) == old
    catalogue = {row["name"] for row in read(HERE / "blockers.json")["records"]}
    assert old.keys() <= catalogue, old.keys() - catalogue
    species = [s["species_id"] for s in net["species"]]
    occ = dict.fromkeys(species, 0.0)
    occ.update(CO=1/16, H=4/16)
    config = dict(dataset_version=dataset["dataset_version"], temperature_K=600, total_pressure_bar=0,
                  partial_pressure_bar={}, catkinas=dict(aliases={s: s for s in species},
                  initial_coverages=occ, MaxTime=3, MaxOdeTime=3))
    files, configured = map_network(net, dataset, config)
    assert not files and configured["status"] == "blocked"
    remaining = issues(configured)
    assert set(old)-set(remaining) == {"Operating conditions and native configuration required"}
    return dict(network=net["network_version"], dataset=dataset["dataset_version"], configuration=config,
                inherited_snapshot_reproduced=True, original_reported_fields=old, after_configuration=remaining,
                config_validated_for_execution=False, source_hashes={
                    name: hashlib.sha256((owner/name).read_bytes()).hexdigest() for name in
                    ["scripts/reaction_network/builder.py","scripts/kinetic_parameters/engine.py",
                     "scripts/baseline_mkm/network_mapping.py","scripts/baseline_mkm/mapping_scope.py",
                     "scripts/baseline_mkm/single_point.py"]})


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner",type=Path)
    parser.add_argument("out",type=Path)
    opts=parser.parse_args()
    opts.out.write_bytes((json.dumps(check(opts.owner),indent=2)+"\n").encode())
