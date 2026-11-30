"""Read the existing adsorption Registry and its reviewed three-term energy records."""
from math import isclose

from sbq123.common.artifacts.artifact_io import require_sha256, sha256_json
from .contracts import Blocked, decode


def one(items, label):
    values = list(items)
    if len(values) != 1:
        raise Blocked("Expected one matching " + label)
    return values[0]


def record(db, query, *params):
    return dict(one(db.execute(query, params), "Registry record"))


def registry_files(db, calc, audit):
    job = record(db, "SELECT * FROM jobs WHERE calculation_id=?", calc)
    rows = db.execute("SELECT * FROM files WHERE calculation_id=? AND job_record_id=?",
                      (calc, job["job_record_id"]))
    files = {}
    for row in rows:
        name = row["filename"]
        if name in audit["files"]:
            if name in files or row["sha256"] != audit["files"][name]["sha256"]:
                raise Blocked("Ambiguous or changed Registry file: " + name)
            files[name] = dict(row)
    if not {"OUTCAR", "CONTCAR"} <= files.keys():
        raise Blocked("Missing registered final structure or VASP output")
    history = [dict(r) for r in db.execute(
        "SELECT scheduler_status,scientific_status,checked_at FROM job_status_history "
        "WHERE job_record_id=? ORDER BY checked_at,status_event_id", (job["job_record_id"],))]
    return files, job, history


def compatibility(db, calc):
    row = record(db, "SELECT * FROM calculation_compatibility WHERE calculation_id=?", calc)
    conditions = decode(row["compatibility_json"])
    if not conditions or sha256_json(conditions) != row["compatibility_fingerprint"]:
        raise Blocked("Changed or absent Registry compatibility conditions")
    return conditions, row["compatibility_fingerprint"]


def scientific_review(db, calc, audit):
    reviews = [dict(r) for r in db.execute("SELECT * FROM reviews WHERE calculation_id=?", (calc,))]
    row = one((r for r in reviews if r["review_type"] == "adsorption_energy_reference_tuple"), "owner tuple review")
    if (row["decision"] != "PASS_ACCEPTED_ENERGY" or not row["reviewer"] or not row["reviewed_at"]
            or "passed their owning convergence, geometry, and compatibility gates" not in row["reason"]):
        raise Blocked("No applicable owner geometry and convergence review")
    data = decode(row["evidence"])
    if (data["site"], data["species"]) != (audit["geometry"]["classified_site"], audit["adsorbate"]):
        raise Blocked("Scientific review site or adsorbate mismatch")
    if not isclose(data["adsorbed_eV"], audit["outcar"]["final_toten_eV"], rel_tol=0, abs_tol=1e-8):
        raise Blocked("Scientific review energy differs from its bound output")
    return row, data


def comparison_conditions(conditions):
    required = ("xc", "potcar_family", "encut_ev", "kmesh", "surface", "slab_model", "coverage",
                "magnetic_state", "ismear", "sigma_ev", "ldipol", "vacuum_thickness_angstrom", "final_energy_convention")
    if any(conditions.get(k) is None or conditions[k] in ("", [], {}) for k in required):
        raise Blocked("Missing reviewed comparison conditions")
    return sha256_json(conditions)


def adsorption_energy(db, calc, receipt, output_id, review, audit, conditions):
    binding = one((r for r in receipt["source_bindings"] if r["kind"] == "result"
                   and r["result_name"] == "adsorption_energy" and r["unit"] == "eV"), "promoted energy")
    row = record(db, "SELECT * FROM results WHERE result_id=? AND calculation_id=? AND source_file_id=? "
                 "AND result_name='adsorption_energy' AND validation_status='accepted_compatible_adsorption_energy' "
                 "AND unit='eV'", binding["result_id"], calc, output_id)
    species = audit["adsorbate"]
    source = dict(v.split("=", 1) for v in row["source_locator"].split("; "))
    if source["adsorbed"] != output_id or source["gas"] != species:
        raise Blocked("Reference locator differs from calculation or species")
    query = ("SELECT r.*,f.sha256 FROM results r JOIN files f ON f.file_id=r.source_file_id "
             "AND f.calculation_id=r.calculation_id JOIN calculations c ON c.calculation_id=r.calculation_id "
             "WHERE r.result_name='final_toten' AND r.validation_status='accepted_compatible_final_energy' AND r.unit='eV' ")
    slab = record(db, query + "AND r.source_file_id=?", source["clean"])
    ads = record(db, query + "AND r.source_file_id=?", output_id)
    gas = record(db, query + "AND c.scientific_system=?", "isolated_" + species + "_20A_gamma")
    definition = f"Eads=E({species}*)-E(clean)-E({species}_gas); surface={slab['reference_convention']}; gas={gas['reference_convention']}"
    if row["reference_convention"] != definition or ads["reference_convention"] != slab["reference_convention"]:
        raise Blocked("Incompatible energy conventions")
    energies = [r["numeric_value"] for r in (ads, slab, gas, row)]
    for value, key in zip(energies, ("adsorbed_eV", "clean_eV", "gas_eV", "adsorption_eV"), strict=True):
        if not isclose(value, review[key], rel_tol=0, abs_tol=1e-8):
            raise Blocked("Reference tuple differs from accepted review")
    if not isclose(energies[0]-energies[1]-energies[2], energies[3], rel_tol=0, abs_tol=1e-8):
        raise Blocked("Inconsistent adsorption energy difference")
    refs = {key: [r["result_id"], r["source_file_id"], require_sha256(r["sha256"], label=key)]
            for key, r in (("clean", slab), ("gas", gas))}
    basis = dict(references=refs, definition=definition, fingerprint=comparison_conditions(conditions), unit="eV",
                 kpoints=audit["files"]["KPOINTS"]["sha256"],
                 potentials=require_sha256(audit["files"]["POTCAR.link"]["sha256"], label="potential family"),
                 incar={k: v for k, v in audit["incar"].items() if k != "SYSTEM"})
    return dict(result_id=row["result_id"], source_file_id=output_id, eV=row["numeric_value"], basis=basis)
