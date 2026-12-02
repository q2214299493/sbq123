"""Create external, review-only preflight directories for three candidate partial Hessians."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import numpy as np
from ase.geometry import find_mic


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def check(test, reason):
    if not test:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def recover(workspace):
    from scripts.neb_agent.utils_structure import read_poscar

    project = workspace / "calculations/fe110_reico_pilot300_20261022"
    raw = project / "energy_reaction_sidecar_20261113_v1/remote_additional_evidence.json"
    label_file = workspace / "outputs/aqcat25_fe45_calibration_v1/labels.json"
    geometry = workspace / "outputs/aqcat25_fe45_calibration_v1/structures/cho_cend_top.vasp"
    second = project / "combined_force_package_20261113_v1/structures/prior__replay_cho_cend_top.vasp"
    check(sha(raw) == "a6c55d282f320b39685257daac3173d61b68811d2113370db002b4c09f5433f8", "Changed raw frame receipt")
    check(sha(label_file) == "b3bf5314ddf1fc8df53da8eb7a2a42eec7f5621f10dc9e749348d83c41729dc6", "Changed raw label")
    label, = [i for i in read(label_file)["samples"] if i["sample_id"] == "cho_cend_top"]
    rec, = [i for i in read(raw)["results"] if i["directory"] == label["source_directory"]]
    with sqlite3.connect((workspace / "data/project_registry.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("select scheduler_job_id, remote_directory from jobs where scheduler_job_id in (?,?,?,?) order by scheduler_job_id",
                          ("9606914", "9606915", "9606916", "9606917")).fetchall()
    check(len(rows) == 4 and rec["directory"].endswith(rows[0][1].removeprefix("~")), "Job identity mismatch")
    check(rec["normal_completion"] and label["ionic_converged"] and rec["expected_hash_matches"], "Incomplete job")
    check(sha(geometry) == sha(second) == label["structure_sha256"], "Archived geometry identity changed")
    check(rec["OUTCAR_sha256"] == rec["requested"]["sha256"] == "b0efe9816dcea881f6371704ffc7385141c97006f411465f023ccea6c305252d",
          "Wrong OUTCAR receipt")
    structure = read_poscar(geometry)
    check(structure.labels == label["symbols"] == ["Fe"] * 45 + ["C", "O", "H"], "Element identity mismatch")
    check([i + 1 for i, f in enumerate(structure.flags) if f == ("F", "F", "F")] == list(range(1, 19)),
          "Incorrect fixed slab atoms")
    frame, = rec["frames"]
    coords = structure.frac @ structure.cell
    def mic(v):
        return find_mic(v, structure.cell, pbc=(True, True, False))
    err = float(abs(mic(coords - np.array(frame["positions_A"]))[0]).max())
    fmax = float(np.linalg.norm(np.array(frame["forces_eV_per_A"])[18:], axis=1).max())
    check(err <= 0.0000051 and fmax <= 0.02 and frame["EDIFF_marker_before_force"], "Geometry/forces not bound")
    check(abs(frame["toten_eV"] - label["final_toten_eV"]) < 1e-8, "Label/frame energy mismatch")
    pairs = {name: float(mic(coords[i] - coords[j])[1]) for name, i, j in
             [("C-O", 45, 46), ("C-H", 45, 47), ("O-H", 46, 47)]}
    nearest = {}
    for i in (45, 46, 47):
        ds = mic(coords[:45] - coords[i])[1]
        nearest[structure.labels[i]] = {"Fe_one_based": int(np.argmin(ds)) + 1, "distance_A": float(min(ds))}
    bindings = {str(f.relative_to(workspace).as_posix()): sha(f) for f in (raw, label_file, geometry, second)}
    return geometry, dict(job="9606914", calculation_id="fe110_ads_9606914", registry_jobs=rows,
                          sources=bindings, raw_CONTCAR_sha256=sha(geometry), original_OUTCAR_sha256_from_receipt=rec["OUTCAR_sha256"],
                          calculator_input_sha256=rec["input_sha256"], POTCAR_sha256=rec["POTCAR_sha256"],
                          POTCAR_titles=rec["POTCAR_titles"], frame=frame["ionic_step"], representation_tolerance_A=0.0000051,
                          coordinate_max_absolute_component_error_A=err, free_atom_Fmax_eV_A=fmax, distances_A=pairs,
                          nearest_Fe=nearest, energy_TOTEN_eV_local_only=frame["toten_eV"],
                          interpretation="C-bound H and intact C-O; C and O coordinate different Fe. The top-start label describes the input.",
                          limits="One H in the formyl, zero spectator H. No fresh raw OUTCAR access or local magnetic table in selected frame.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    out = args.destination.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sys.path.insert(0, str(workspace))
    from scripts.neb_agent import submission
    from scripts.neb_agent.utils_structure import read_poscar, write_poscar
    from scripts.ts_strategy_engine.execution_evidence import require_execution_authorization
    from scripts.ts_strategy_engine.execution_gate import decide_execution, validate_decision
    from scripts.vasp_inputs import build_fe110_vfa

    source, recovered = recover(workspace)
    save(out / "formyl_validation.json", recovered)
    previous = Path(__file__).resolve().parents[2] / "fe110_transient/atomistic/direct_vfa"
    prior = read(previous / "validation.json")
    profile = workspace / "configs/true_fe110_production.yaml"
    check(sha(profile) == prior["partial_hessian_profile_sha256"], "Input profile changed")
    by_task = {}
    for task in ("IS", "FS", "HCO"):
        folder = out / task
        folder.mkdir()
        if task == "HCO":
            original = read_poscar(source)
            structure = read_poscar(source)
            active = [45, 46, 47]
            structure.flags = [("T", "T", "T") if i in active else ("F", "F", "F") for i in range(structure.atom_count)]
            write_poscar(folder / "POSCAR", structure)
            raw = source
        else:
            entry = prior["outputs"][task]
            for name, value in entry["files"].items():
                check(sha(previous / task / name) == value, task + " prior draft changed")
            active = entry["zero_based_active"]
            raw = workspace / entry["source"]
            check(sha(raw) == entry["source_sha256"], task + " bound raw structure changed")
            original = read_poscar(raw)
            shutil.copyfile(previous / task / "POSCAR", folder / "POSCAR")
        build_fe110_vfa(folder, cores=32, profile_path=profile)
        for file in folder.iterdir():
            file.write_bytes(file.read_bytes().replace(b"\r\n", b"\n"))
        if task != "HCO":
            for name in ("INCAR", "KPOINTS", "POSCAR"):
                check(sha(folder / name) == sha(previous / task / name), "Direct draft differs")
        replay = read_poscar(folder / "POSCAR")
        check(np.allclose(replay.frac, original.frac, atol=1e-12, rtol=0)
              and np.allclose(replay.cell, original.cell, atol=1e-12, rtol=0) and replay.labels == original.labels,
              "Hessian draft modified source coordinates")
        check([i for i, f in enumerate(replay.flags) if f == ("T", "T", "T")] == active, "Wrong Hessian mask")
        check((folder / "POTCAR.spec").read_text().split() == original.symbols, "POTCAR.spec order differs")
        shared = dict(active_atom_indices_zero_based=active, reaction_atom_indices_zero_based=active,
                      frequency_poscar_sha256=sha(folder / "POSCAR"), active_set_policy="contract_defined_local",
                      frequency_method="finite_difference_partial_hessian", active_indices_source="candidate_pending_contract_review")
        handoff = dict(shared, source_method="relaxed_state", source_sha256=sha(raw), source_structure=str(raw),
                       full_hessian_required=False, scientific_state=task, submitted=False)
        save(folder / "vfa_handoff.json", handoff)
        save(folder / "vfa_scope_review.json", dict(shared, status="awaiting_review", reviewer=None, reviewed_at=None,
                                                     vfa_handoff_sha256=sha(folder / "vfa_handoff.json")))
        pre = submission.preflight(folder, "vfa", write_report=True)
        gate = decide_execution({}, {}, {}, climb=False, path_reviewed=False, preflight=pre)
        validate_decision(gate)
        check(not pre["passed"] and not gate["ALLOWED_ACTIONS"], "Unreviewed inputs gained a production action")
        try:
            require_execution_authorization(gate["EVIDENCE"])
        except ValueError as exc:
            authority = str(exc)
        else:
            raise ValueError("Planning package unexpectedly has execution authority")
        save(folder / "readiness_decision.json", gate)
        by_task[task] = dict(scientific_question="Stable-state partial-Hessian diagnostic on the local 3x3 branch",
                             input_bundle_sha256=pre["bundle_sha256"], preflight=pre["passed"], errors=pre["errors"],
                             checks=pre.get("vfa_hard_gate", {}).get("checks", {}), cores=pre["cores"],
                             scope_review_signed=False, execution_decision=gate["DECISION"], allowed_actions=gate["ALLOWED_ACTIONS"],
                             explicit_authorization_check=authority, source_sha256=sha(raw), mask=active,
                             files={f.name: sha(f) for f in sorted(folder.iterdir())})
    save(out / "preflight_summary.json", {"status": "AWAITING_APPROVAL", "tasks": by_task})
    print("AWAITING_APPROVAL: reviewed bindings rechecked; three local input sets staged and zero executable decisions.")


if __name__ == "__main__":
    main()
