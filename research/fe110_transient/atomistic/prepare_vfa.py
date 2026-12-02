"""Rebuild the direct-path IS/FS partial-Hessian drafts in an empty directory."""
import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import numpy as np


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    sys.path.insert(0, str(workspace))
    from scripts.neb_agent.utils_structure import read_poscar, write_poscar
    from scripts.vasp_inputs import build_fe110_vfa

    diag = workspace / "calculations/fe110_co_dissociation_neb_20260718/diagnostics"
    chain = diag / "formal_barrier_sigma0p20_20260807"
    ts_vfa = diag / "vfa_diagnostic_from_dimer9656664_co_only_20260805"
    file = chain / "formal_barrier_manifest.json"
    require(digest(file) == "9fa49b0b3dffc481154b13d835502e77a3f27e64a4d7d43f9ca3ee0e530753c2",
            "Direct energy chain changed; obtain a fresh reviewed binding")
    chain_data = json.loads(file.read_bytes())
    profile = workspace / "configs/true_fe110_production.yaml"
    require(digest(profile) == "d64423eba9d40f864246d14689806a27b490715f2ade92bd7c6691403d93b82a",
            "Frequency profile changed; obtain a new stage review")
    require(digest(ts_vfa / "POSCAR") == "fa1e2224a768f73849847aa5e64d233d816e1b794b1542feabb0f2ab777d69b3",
            "Historical frequency geometry changed")
    require(digest(ts_vfa / "OUTCAR") == "c3b12bc0b11dcd225ce162950511aa6e23d2b54169b4d754fa7be661a8959210",
            "Historical frequency OUTCAR changed")
    reference = read_poscar(ts_vfa / "POSCAR")
    active = [index for index, flags in enumerate(reference.flags) if flags == ("T", "T", "T")]
    require(active == [45, 46] and reference.labels[45:] == ["C", "O"], "Unexpected diagnostic active set")
    args.destination.mkdir(parents=True, exist_ok=False)
    audit = {"package_status": "AWAITING_APPROVAL", "units": {"length": "angstrom"},
             "energy_chain_sha256": digest(file), "partial_hessian_profile_sha256": digest(profile),
             "reused_TS_VFA_job": "9694935", "raw_TS_OUTCAR_sha256": digest(ts_vfa / "OUTCAR"),
             "outputs": {}, "TS": {"active_indices_zero_based": active,
                                  "scope_convergence": "unconfirmed for thermochemistry"}}
    for role in ("IS", "FS"):
        row = chain_data["runs"][role]
        source = chain / row["directory"] / "CONTCAR"
        require(digest(source) == row["hashes"]["CONTCAR"], role + " geometry differs from accepted chain")
        require(digest(source.with_name("OUTCAR")) == row["hashes"]["OUTCAR"], role + " energy hash changed")
        original = read_poscar(source)
        require(original.labels == reference.labels and np.allclose(original.cell, reference.cell, rtol=0, atol=1e-9),
                role + " cell or composition differs from frequency reference")
        require(original.flags.count(("F", "F", "F")) == 18, "Unexpected frozen Fe count")
        require(all(original.flags[i] == ("T", "T", "T") for i in active), "Active atom would unfreeze fixed Fe")
        sub = args.destination / role
        sub.mkdir()
        with tempfile.TemporaryDirectory() as temp_name:
            temp = Path(temp_name)
            candidate = read_poscar(source)
            candidate.flags = [("T", "T", "T") if i in active else ("F", "F", "F") for i in range(candidate.atom_count)]
            write_poscar(temp / "POSCAR", candidate)
            build_fe110_vfa(temp, cores=32, profile_path=profile)
            for name in ("POSCAR", "INCAR", "KPOINTS", "POTCAR.spec"):
                target = "potential_species.txt" if name == "POTCAR.spec" else name
                (sub / target).write_bytes((temp / name).read_bytes().replace(b"\r\n", b"\n"))
        readback = read_poscar(sub / "POSCAR")
        require(np.allclose(readback.frac, original.frac, rtol=0, atol=1e-12)
                and np.allclose(readback.cell, original.cell, rtol=0, atol=1e-12)
                and readback.labels == original.labels and readback.flags == reference.flags,
                "Draft changed geometry, ordering or active C/O mask")
        def settings(path):
            return {k.strip(): v.strip() for k, v in (s.split("=", 1) for s in path.read_text().splitlines() if "=" in s)}
        require(settings(sub / "INCAR") == settings(ts_vfa / "INCAR"),
                "Frequency input differs from retained diagnostic branch")
        require((sub / "KPOINTS").read_text().splitlines()[1:] == (ts_vfa / "KPOINTS").read_text().splitlines()[1:],
                "Frequency mesh differs from retained diagnostic branch")
        audit["outputs"][role] = {"source": source.relative_to(workspace).as_posix(),
                                  "source_sha256": digest(source), "energy_OUTCAR_sha256": row["hashes"]["OUTCAR"],
                                  "job": row["scheduler_job_id"], "zero_based_active": active,
                                  "reference_potcar_digest": row["potcar_sha256"],
                                  "files": {f.name: digest(f) for f in sorted(sub.iterdir())}}
    (args.destination / "validation.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("AWAITING_APPROVAL: two finite-difference drafts passed source, geometry, mask, INCAR and k-mesh checks.")


if __name__ == "__main__":
    main()
