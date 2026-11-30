"""Read-only bridge from a reviewed adsorption audit to the installed VASP/Structure tools."""
from io import StringIO
from math import isclose

from sbq123.common.artifacts.artifact_io import sha256_file
from .contracts import Blocked


def verify_files(directory, audit):
    for name in ("INCAR", "KPOINTS", "OSZICAR", "OUTCAR", "CONTCAR"):
        if sha256_file(directory / name) != audit["files"][name]["sha256"]:
            raise Blocked("Changed calculation evidence: " + name)


def fixed_indices(atoms):
    from ase.constraints import FixAtoms
    if any(not isinstance(c, FixAtoms) for c in atoms.constraints):
        raise Blocked("Partial constraints require an owner mapping")
    return sorted(i for c in atoms.constraints for i in c.get_indices().tolist())


def geometries(initial, frames, final, fixed, audit):
    import numpy as np
    from ase.geometry import find_mic

    def offset(a, b):
        if a.get_chemical_symbols() != b.get_chemical_symbols() or not np.allclose(a.cell, b.cell, rtol=0, atol=1e-8):
            raise Blocked("Atom order or cell differs from the bound candidate")
        return find_mic(a.positions - b.positions, a.cell, pbc=(True, True, False))[0]

    start, end = frames[0], frames[-1]
    first_diff = float(abs(offset(start, initial)).max())
    last_diff = float(abs(offset(end, final)).max())
    if max(first_diff, last_diff) > 5.1e-6:
        raise Blocked("Coordinates differ beyond OUTCAR printed precision")
    shifts = offset(final, initial)
    if fixed_indices(initial) != fixed or fixed_indices(final) != fixed or (fixed and abs(shifts[fixed]).max() > 5.1e-6):
        raise Blocked("Fixed substrate mapping differs from Registry")
    movable = sorted(set(range(len(initial))) - set(fixed))
    if not movable or len(movable) != audit["movable_atom_count"]:
        raise Blocked("Movable atom count differs from reviewed calculation")
    max_force = float(np.linalg.norm(end.get_forces(apply_constraint=False)[movable], axis=1).max())
    if not isclose(max_force, audit["outcar"]["final_max_movable_force_eV_A"], rel_tol=0, abs_tol=2e-6):
        raise Blocked("Last-frame force differs from the reviewed output")
    metrics = dict(atom_count=len(initial), ordered_elements=initial.get_chemical_symbols(), fixed_indices=fixed,
                   initial_frame_max_component_A=first_diff, final_frame_max_component_A=last_diff,
                   max_displacement_A=float(np.linalg.norm(shifts, axis=1).max()))
    # The historical audit classifies intact molecular CO using the two trailing atoms.
    if audit["adsorbate"] == "CO" and initial.get_chemical_symbols()[-2:] == ["C", "O"]:
        normal = np.cross(*final.cell[:2])
        normal /= np.linalg.norm(normal)
        for name, atoms in (("initial", initial), ("optimized", final)):
            bond = atoms.get_distance(-2, -1, mic=True, vector=True)
            metrics[name + "_CO_tilt_deg"] = float(np.degrees(np.arccos(np.clip(bond @ normal / np.linalg.norm(bond), -1, 1))))
        metrics["max_substrate_displacement_A"] = float(np.linalg.norm(shifts[:-2], axis=1).max())
        if abs(final.get_distance(-2, -1, mic=True) - audit["geometry"]["co_angstrom"]) > 1e-4:
            raise Blocked("Final bond length differs from owner geometry record")
    return metrics, max_force


def checked_geometry(directory, initial_bytes, audit):
    from scripts.adsmind_lite.audit_remote_fe110_batch import audit_structure
    from scripts.adsorption.backfill_step12a_registry import validate_record

    reviewed = audit["geometry"]
    geometry = audit_structure((directory / "CONTCAR").read_text(), reviewed["path"], audit["adsorbate"],
                               audit["planned_site"], reference_text=initial_bytes.decode())
    # Different POSCAR serialization can change the last rounded digit of a distance.
    for key in ("overlap", "classified_site", "site_match"):
        if geometry[key] != reviewed[key]:
            raise Blocked("Final site classification differs from the owner audit")
    if audit["technical_acceptance"] is not True:
        return geometry, None, "Missing owning technical acceptance"
    try:
        validate_record(audit, geometry)
    except ValueError as exc:
        return geometry, False, str(exc)
    return geometry, True, None


def observe(directory, initial_bytes, audit, conditions):
    from ase.io import read
    from sbq123.common.compat import activate
    activate("mkm")
    from scripts.vasp_result_gate import final_scf_state, parse_oszicar, parse_outcar, read_incar_values

    verify_files(directory, audit)
    incar = read_incar_values(directory / "INCAR")
    if incar != audit["incar"]:
        raise Blocked("Parsed INCAR differs from its owner record")
    output = parse_outcar(directory / "OUTCAR")
    scf = final_scf_state(parse_oszicar(directory / "OSZICAR"), incar, output)
    frames = read(directory / "OUTCAR", index=":", format="vasp-out")
    metrics, fmax = geometries(read(StringIO(initial_bytes.decode()), format="vasp"), frames,
                               read(directory / "CONTCAR", format="vasp"),
                               conditions["fixed_atom_indices_zero_based"], audit)
    geom, valid, issue = checked_geometry(directory, initial_bytes, audit)
    verify_files(directory, audit)
    owner = audit["outcar"]
    if not isclose(frames[-1].calc.results["free_energy"], owner["final_toten_eV"], rel_tol=0, abs_tol=1e-8):
        raise Blocked("Raw final TOTEN differs from the bound audit")
    completed = bool(output["normal_completion"] and not output["fatal_keywords"] and owner["normal_completion"])
    limit = -float(incar["EDIFFG"])
    force = bool(output["reached_required_accuracy"] and owner["reached_required_accuracy"]
                 and audit["force_converged"] is True and 0 <= fmax <= limit)
    return dict(mapping=metrics, normal_completion=completed, electronic=bool(scf["electronically_converged"]
                and audit["electronic_converged"] is True), ionic_force=force, max_movable_force_eV_A=fmax,
                force_limit_eV_A=limit, geometry_observations=geom, final_site=geom["classified_site"],
                optimized_geometry=valid, geometry_issue=issue, scf_status=scf["status"], final_toten_eV=owner["final_toten_eV"])
