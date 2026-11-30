"""Contract, provenance and execution-boundary regressions for qualification."""
import copy
import json
import sqlite3
from types import SimpleNamespace

import pytest
from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import atomistic_qualification as specialist
from sbq123.common.research_agent import qualification as contract, qualification_registry as registry
from sbq123.common.research_agent.contracts import Blocked


def observation(**changes):
    row = dict(initial_geometry=True, normal_completion=True, electronic=True, ionic_force=True,
               owner_review={"review_id": "review"}, mapping={"atom_count": 3}, optimized_geometry=True,
               initial_site="bridge", final_site="bridge", energy=dict(eV=-1., basis={"reference": "same"}))
    row.update(changes)
    row.update(contract.decision(row, "relaxed_adsorption_geometry"))
    return row


@pytest.mark.parametrize("missing", ["electronic", "ionic_force", "owner_review", "mapping", "normal_completion",
                                     "initial_geometry", "final_site"])
def test_missing_prerequisite_cannot_promote(missing):
    row = observation(**{missing: None})
    assert row["outcome"] == "unresolved"


def test_lifecycle_and_purpose():
    row = observation()
    assert row["stages"] == ["generated", "geometry_validated", "calculation_completed",
                             "numerically_converged", "scientifically_qualified"]
    assert contract.decision(row, "stable_minimum")["outcome"] == "unresolved"
    assert observation(optimized_geometry=False)["outcome"] == "rejected"
    assert observation(mapping=None, optimized_geometry=False)["outcome"] == "unresolved"


def test_migration_preserves_both_site_identities():
    row = observation(final_site="hollow")
    assert row["site_relationship"] == "migrated"
    assert row["outcome"] == "scientifically_qualified"
    assert contract.decision(row, "original_site_geometry")["outcome"] == "rejected"
    assert (row["initial_site"], row["final_site"]) == ("bridge", "hollow")


def test_pairwise_scope_and_sign():
    rows = {"a": observation(), "b": observation(), "c": observation()}
    rows["b"]["energy"]["eV"] = -1.25
    rows["c"]["energy"]["basis"]["reference"] = "different"
    ab, ac, bc = contract.comparisons(rows)
    assert ab["right_minus_left_eV"] == -.25
    assert all(not p["comparable"] and p["right_minus_left_eV"] is None for p in (ac, bc))


@pytest.mark.parametrize("change", [{"energy": None}, {"electronic": False}, {"owner_review": None}])
def test_missing_comparison_evidence(change):
    pair, = contract.comparisons({"a": observation(), "b": observation(**change)})
    assert not pair["comparable"]


@pytest.mark.parametrize("outcome,action", [("scientifically_qualified", "retain_candidate"),
                                           ("unresolved", "submit"), ("unresolved", "retain_candidate"),
                                           ("unresolved", "investigate_transformed_geometry")])
def test_proposer_cannot_override(outcome, action):
    with pytest.raises(Blocked):
        contract.check_proposal(dict(action="propose", candidates={"a": dict(outcome=outcome, recommendation=action)}),
                                {"a": observation(owner_review=None)})


def test_history_is_append_only_and_retry_idempotent():
    state = {"tasks": {"independent": {"phase": "ready"}}}
    tasks = copy.deepcopy(state["tasks"])
    a, b = {"initial": "hash", "outcome": "unresolved"}, {"initial": "hash", "outcome": "rejected"}
    specialist.persist(state, a)
    specialist.persist(state, a)
    specialist.persist(state, b)
    assert state["tasks"] == tasks
    assert [entry["decision"] for entry in state["atomistic_qualifications"]] == [a, b]


def assigned_inputs(tmp_path):
    (tmp_path / "POSCAR").write_bytes(b"initial")
    receipt = json.dumps(dict(registry_id="calc", calculation_id="calc")).encode()
    digest = sha256_bytes(receipt)
    candidate = dict(path="POSCAR", sha256=sha256_bytes(b"initial"), motif="m", receipt_sha256=digest,
                     registry_id="calc", geometry="validated_initial_geometry", adsorbate="A")
    species = dict(candidates=[dict(motif_id="m", site_pattern="top",
                   local_review_reference=dict(sha256=digest, registry_id="calc", archived_initial_POSCAR_sha256="h"))])
    records = [dict(planned_site="top", adsorbate="A", incar={"EDIFFG": "-.02"}, kmesh=[1, 1, 1],
                    files={k: dict(sha256="h") for k in ("POSCAR", "POTCAR.link")})]
    return SimpleNamespace(parent_run=tmp_path, files=tmp_path), candidate, species, {digest: receipt}, records


@pytest.mark.parametrize("change", ["result", "receipt", "source", "archived_input"])
def test_mismatched_identity_blocks_before_registry_lookup(tmp_path, change):
    args, cand, species, sources, records = assigned_inputs(tmp_path)
    if change == "result":
        cand["registry_id"] = "other"
    elif change == "receipt":
        sources[cand["receipt_sha256"]] = b'{"registry_id":"calc","calculation_id":"other"}'
    elif change == "source":
        (tmp_path / "POSCAR").write_bytes(b"changed")
    else:
        records[0]["files"]["POSCAR"]["sha256"] = "other"
    with pytest.raises(Blocked):
        specialist.collect(None, args, cand, species, sources, records)


@pytest.mark.parametrize("exists", [True, False])
def test_missing_output_never_resubmits(tmp_path, exists):
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE calculations(calculation_id)")
        db.execute("CREATE TABLE jobs(calculation_id)")
        if exists:
            db.execute("INSERT INTO calculations VALUES ('calc')")
        row = specialist.collect(db, *assigned_inputs(tmp_path))
        assert "energy" not in row
        assert bool(row["limitations"])
        if exists:
            assert "proposal" not in row
        else:
            assert row["proposal"]["authorized"] is False
            assert row["proposal"]["input_sha256"] == row["input_sha256"]
        assert not db.execute("SELECT * FROM jobs").fetchall()


def test_changed_registered_file_is_blocked():
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE jobs(calculation_id,job_record_id)")
        db.execute("INSERT INTO jobs VALUES ('c','j')")
        db.execute("CREATE TABLE files(calculation_id,job_record_id,filename,sha256)")
        db.execute("INSERT INTO files VALUES ('c','j','CONTCAR','different')")
        with pytest.raises(Blocked, match="changed Registry file"):
            registry.registry_files(db, "c", {"files": {"CONTCAR": {"sha256": "expected"}}})


def test_vasp_text_integers_and_failed_convergence(tmp_path):
    from sbq123.common.compat import activate
    activate("mkm")
    from scripts.vasp_result_gate import final_scf_status, read_incar_values
    from scripts.scientific_validation import integer_number
    incar, steps = tmp_path/"INCAR", tmp_path/"OSZICAR"
    incar.write_text("NELM=4\nEDIFF=1e-5")
    for token, expected in (("3", True), ("5", False), ("3.5", False), ("bad", False)):
        steps.write_text(f"DAV: {token} -10.0 1e-7 1e-8\n 1 F= -10.0\n")
        assert final_scf_status(steps, incar)["electronically_converged"] is expected
    incar.write_text("NELM=4.5")
    with pytest.raises(ValueError):
        read_incar_values(incar)
    with pytest.raises(ValueError):
        integer_number("4", "JSON count")


def test_unreported_coverage_cannot_compare_even_with_matching_fingerprints():
    with pytest.raises(Blocked, match="comparison conditions"):
        registry.comparison_conditions({"xc": "PBE", "coverage": None})


def test_promoted_energy_must_match_source_and_calculation():
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE results(result_id,calculation_id,source_file_id,result_name,validation_status,unit)")
        db.execute("INSERT INTO results VALUES ('r','other','out','adsorption_energy',"
                   "'accepted_compatible_adsorption_energy','eV')")
        receipt = {"source_bindings": [dict(kind="result", result_name="adsorption_energy", result_id="r", unit="eV")]}
        with pytest.raises(Blocked, match="Registry record"):
            registry.adsorption_energy(db, "calc", receipt, "out", {}, {}, {})
