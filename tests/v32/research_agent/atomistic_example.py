"""Prepare a bounded Director assignment from the existing reviewed Fe(110) dossier."""
import argparse
import json
from pathlib import Path

from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import session, session_commands
from sbq123.common.research_agent.atomistic import command, save
from sbq123.common.research_agent.atomistic_contract import MODEL_FIELDS

CASES = Path(__file__).parent / "fixtures/adaptive"
OBJECTIVE = "Compare reviewed CO adsorption precursor models for Fe(110) dissociation planning."


def prepare(workspace, out):
    out.mkdir(parents=True, exist_ok=False)
    plan_dir = workspace / "outputs/fe110_co_site_generation_20261118_204712"
    plan_file = plan_dir / "plan.json"
    plan = json.loads(plan_file.read_bytes())
    row = plan["species_plans"][0]
    sites = json.loads((plan_dir / "sites.json").read_bytes())
    sources = {}
    provenance = {}

    def bind(key, file, expected=None):
        data = file.read_bytes()
        digest = sha256_bytes(data)
        if expected and digest != expected:
            raise ValueError("Original reviewed source changed: " + key)
        dest = key + ".source"
        (out / dest).write_bytes(data)
        sources[key] = {"path": dest, "sha256": digest}
        provenance[key] = {"workspace_relative": file.relative_to(workspace).as_posix(), "sha256": digest}

    bind("clean_slab", workspace / sites["source_structure"].replace("\\", "/"), row["evidence"]["clean_slab_sha256"])
    bind("reviewed_plan", plan_file)
    bind("calculation_audit", workspace / row["evidence"]["source_path"], row["evidence"]["source_sha256"])
    cards = {
        "slab": {"source": "clean_slab", "polarity": "support",
                 "claims": {"catalyst_identity": "bcc alpha-Fe slab model", "crystal_structure_reference": "clean_slab",
                            "surface_orientation": "(110)", "structure_provenance": "Clean relaxed slab from job 9557161"},
                 "note": "The registered structure is a five-layer 3x3 slab. Its label identifies the modeled facet only."},
        "plan": {"source": "reviewed_plan", "polarity": "support",
                 "claims": {"adsorbates": "CO", "calculation_purpose": OBJECTIVE,
                            "active_site_description": "Surface Fe sites for carbon-bound CO"},
                 "note": "The reviewed local plan contains three C-bound starting motifs. No global minimum is claimed."},
    }
    comparisons = {}
    for i, motif in enumerate(row["candidates"], 1):
        key = "motif" + str(i)
        ref = motif["local_review_reference"]
        bind(key, workspace / ref["receipt_path"], ref["sha256"])
        cards[key] = {"source": key, "claims": {}, "polarity": "support",
                      "note": f"Registry receipt for the reviewed {motif['site_pattern']} starting model; no barrier is supplied."}
        comparisons[f"{plan['surface_name']}_{motif['motif_id']}_{i:04d}"] = (
            f"Compare the {motif['site_pattern']} C-bound precursor against the other reviewed motifs; "
            "different local coordination warrants keeping this candidate for owner review.")
    save(out / "provenance.json", provenance)
    db = out / "session.db"
    case = json.loads((CASES / "missing.json").read_bytes())
    case["goal"] = OBJECTIVE
    record = (CASES / "records/intake.json").read_bytes()
    (out / "intake.json").write_bytes(record)
    case["evidence"]["intake"]["file"] = "intake.json"
    save(out / "case.json", case)
    state = session.create(db, out / "case.json", "Planning prototype with local geometry only")
    session_commands.apply(db, command("message", session.read_request("intake"), "Read synthetic session intake"))
    task = dict(id="precursor_models", objective=OBJECTIVE, scope="Compare precursor candidates; dissociation unresolved",
                method="atomistic_strategy", conditions={}, evidence=["intake"], depends_on=[], requirements=[])
    session_commands.apply(db, command("add-task", task, "Director selects the atomistic capability"))
    state, _ = session_commands.apply(db, command("transition", {"task": task["id"], "to": "ready", "calculation_id": None},
                                                 "Authorize local initial-geometry analysis"))
    doc = dict(version="atomistic-assignment/1", session_id=state["session_id"], task=task["id"],
               fingerprint=state["tasks"][task["id"]]["fingerprint"], sources=sources, cards=cards,
               recipe=dict(slab="clean_slab", plan="reviewed_plan", surface_family=sites["surface_family"]))
    digest = save(out / "assignment.json", doc)
    model = {k: {"status": "unknown", "value": None, "basis": []} for k in MODEL_FIELDS}
    for key, card in cards.items():
        for field, value in card["claims"].items():
            model[field] = {"status": "documented", "value": value, "basis": [key]}
    model["active_site_hypothesis"] = {"status": "hypothesis", "value": "Alternative Fe coordination may affect precursor reactivity.",
                                      "basis": ["plan"]}
    spec = dict(version="CatalystModelSpec/1", model=model, supporting_evidence=list(cards), contradicting_evidence=[],
                unresolved_fields=[k for k, v in model.items() if v["status"] != "documented"],
                candidate_models=[{"id": k, "comparison": v} for k, v in comparisons.items()])
    messages = [{"action": "read", "ids": list(cards)}, {"action": "generate"},
                {"action": "propose", "spec": spec, "plan": ["Retain the three initial geometries for comparison."],
                 "discoveries": ["Three distinct carbon-bound models passed the initial geometry checks."]},
                {"action": "critique", "assumption": "The modeled slab may differ from the working surface.",
                 "alternative": "Compare bridge coordination with the top-bound precursor.",
                 "missing": "No evidence establishes a dissociation path or barrier for this batch.",
                 "failure_pattern": "Relaxation may merge motifs or dissociate CO.", "verdict": "return"}]
    save(out / "script.json", messages)
    return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    print(prepare(args.workspace.resolve(), args.new_directory.resolve()))
