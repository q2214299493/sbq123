"""Review an existing Specialist batch and append its host-checked decision to the session."""
import json
import sqlite3
import time
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_json
from . import atomistic, qualification as contract, session_store
from .atomistic_contract import assignment, source_bytes
from .contracts import Blocked, decode, identifier
from .qualification_geometry import observe
from .qualification_registry import adsorption_energy, compatibility, one, registry_files, scientific_review
from .tools import bounded_bytes

INSTRUCTIONS = """Review the supplied local adsorption models only for the specified purpose.
Return one JSON object per turn. Propose {"action":"propose","candidates":{"exact ID":
{"outcome":"scientifically_qualified|unresolved|rejected","recommendation":"one listed action"}}}.
Critique the proposal in the second turn with action critique, assumption, alternative, missing,
failure_pattern and verdict return or revise. Consider migration, missing vibrational evidence
and unequal references. No calculation, scientific promotion or authority may be requested."""


def parent_batch(args, state):
    raw = bounded_bytes(args.parent_run / "result.json")
    parent = decode(raw)
    task = state["tasks"][parent["task"]]
    execution = task["execution"]
    receipt = decode(source_bytes(args.parent_run, dict(path="receipt.json", sha256=execution["sha256"])))
    origin = "atomistic/" + sha256_bytes(raw)
    if (state["status"] != "active" or task["phase"] != "completed" or task["reconciliation_required"]
            or execution["authority"] != "operator_receipt" or execution["source_id"] != origin
            or receipt != dict(subject=parent["task"], source_id=origin, status="finished")
            or parent["session_id"] != state["session_id"] or parent["status"] != "completed"):
        raise Blocked("Expected the completed, bound Specialist task in an active session")
    doc = assignment(args.assignment, parent["assignment_sha256"], state, parent["task"])
    sources = {ref["sha256"]: source_bytes(args.assignment.parent, ref) for ref in doc["sources"].values()}
    plan = decode(sources[doc["sources"][doc["recipe"]["plan"]]["sha256"]])
    species = one(plan["species_plans"], "assigned species")
    audit = decode(sources[species["evidence"]["source_sha256"]])
    return parent, origin, species, sources, audit["records"]


def calculation_proposal(row, audit):
    return dict(kind="proposed_relaxation_only", input_sha256=row["input_sha256"], original_site=row["initial_site"],
                reconcile_calculation=row["calculation_id"], method="reviewed adsorption relaxation",
                conditions=audit["incar"], kmesh=audit["kmesh"], potential_sha256=audit["files"]["POTCAR.link"]["sha256"],
                prerequisites=["owner review of failure or absence", "Registry and scheduler duplicate check",
                               "separate execution authorization"], authorized=False)


def collect(db, args, candidate, species, sources, records):
    initial = source_bytes(args.parent_run, candidate)
    motif = one((m for m in species["candidates"] if m["motif_id"] == candidate["motif"]), "reviewed motif")
    ref = motif["local_review_reference"]
    site, calc = identifier(motif["site_pattern"]), candidate["registry_id"]
    receipt = decode(sources[candidate["receipt_sha256"]])
    if (not calc or candidate["receipt_sha256"] != ref["sha256"] or
            any(value != calc for value in (receipt["registry_id"], receipt["calculation_id"], ref["registry_id"]))):
        raise Blocked("Candidate, plan and receipt must name the same calculation")
    audit = one((r for r in records if r["planned_site"] == site and r["adsorbate"] == candidate["adsorbate"]
                 and r["files"]["POSCAR"]["sha256"] == ref["archived_initial_POSCAR_sha256"]), "archived input")
    row = dict(input_sha256=candidate["sha256"], input_path=candidate["path"], initial_site=site,
               initial_geometry=candidate["geometry"] == "validated_initial_geometry", calculation_id=calc,
               archived_input_sha256=ref["archived_initial_POSCAR_sha256"], receipt_sha256=ref["sha256"],
               evidence_files={k: v["sha256"] for k, v in audit["files"].items()}, limitations=[])
    if db.execute("SELECT 1 FROM calculations WHERE calculation_id=?", (calc,)).fetchone() is None:
        row["limitations"].append("Bound calculation absent in selected Registry; reconcile before any execution")
        row["proposal"] = calculation_proposal(row, audit)
        return row
    try:
        files, job, history = registry_files(db, calc, audit)
        conditions, fingerprint = compatibility(db, calc)
        row.update(job=job, scheduler_observations=history, final_structure=files["CONTCAR"],
                   compatibility=conditions, compatibility_fingerprint=fingerprint)
        row.update(observe(args.files / site, initial, audit, conditions))
        review, values = scientific_review(db, calc, audit)
        row["owner_review"] = review
        row["energy"] = adsorption_energy(db, calc, receipt, files["OUTCAR"]["file_id"], values, audit, conditions)
    except (Blocked, FileNotFoundError) as exc:
        row["limitations"].append(str(exc))
    if row.get("normal_completion") and (row.get("ionic_force") is False or row.get("scf_status") == "NOT_CONVERGED"
                                         or row.get("optimized_geometry") is False):
        row["proposal"] = calculation_proposal(row, audit)
    return row


def specialist(args, rows, pairs):
    payload = dict(purpose=args.purpose, candidates=rows, comparisons=pairs, actions=sorted(contract.ACTIONS))
    with atomistic.responder(args.script, args.model_config, time.monotonic()+180, INSTRUCTIONS) as answer:
        raw, _ = answer(dict(phase="propose", **payload))
        proposal = atomistic.parse_reply(raw)
        contract.check_proposal(proposal, rows)
        raw, _ = answer(dict(phase="critique", proposal=proposal, **payload))
        critique = atomistic.parse_reply(raw)
        atomistic.check_critique(critique)
        if critique["verdict"] != "return":
            raise Blocked("Critic requests revision; no qualification decision committed")
    return proposal, critique


def persist(state, result):
    key = sha256_json(result)
    history = state.setdefault("atomistic_qualifications", [])
    if not any(r["sha256"] == key for r in history):
        history.append(dict(sha256=key, decision=result))
    return key


def run(args):
    state = session_store.inspect(args.db)
    parent, origin, species, sources, audit = parent_batch(args, state)
    rows = {}
    with session_store.connection(args.registry, "ro") as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        for key, candidate in parent["candidates"].items():
            row = collect(db, args, candidate, species, sources, audit)
            row.update(contract.decision(row, args.purpose))
            rows[key] = row
    pairs = contract.comparisons(rows)
    proposal, critic = specialist(args, rows, pairs)
    result = dict(version="atomistic-qualification/1", session_id=state["session_id"], task=parent["task"],
                  parent_result=origin, assignment_sha256=parent["assignment_sha256"], purpose=args.purpose,
                  candidates=rows, pairwise_energies=pairs, proposal=proposal, critic=critic,
                  backend="scripted" if args.script else "live", execution_authorized=False)
    _, digest = session_store.update(args.db, lambda s: persist(s, result), expected=state["generation"])
    return dict(sha256=digest, **result)


def arguments(commands):
    p = commands.add_parser("qualify-atomistic", help="Review existing adsorption results and checkpoint the decision")
    for key in ("db", "assignment", "parent-run", "registry", "files"):
        p.add_argument("--"+key, required=True, type=Path)
    p.add_argument("--purpose", required=True, choices=contract.PURPOSES)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--script", type=Path)
    group.add_argument("--model-config", type=Path)


def cli(args):
    print(json.dumps(run(args), ensure_ascii=True, allow_nan=False))
    return 0
