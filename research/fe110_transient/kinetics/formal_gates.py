"""Replay the research workstation's formal network, kinetic export and native mapping gates."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--owner", type=Path, required=True, help="SBQ123 research workstation root containing scripts/native_model.py")
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
owner = args.owner.resolve()
sys.path.insert(0, str(owner))

from scripts.artifact_io import sha256_file  # noqa: E402 (explicit owner path)
from scripts.baseline_mkm.network_mapping import map_network  # noqa: E402
from scripts.kinetic_parameters.engine import generate  # noqa: E402
from scripts.native_model import assemble  # noqa: E402
from scripts.reaction_network.builder import build_network  # noqa: E402


def save(name, data):
    (args.out / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def make_network():
    atoms = {"CO": "CO", "C": "C", "O": "O", "H": "H", "HCO": "HCO", "COH": "COH", "CH": "CH", "OH": "OH"}
    project = "fe110-literature-transient"
    surface = "Fe110"
    site = "effective-slot"
    common = {"surface_ids": [surface], "interface_id": None}
    species = [
        dict(
            species_id=sid,
            phase="surface",
            material_ids=["Fe"],
            composition=dict(Counter(formula)),
            configuration_id=sid,
            charge=0,
            site_occupancy={site: 1},
            **common,
        )
        for sid, formula in atoms.items()
    ]
    # Vacancy/site balance is tested CONDITIONAL on one effective slot per species. Geometric footprints remain unqualified.
    steps = [
        ("A", "c_o_cleavage", {"CO": 1}, {"C": 1, "O": 1}, 1, 0),
        ("B1", "hydrogenation", {"CO": 1, "H": 1}, {"HCO": 1}, 0, 1),
        ("B2", "c_o_cleavage", {"HCO": 1}, {"CH": 1, "O": 1}, 1, 0),
        ("C1", "hydrogenation", {"CO": 1, "H": 1}, {"COH": 1}, 0, 1),
        ("C2", "c_o_cleavage", {"COH": 1}, {"C": 1, "OH": 1}, 1, 0),
    ]
    reactions = [
        dict(
            reaction_id=identity,
            reaction_type=kind,
            reactants=lhs,
            products=rhs,
            reversible=True,
            sites_consumed={site: used} if used else {},
            sites_released={site: released} if released else {},
            required_sites={site: 2},
            **common,
        )
        for identity, kind, lhs, rhs, used, released in steps
    ]
    return {
        "format": "network-definition/1",
        "projects": [{"project_id": project}],
        "materials": [{"project_id": project, "material_id": "Fe"}],
        "phases": [{"material_id": "Fe", "phase_id": "alpha-Fe"}],
        "surfaces": [{"surface_id": surface, "phase_id": "alpha-Fe", "miller_indices": [1, 1, 0]}],
        "sites": [{"site_id": site, "surface_id": surface, "site_type": "effective"}],
        "species": species,
        "reactions": reactions,
        "model_scope": "Assumed single-slot atom/site bookkeeping. No experimental lattice or transferable Fe footprint implied. Figures with fixed spectators specify local environments. No gas feed or oxygen-removal cycle.",
    }


args.out.mkdir(parents=True, exist_ok=True)
definition = make_network()
profile_path = ROOT.parent / "director" / "yin_profile.json"
profile = json.loads(profile_path.read_bytes())
for step, profile_edge in zip(definition["reactions"], profile["derived_edges"], strict=True):
    assert step["reaction_id"] == profile_edge["pathway"]
    step["published_relative_energy_profile"] = {
        **profile_edge,
        "doi": profile["doi"],
        "locator": profile["locator"],
        "source_sha256": profile["source_sha256"],
        "energy_type": profile["energy_type"],
    }
save("network-definition.json", definition)
artifacts = [{"role": "definition", "file": "network-definition.json", "sha256": sha256_file(args.out / "network-definition.json")}]
artifacts.append({"role": "literature_profile", "file": "director/yin_profile.json", "sha256": sha256_file(profile_path)})
network = build_network(definition, sources=artifacts)
save("network.json", network)
dataset = generate(network)
save("shared-native-dataset.json", dataset)
files, mapping = map_network(network, dataset)
assert not files and mapping["status"] == "blocked"
save("catkinas-mapping.json", mapping)
report = {
    "network_version": network["network_version"],
    "dataset_version": dataset["dataset_version"],
    "owner_root": str(owner),
    "owner_head": subprocess.check_output(["git", "-C", str(owner), "rev-parse", "HEAD"], text=True).strip(),
    "native_binaries": {},
    "module_sha256": {},
    "native_exports": {},
}
for module in [
    "scripts/reaction_network/builder.py",
    "scripts/kinetic_parameters/engine.py",
    "scripts/kinetic_parameters/export.py",
    "scripts/baseline_mkm/network_mapping.py",
    "scripts/native_model.py",
    "scripts/surface_kmc/native.py",
]:
    report["module_sha256"][module] = sha256_file(owner / module)
for path in ["D:/CATKINAS.p", "D:/BaiduNetdiskDownload/bin/matlab.exe", "D:/Zacros4.0/bin/Zacros.exe"]:
    report["native_binaries"][path] = sha256_file(Path(path)) if Path(path).is_file() else None
for engine in ["catkinas", "zacros"]:
    try:
        assemble(engine, dataset, {"dataset_version": dataset["dataset_version"]})
    except ValueError as exc:
        if str(exc) != "Kinetic dataset is blocked for export":
            raise
        report["native_exports"][engine] = {"status": "blocked", "message": str(exc), "native_files": [], "solver_invoked": False}
    else:
        raise AssertionError("A research-grade export unexpectedly succeeded without physical kinetic evidence")
save("native-gates.json", report)
print("All five reactions built. Both native exports refused the incomplete shared physical model.")
