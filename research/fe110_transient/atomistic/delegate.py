"""Bind the two published local gate decisions to the existing Director task.

Transport is an explicit operator-authored replay. The installed Specialist still
verifies every source, enforces the turn budget and writes the session receipt.
"""
import argparse
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

from sbq123.common.research_agent import atomistic, session
from sbq123.common.artifacts.artifact_io import sha256_bytes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("session", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    task = "atomistic"
    state = session.inspect(args.session)
    args.out.mkdir(parents=True, exist_ok=False)
    root = args.workspace / "calculations/fe110_co_dissociation_neb_20260718/diagnostics"
    raw = {
        "slab": args.workspace / "calculations/true_fe110_clean_20260629/results/job_9557161/CONTCAR",
        "plan": args.workspace / "outputs/fe110_co_site_generation_20261118_204712/plan.json",
        "direct": root / "formal_barrier_sigma0p20_20260807/formal_barrier_manifest.json",
        "frequency": root / "vfa_diagnostic_from_dimer9656664_co_only_20260805/vfa_scope_review.json",
    }
    sources = {}
    for key, origin in raw.items():
        file = args.out / (key + ".source")
        shutil.copyfile(origin, file)
        sources[key] = {"path": file.name, "sha256": sha256_bytes(file.read_bytes())}
    direct = json.loads(raw["direct"].read_bytes())
    scope = json.loads(raw["frequency"].read_bytes())
    assert direct["status"] == "accepted_compatible_final_energy"
    assert scope["scope_convergence_status"] == "needs_confirmation"
    assert sources["slab"]["sha256"] == "3337ad4e89a2719551035fadbd5082a60c12cafcadc14748d8b48a198379109d"
    cards = {
        "direct_electronic": {"source": "direct", "claims": {}, "polarity": "support",
                              "note": "Reuse accepted electronic-only IS/TS/FS on the Fe45 branch."},
        "frequency_limit": {"source": "frequency", "claims": {}, "polarity": "contradict",
                            "note": "Direct TS C/O-only Hessian scope convergence is still unresolved for rate theory."},
    }
    assignment = dict(version="atomistic-assignment/1", session_id=state["session_id"], task=task,
                      fingerprint=state["tasks"][task]["fingerprint"], sources=sources, cards=cards,
                      recipe={"slab": "slab", "plan": "plan", "surface_family": "Fe110"})
    assignment_file = args.out / "assignment.json"
    digest = atomistic.save(assignment_file, assignment)
    script = args.out / "turns_requested.json"
    atomistic.save(script, [
        {"action": "read", "ids": list(cards)},
        {"action": "request", "missing": ["Matched stable-state Hessians and active-set review",
                                           "Mapped coadsorbed CHO endpoints for HCO and COH"],
         "authorization": ["Owner review of finite-difference input drafts before new calculations"]},
    ])
    atomistic.run(SimpleNamespace(db=args.session, task=task, out=args.out / "run", assignment=assignment_file,
                                  sha256=digest, script=script, model_config=None, command="delegate-atomistic",
                                  max_turns=2, max_actions=1, timeout_seconds=60))
    result = json.loads((args.out / "run/result.json").read_bytes())
    assert result["status"] == "authorization_required" and result["turns"] == 2
    print(result["status"], result["backend"], result["turns_sha256"])


if __name__ == "__main__":
    main()
