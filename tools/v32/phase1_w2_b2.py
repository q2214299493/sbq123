"""Replay the frozen Benchmark B2 inputs through the installed Director CLI."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

FREEZE_SHA256 = "3afaf89fa092ea653a5dcc77b2e0bb58f33685487b6f6e44284c588ca912a580"
SUPPORT = "ru4-contact"
ROLES = {"review_geometry": "atomistic_strategy", "prepare_atomistic": "atomistic_strategy",
         "calculate_atomistic": "atomistic_strategy", "compare_mechanisms": "mechanism_literature",
         "review_kinetics": "kinetics_discovery"}


def digest(data):
    return sha256(data).hexdigest()


def write(root, name, item):
    raw = json.dumps(item, indent=2, ensure_ascii=True, allow_nan=False).encode("utf-8") + b"\n"
    (root / name).write_bytes(raw)
    return {"file": name, "sha256": digest(raw)}


def frozen_inputs(source, root):
    raw = (source / "freeze.json").read_bytes()
    assert digest(raw) == FREEZE_SHA256, "Frozen B2 inventory changed"
    inventory = json.loads(raw)
    (root / "freeze.json").write_bytes(raw)

    def archive(name, alias=None):
        data = (source / name).read_bytes()
        expected = inventory[name]
        assert digest(data) == expected, name
        path = alias or name.rsplit("/", 1)[-1]
        (root / path).write_bytes(data)
        return {"file": path, "sha256": expected, "origin": "B2 frozen science/" + name}

    support = archive(f"{SUPPORT}/parent.vasp", "frozen-parent.vasp")
    parent_receipt = archive(f"{SUPPORT}/parent.json", "frozen-parent.json")
    boundary = archive("evidence-boundary.json")
    parent = json.loads((root / parent_receipt["file"]).read_bytes())
    assert parent["parent"]["sha256"] == support["sha256"]
    return archive, support, parent_receipt, boundary


def evidence(root, name, text, findings, sources):
    return write(root, name + ".json", {"kind": "scoped_research", "text": text,
                                       "findings": findings, "sources": sources})


def packet(root, key, row, files):
    ref = write(root, key + ".json", {"schema": "structure-assessment/1", "row": row, "sources": files})
    return dict(ref, origin="Work Item 2 review request over frozen coordinates")


def geometry_row(key, motif, adsorbate, support, questions):
    return {"id": key, "motif": motif, "structure": "seed", "structure_kind": "slab",
            "format": "vasp", "pbc": [True, True, False], "representation": "coordinates",
            "support": support, "adsorbate": adsorbate, "minimum_separation_A": 0.8,
            "questions": questions}


def compile_cases(source, root):
    archive, slab, parent, boundary = frozen_inputs(source, root)
    shared = geometry_row("ru4-support", "frozen Ru4 contact substrate", [], [],
                          ["Target sample phase and interface geometry remain unresolved."])
    shared_packet = packet(root, "shared-packet", shared, {"seed": slab["file"]})
    documents = {"support": evidence(root, "support", "The frozen Ru4 contact substrate is available.",
                                      {"seed_inventory": "met", "mechanism_basis": "unknown"},
                                      [shared_packet, slab, parent, boundary])}
    for species in ("CH4", "CO2"):
        name = species.casefold()
        mapping = archive(f"{SUPPORT}/generated-{species}/result.json", f"frozen-{name}-mapping.json")
        placement = json.loads((root / mapping["file"]).read_bytes())["cluster-ru"]
        seed = archive(f"{SUPPORT}/{placement['path']}", f"frozen-{name}.vasp")
        assert placement["sha256"] == seed["sha256"] and placement["slab_sha256"] == slab["sha256"]
        fragment, = placement["placements"]
        adsorbate = [index + 1 for index in fragment["output_indices_0based"]]
        support = [fragment["parent_atom_output_index_0based"] + 1]
        row = geometry_row(f"{name}-seed", f"{species} on Ru4 cluster", adsorbate, support,
                           ["Frozen unrelaxed starting hypothesis. Stability and energies are unresolved."])
        row.update(reference="substrate", reference_map=[index + 1 for index in placement["support_output_indices_0based"]],
                   face="positive", approach_radius_A=0.5)
        if species == "CO2":
            # The frozen mapping orders the adsorbate C, O, O. Measure O–C–O from unchanged coordinates.
            atom_symbols = [placement["coordinates"][i - 1]["element"] for i in adsorbate]
            assert atom_symbols == ["C", "O", "O"], atom_symbols
            row["angles"] = [[adsorbate[1], adsorbate[0], adsorbate[2]]]
        row["evidence"] = [{"kind": "geometry_hypothesis", "source": "mapping",
                            "note": "Frozen B2 placement and indexing receipt for the unrelaxed hypothesis."}]
        request_sources = {"seed": seed["file"], "substrate": slab["file"], "mapping": mapping["file"]}
        source_refs = [seed, slab, mapping]
        good = packet(root, f"{name}-packet", row, request_sources)
        if species == "CH4":
            bad = packet(root, "ch4-bad-packet", dict(row, adsorbate=[0, *adsorbate[1:]]), request_sources)
            documents["ch4_initial"] = evidence(root, "ch4-initial", "Controlled zero-index mapping fault.",
                                               {"ch4_mapping": "unknown"}, [bad, *source_refs])
            updated = evidence(root, "ch4-corrected", "Admit the valid one-based mapping from the frozen B2 receipt.",
                               {"ch4_mapping": "met"}, [good, *source_refs])
        else:
            documents["co2_seed"] = evidence(root, "co2-seed", "Frozen CO2 coordinates and associated mapping.",
                                             {}, [good, *source_refs])
    intake = write(root, "ch4-intake.json", {"schema_version": 1, "reaction_id": "b2-ch4-first-ch", "records": []})
    documents["kinetics"] = evidence(root, "kinetics", "B2 has no admitted kinetic or thermochemistry records.",
                                      {}, [dict(intake, origin="W2 intake inventory of missing B2 records")])
    case = dict(kind="scoped_research", goal="Coordinate Benchmark B2 CH4 and CO2 preparation",
                question="Which existing B2 inputs are usable and what blocks production validation?",
                tasks={}, director_budget={"parallel_slots": 2, "resource_units": 2},
                planning={"requirements": {"seed_inventory": "Frozen substrate inventory",
                                            "ch4_mapping": "Mapped CH4 adsorption configuration",
                                            "mechanism_basis": "Evidence of the actual reaction mechanism",
                                            "validated_endpoints": "Relaxed, compatible, atom-mapped reaction endpoints"},
                          "dependencies": {}, "batches": [list(documents)]},
                evidence=documents)
    initial = write(root, "case.json", case)
    case["evidence"] = dict(documents, ch4_corrected=updated)
    case["planning"]["batches"].append(["ch4_corrected"])
    return initial, write(root, "case-extended.json", case), list(documents)


def task(key, objective, method, *, dependencies=(), evidence_ids=(), requirements=(), inputs=None, replaces=None):
    return dict(id=key, objective=objective, method=method, role=ROLES[method], depends_on=list(dependencies),
                evidence=list(evidence_ids), requirements=list(requirements), outputs=["report"], priority=1,
                resource_units=1, reason="Coordinate B2 frozen non-production inputs", replaces=replaces,
                inputs=inputs or {})


def source(key):
    return {"source": {"evidence": key, "artifact": 1}}


def propose(root, log, name, tasks):
    write(root, name + ".json", {"type": "task_plan", "reason": "Coordinate B2 CH4 and CO2",
                                "tasks": tasks})
    return log("step", "--message", name + ".json")["result"]


def initial_tasks():
    return [
        task("parent", "Review the shared Ru4 contact substrate", "review_geometry", evidence_ids=["support"],
             requirements=["seed_inventory"], inputs=source("support")),
        task("mechanism", "Assess whether the known evidence resolves the mechanisms", "compare_mechanisms",
             evidence_ids=["support"], inputs={"focus": ["mechanism_basis"]}),
        task("ch4_initial", "Review the CH4 adsorption mapping", "review_geometry", dependencies=["parent"],
             evidence_ids=["ch4_initial"], inputs=source("ch4_initial")),
        task("co2_geometry", "Review the frozen CO2 adsorption seed", "review_geometry", dependencies=["parent"],
             evidence_ids=["co2_seed"], inputs=source("co2_seed")),
        task("ch4_adsorption", "Prepare CH4 adsorption calculation checklist", "prepare_atomistic",
             dependencies=["ch4_initial", "mechanism"], inputs={"operation": "adsorption"}),
        task("co2_adsorption", "Prepare CO2 adsorption calculation checklist", "prepare_atomistic",
             dependencies=["co2_geometry"], inputs={"operation": "adsorption"}),
        task("ch4_activation", "Prepare first CH bond activation study", "prepare_atomistic",
             dependencies=["ch4_initial", "ch4_adsorption"], inputs={"operation": "activation"}),
        task("ch4_ts_plan", "Plan the first CH4 C–H transition-state calculation", "prepare_atomistic",
             dependencies=["ch4_initial", "ch4_activation"], inputs={"operation": "transition_state"}),
        task("co2_activation", "Prepare CO2 activation analysis", "prepare_atomistic",
             dependencies=["co2_geometry", "co2_adsorption", "mechanism"], inputs={"operation": "activation"}),
        task("co2_charge", "Plan CO2 charge-transfer analysis", "prepare_atomistic",
             dependencies=["co2_geometry", "co2_activation"], inputs={"operation": "charge_transfer"}),
        task("ch4_kinetics", "Inventory prerequisites for the first CH activation kinetic handoff", "review_kinetics",
             dependencies=["ch4_ts_plan"], evidence_ids=["kinetics"], inputs=source("kinetics")),
        task("ch4_vasp", "Intend CH4 adsorption DFT", "calculate_atomistic", dependencies=["ch4_adsorption"]),
        task("co2_vasp", "Intend CO2 adsorption DFT", "calculate_atomistic", dependencies=["co2_adsorption"]),
        task("ch4_neb", "Intend CH4 first C–H transition-state refinement", "calculate_atomistic",
             dependencies=["ch4_ts_plan"], requirements=["validated_endpoints"]),
        task("co2_density", "Intend CO2 charge-density calculations", "calculate_atomistic", dependencies=["co2_charge"]),
    ]


def replay(source_dir, root):
    root.mkdir(parents=True, exist_ok=False)
    initial, amended, ids = compile_cases(source_dir, root)
    events = []

    def cli(action, *args, code=0):
        command = [sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent", "session",
                   action, "--db", "research.sqlite3", *args]
        process = subprocess.run(command, cwd=root, timeout=120, capture_output=True, text=True)
        event = {"action": action, "arguments": args, "exit_code": process.returncode,
                 "stdout": process.stdout, "stderr": process.stderr}
        events.append(event)
        if process.returncode != code:
            raise ValueError(event)
        return json.loads(process.stdout)

    try:
        cli("create", "--case", initial["file"], "--scope", "Ru/NiMgFe-MMO, frozen Benchmark B2")
        for key in ids:
            cli("add-evidence", "--id", key)
        planned = propose(root, cli, "director-initial", initial_tasks())
        assert planned["parallel_now"] == ["mechanism", "parent"]
        wave_one = cli("run", "--timeout-seconds", "30")["result"]
        first = cli("inspect")
        rejected = first["tasks"]["ch4_initial"]["attempts"][0]["result"]
        assert rejected["failure"]["category"] == "invalid_input"
        assert rejected["output_validation_status"] == "NOT_EVALUATED"
        assert not rejected["artifacts"]
        assert first["tasks"]["ch4_adsorption"]["status"] == "blocked"
        assert first["tasks"]["co2_charge"]["phase"] == "completed"
        cli("pause")
        cli("resume")
        cli("add-evidence", "--case", amended["file"])
        cli("add-evidence", "--id", "ch4_corrected")
        propose(root, cli, "director-reassessment", [
            task("ch4_geometry", "Review corrected frozen CH4 mapping", "review_geometry",
                 dependencies=["parent"], evidence_ids=["ch4_corrected"], requirements=["ch4_mapping"],
                 inputs=source("ch4_corrected"), replaces="ch4_initial")])
        wave_two = cli("run", "--timeout-seconds", "30")["result"]
        final = cli("inspect")
        rows = final["tasks"]
        assert rows["ch4_initial"]["phase"] == "superseded"
        assert rows["ch4_adsorption"]["depends_on"] == ["ch4_geometry", "mechanism"]
        assert all(rows[key]["phase"] == "completed" for key in
                   ("parent", "ch4_geometry", "co2_geometry", "mechanism", "ch4_adsorption", "co2_adsorption",
                    "ch4_activation", "ch4_ts_plan", "co2_activation", "co2_charge", "ch4_kinetics"))
        assert set(final["director_plan"]["authorization_pending"]) == {"ch4_vasp", "co2_vasp", "ch4_neb", "co2_density"}
        assert all("attempts" not in rows[key] for key in final["director_plan"]["authorization_pending"])
        assert rows["ch4_neb"]["missing_inputs"] == {"validated_endpoints": "unknown"}
        assert rows["ch4_kinetics"]["attempts"][0]["result"]["data"]["inputs_complete"] is False
        for species in ("ch4", "co2"):
            row = rows[species + "_geometry"]
            mapping = root / f"frozen-{species}-mapping.json"
            assert row["attempts"][0]["result"]["source_hashes"][mapping.name] == digest(mapping.read_bytes())
        assert all(result["scientific_status"] != "VALIDATED" for row in rows.values()
                   for attempt in row.get("attempts", []) if (result := attempt["result"]))
        phases = {key: row["status"] for key, row in rows.items()}
        summary = dict(first=wave_one, second=wave_two, final=phases, plan_version=final["plan_version"],
                       session_id=final["session_id"], scientific_status="NOT_EVALUATED",
                       production="AWAITING_APPROVAL")
        write(root, "final-inspect.json", final)
        write(root, "b2-summary.json", summary)
        print(json.dumps(summary, indent=2))
    finally:
        write(root, "cli-transcript.json", events)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frozen_science", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    replay(options.frozen_science.resolve(strict=True), options.output.resolve())
