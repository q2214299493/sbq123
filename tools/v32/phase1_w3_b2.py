"""Replay competing explanations against the frozen B2 evidence using the installed CLI."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys

# The approved W2 replay already pins and copies the freeze inventory and knows the assessment format.
W2 = runpy.run_path(str(Path(__file__).with_name("phase1_w2_b2.py")))
write = W2["write"]
evidence = W2["evidence"]


def frozen_seed(root, model, species, motif, archive, support=None):
    tag = f"{model}-{species.casefold()}"
    mapping = archive(f"{model}/generated-{species}/result.json", f"{tag}-mapping.json")
    result = json.loads((root / mapping["file"]).read_bytes())[motif]
    slab = support or archive(f"{model}/parent.vasp", f"{model}-parent.vasp")
    seed = archive(f"{model}/{result['path']}", f"{tag}.vasp")
    assert result["slab_sha256"] == slab["sha256"] and result["sha256"] == seed["sha256"]
    placement, = result["placements"]
    ids = [index + 1 for index in placement["output_indices_0based"]]
    row = W2["geometry_row"](tag, f"{species} at {motif}", ids,
                              [placement["parent_atom_output_index_0based"] + 1],
                              ["Frozen unrelaxed starting hypothesis. Energies and stability are unresolved."])
    row.update(reference="substrate", reference_map=[i + 1 for i in result["support_output_indices_0based"]],
               face="positive", approach_radius_A=0.5)
    if species == "CO2":
        carbon, = [i for i in ids if result["coordinates"][i - 1]["element"] == "C"]
        oxygen = [i for i in ids if i != carbon]
        assert {result["coordinates"][i - 1]["element"] for i in oxygen} == {"O"}
        row["angles"] = [[oxygen[0], carbon, oxygen[1]]]
    row["evidence"] = [{"kind": "geometry_hypothesis", "source": "placement",
                        "note": "Frozen B2 placement receipt"}]
    packet = W2["packet"](root, f"{tag}-packet", row,
                          {"seed": seed["file"], "substrate": slab["file"], "placement": mapping["file"]})
    return evidence(root, tag, f"Frozen {species} geometric starting input from {model}.", {},
                    [packet, seed, slab, mapping]), seed["sha256"]


def observable(scope, description, measurement=None):
    return {"scope": scope, "description": description, "measurement": measurement}


def criterion(metric, threshold, structure_sha256):
    return {"metric": metric, "comparison": "at_most", "threshold": threshold,
            "structure_sha256": structure_sha256}


def compile_case(source, root):
    archive, slab, parent, boundary = W2["frozen_inputs"](source, root)
    row = W2["geometry_row"]("ru4-support", "Ru4-contact parent", [], [],
                              ["Analogue parent, not an experimental target reconstruction."])
    support_packet = W2["packet"](root, "shared-parent-packet", row, {"seed": slab["file"]})
    support = evidence(root, "support", "Frozen parent and target evidence inventory are available.",
                       {"sample-characterized": "unmet"}, [support_packet, slab, parent, boundary])
    ch4, ch4_hash = frozen_seed(root, "ru4-contact", "CH4", "cluster-ru", archive, slab)
    ru_co2, ru_co2_hash = frozen_seed(root, "ru4-contact", "CO2", "cluster-ru", archive, slab)
    ov_co2, ov_co2_hash = frozen_seed(root, "ov-near", "CO2", "vacancy-axis-bent", archive)
    catalog = {
        "ru-primary": observable("mechanism", "Matched evidence favors Ru for first CH bond cleavage"),
        "interface-primary": observable("mechanism", "Matched evidence favors alloy and interface first CH activation"),
        "vacancy-alone": observable("mechanism", "Matched evidence favors a vacancy-only CO2 activation mechanism"),
        "synergy": observable("mechanism", "Matched evidence separates synergistic interface contributions"),
        "h-migration": observable("mechanism", "Matched barriers favor Ru-assisted H migration over alloy or interface controls"),
        "h2-recombination": observable("mechanism", "Matched barriers favor Ru-assisted H2 formation over alloy or interface controls"),
        "ch4-adsorption": observable("mechanism", "Compatible converged adsorption energies favor CH4 on Ru over matched alloy controls"),
        "co2-charge": observable("mechanism", "Matched converged density analyses favor greater CO2 charge transfer on vacancy-only controls"),
        "sample-characterized": observable("sample", "Same-specimen characterization available in the frozen inventory"),
        "ru-ch4-contact": observable("geometry", "Frozen Ru4 CH4 minimum separation is at most 2.5 A",
                                     criterion("minimum_adsorbate_lattice_A", 2.5, ch4_hash)),
        "ru-co2-bent": observable("geometry", "Frozen Ru4 CO2 O-C-O angle is at most 170 degrees",
                                   criterion("single_declared_angle_deg", 170, ru_co2_hash)),
        "ov-co2-bent": observable("geometry", "Frozen vacancy-adjacent bent seed O-C-O angle is at most 170 degrees",
                                   criterion("single_declared_angle_deg", 170, ov_co2_hash)),
    }
    records = {"support": support, "ru_ch4": ch4, "ru_co2": ru_co2, "ov_co2": ov_co2}
    return write(root, "case.json", dict(kind="scoped_research", goal="Compare exploratory B2 catalytic mechanisms",
        question="Which measured outcomes would distinguish Ru, NiFe interface and vacancy explanations?",
        tasks={}, director_budget={"parallel_slots": 2, "resource_units": 2},
        reasoning={"question_id": "B2", "observables": catalog}, evidence=records,
        planning={"requirements": {key: row["description"] for key, row in catalog.items()},
                  "dependencies": {}, "batches": [list(records)]})), list(records)


def hypothesis(key, statement, scope, predictions, conditions, assumptions):
    return dict(id=key, description=statement, scope=scope, predictions=predictions,
                falsification_conditions=conditions, assumptions=assumptions, replaces=None,
                uncertainty="Restricted to available frozen evidence; active-site populations and rates are unresolved."
                if scope == "mechanism" else "Classification applies only to the exact frozen seed.")


def hypotheses():
    return [
        hypothesis("H1", "Ru primarily promotes initial CH4 C-H activation", "mechanism",
            {"ru-primary": "met", "ru-ch4-contact": "met", "ch4-adsorption": "met",
             "h-migration": "met", "h2-recombination": "met"}, ["ru-primary"],
            ["Compare active sites at compatible coverage, cell, magnetic state and electronic method.",
             "The frozen Ru motif is only a starting geometry."]),
        hypothesis("H2", "NiFe alloy and metal-alloy interfaces are major contributors to CH4 activation", "mechanism",
            {"ru-primary": "unmet", "interface-primary": "met", "ru-ch4-contact": "met",
             "ch4-adsorption": "unmet", "h-migration": "unmet", "h2-recombination": "unmet"}, ["ru-primary"],
            ["The competing operational prediction is that Ru dominance is absent under the matched comparison.",
             "Site populations and H coverage must be comparable."]),
        hypothesis("H3", "Oxygen vacancies primarily promote CO2 activation", "mechanism",
            {"vacancy-alone": "met", "synergy": "unmet", "ov-co2-bent": "met", "co2-charge": "met"},
            ["vacancy-alone"], ["Check vacancy charge, concentration and support identity with matched controls."]),
        hypothesis("H4", "Ru, NiFe and oxide interfaces have synergistic effects", "mechanism",
            {"vacancy-alone": "unmet", "synergy": "met", "ov-co2-bent": "met", "co2-charge": "unmet",
             "sample-characterized": "met"}, ["synergy"],
            ["Use both isolated and combined controls before attributing non-additivity."]),
        hypothesis("G1", "The archived Ru4 CO2 seed is bent at the declared geometric threshold", "geometry",
            {"ru-co2-bent": "met"}, ["ru-co2-bent"], ["Use the exact frozen Ru4 seed and mapped O-C-O triple."]),
        hypothesis("G2", "The archived Ru4 CO2 seed does not meet the bending threshold", "geometry",
            {"ru-co2-bent": "unmet"}, ["ru-co2-bent"], ["Use the same frozen geometry and declared threshold."]),
    ]


def study(key, topic, targets, route, objective, *, evidence_ids=(), dependencies=(), source_id=None, cost="high"):
    return dict(id=key, observable=topic, targets=targets, route=route, objective=objective, requires=[],
                depends_on=list(dependencies), evidence=list(evidence_ids), cost=cost, resource_units=1,
                uncertainty="Qualitative cost and discrimination. No probability or rate is assumed.",
                failure_modes=["Incompatible source geometry, condition mismatch or missing owning-module evidence"],
                inputs=W2["source"](source_id) if source_id else {}, replaces=None)


def studies():
    return [
        study("ru-co2-geometry", "ru-co2-bent", ["G1", "G2"], "geometry_review", "Check the frozen Ru4 O-C-O angle",
              evidence_ids=["ru_co2"], dependencies=["shared-parent"], source_id="ru_co2", cost="low"),
        study("ru-ch4-geometry", "ru-ch4-contact", ["H1", "H2"], "geometry_review", "Check the frozen Ru4 CH4 contact",
              evidence_ids=["ru_ch4"], dependencies=["shared-parent"], source_id="ru_ch4", cost="low"),
        study("vacancy-geometry", "ov-co2-bent", ["H3", "H4"], "geometry_review", "Check the specified bent vacancy seed",
              evidence_ids=["ov_co2"], source_id="ov_co2", cost="low"),
        study("adsorption-energy", "ch4-adsorption", ["H1", "H2"], "adsorption", "Plan matched adsorption energy controls",
              dependencies=["ru-ch4-geometry"]),
        study("first-ch-path", "ru-primary", ["H1", "H2"], "transition_state", "Compare matched first C-H paths",
              dependencies=["ru-ch4-geometry"]),
        study("h-migration-path", "h-migration", ["H1", "H2"], "transition_state",
              "Plan mapped H migration hypotheses and endpoints", dependencies=["ru-ch4-geometry"]),
        study("h2-path", "h2-recombination", ["H1", "H2"], "transition_state",
              "Plan H2 recombination on matched adsorption states", dependencies=["ru-ch4-geometry"]),
        study("vacancy-controls", "vacancy-alone", ["H3", "H4"], "adsorption",
              "Plan stoichiometric and vacancy controls on compatible supports", dependencies=["vacancy-geometry"]),
        study("density-controls", "co2-charge", ["H3", "H4"], "charge_transfer",
              "Plan converged density and reference-grid comparisons", dependencies=["vacancy-geometry"]),
        study("literature-priors", "ru-primary", ["H1", "H2"], "literature_retrieval",
              "Retrieve exact-system matched-site literature before expanding computed controls", cost="low"),
        study("target-acquisitions", "sample-characterized", ["H4"], "characterization",
              "Request same-specimen characterization and reduction conditions", cost="medium"),
        study("activity-controls", "synergy", ["H3", "H4"], "experimental_measurement",
              "Request isolated and combined activity controls at matched conditions"),
        study("kinetic-test", "synergy", ["H3", "H4"], "mkm", "Plan a sensitivity comparison after rates qualify",
              dependencies=["vacancy-geometry"]),
    ]


def replay(source, root, *, remediation=False):
    root.mkdir(parents=True, exist_ok=False)
    case, order = compile_case(source, root)
    transcript = []

    def cli(action, *args):
        command = [sys.executable, "-I", "-B", "-m", "sbq123.common.research_agent", "session",
                   action, "--db", "session.sqlite3", *args]
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=90)
        doc = json.loads(result.stdout)
        transcript.append({"action": action, "args": args, "exit_code": result.returncode, "receipt": doc})
        if result.returncode:
            raise ValueError((action, doc, result.stderr))
        return doc

    def step(name, doc):
        ref = write(root, name + ".json", doc)
        return cli("step", "--message", ref["file"])["result"]

    try:
        cli("create", "--case", case["file"], "--scope", "Frozen B2 Ru/NiMgFe-MMO")
        for item in order:
            cli("add-evidence", "--id", item)
        parent = W2["task"]("shared-parent", "Review the shared frozen Ru4 configuration", "review_geometry",
                            evidence_ids=["support"], inputs=W2["source"]("support"))
        step("parent-plan", dict(type="task_plan", reason="Check the existing shared parent", tasks=[parent]))
        cli("run", "--timeout-seconds", "30")
        opened = step("hypotheses", dict(type="hypothesis_review", reason="Compare matched CH4 and CO2 explanations",
                                        hypotheses=hypotheses(), investigations=studies()))
        assert opened["decision"]["investigation"] == "ru-co2-geometry"
        before = cli("inspect")
        for key in ("ru-co2-geometry", "ru-ch4-geometry", "vacancy-geometry"):
            selected = step("select-" + key, {"type": "investigate", "id": None})
            assert selected["created"] == [key], selected
        cli("run", "--timeout-seconds", "30")
        for key in ("adsorption-energy", "first-ch-path", "h-migration-path", "h2-path",
                    "vacancy-controls", "density-controls", "kinetic-test"):
            step("stage-" + key, {"type": "investigate", "id": key})
        cli("resume")
        final = cli("inspect")
        current = final["reasoning"]
        outcomes = {key: h["status"] for key, h in current["hypotheses"].items()}
        assert outcomes == {"G1": "falsified", "G2": "supported", "H1": "unresolved", "H2": "unresolved",
                            "H3": "unresolved", "H4": "unresolved"}, outcomes
        ranked = {row["id"]: row for row in current["ranking"]}
        results = {key: ranked[key]["test"] for key in ("ru-co2-geometry", "ru-ch4-geometry", "vacancy-geometry")}
        assert all(row["status"] == "TEST_EXECUTED" and "observation" in row for row in results.values()), results
        pending = final["director_plan"]["authorization_pending"]
        assert len(pending) == 7 and all("attempts" not in final["tasks"][key] for key in pending)
        assert current["decision"]["action"] == "request_information"
        assert current["decision"]["recommended_followup"] == "literature-priors"
        assert current["current_is_recorded"]
        summary = dict(initial=before["reasoning"]["decision"], final=current["decision"], hypotheses=outcomes,
                       results=results, production=pending, version=current["recorded_version"])
        write(root, "b2-summary.json", summary)
        write(root, "final-inspect.json", final)
        if remediation:
            summary["remediation"] = check_remediation(root, cli, step, final)
            write(root, "remediation-summary.json", summary["remediation"])
        print(json.dumps(summary, indent=2))
    finally:
        write(root, "transcript.json", transcript)


def evidence_tests(snapshot):
    return {row["id"]: row["test"] for row in snapshot["reasoning"]["ranking"]}


def all_production_pending(state, before):
    expected = before["director_plan"]["authorization_pending"]
    assert len(expected) == 7 and state["director_plan"]["authorization_pending"] == expected
    assert all("attempts" not in state["tasks"][name] for name in expected)
    return expected


def check_remediation(root, cli, step, before):
    current = before["reasoning"]
    h4 = current["hypotheses"]["H4"]
    assert h4["critique"] == "INSUFFICIENT_EVIDENCE"
    assert h4["out_of_scope_mismatches"]["sample-characterized"][0]["source"] == "support"
    old_tests = evidence_tests(before)
    original = old_tests["ru-ch4-geometry"]
    retained = {name: old_tests[name] for name in ("ru-ch4-geometry", "ru-co2-geometry", "vacancy-geometry")}
    proof = before["tasks"]["ru-ch4-geometry"]["director"]["investigation"]
    original_h1 = next(item for item in hypotheses() if item["id"] == "H1")
    h1 = dict(original_h1, id="H1_v2", replaces="H1",
              description="Ru primarily promotes initial CH4 C-H activation under explicitly matched H coverage")
    prior_literature = next(item for item in studies() if item["id"] == "literature-priors")
    literature = dict(prior_literature, id="literature-priors-v2", targets=["H1_v2", "H2"], replaces="literature-priors")
    step("revise-H1", dict(type="hypothesis_review", reason="Clarify matched H-coverage requirement",
                           hypotheses=[h1], investigations=[literature]))
    revised = cli("inspect")
    current = revised["reasoning"]
    assert current["hypotheses"]["H1"]["status"] == "superseded"
    assert current["hypotheses"]["H2"]["status"] == "unresolved"
    assert original["observation"] in current["hypotheses"]["H2"]["supporting_evidence"]["ru-ch4-contact"]
    assert original["observation"] in current["hypotheses"]["H1_v2"]["supporting_evidence"]["ru-ch4-contact"]
    assert revised["tasks"]["ru-ch4-geometry"]["director"]["investigation"] == proof
    assert all(evidence_tests(revised)[name] == old for name, old in retained.items())
    assert current["decision"]["recommended_followup"] == "literature-priors-v2"

    followup = study("ru-ch4-reassessment", "ru-ch4-contact", ["H1_v2", "H2"], "geometry_review",
                     "Read the same frozen contact under the revised H1 comparison",
                     evidence_ids=["ru_ch4"], dependencies=["ru-ch4-geometry"], source_id="ru_ch4", cost="low")
    step("follow-up-plan", dict(type="hypothesis_review", reason="Bind a test to the revised prediction identities",
                                hypotheses=[], investigations=[followup]))
    step("select-follow-up", {"type": "investigate", "id": followup["id"]})
    cli("run", "--timeout-seconds", "30")
    after = cli("inspect")
    after_tests = evidence_tests(after)
    fresh = after_tests["ru-ch4-reassessment"]
    assert fresh["status"] == "TEST_EXECUTED" and fresh["observation"]["measurement"] == original["observation"]["measurement"]
    assert all(after_tests[name] == old for name, old in retained.items())
    assert after["reasoning"]["decision"]["action"] == "request_information"
    assert after["reasoning"]["decision"]["recommended_followup"] == "literature-priors-v2"
    pending = all_production_pending(after, before)
    write(root, "post-revision-inspect.json", after)

    # Change only the disposable replay copy and put the original bytes back even on failure.
    seed = root / "ru4-contact-ch4.vasp"
    data = seed.read_bytes()
    try:
        seed.write_bytes(data + b"\n")
        tampered = cli("inspect")
        observed = evidence_tests(tampered)
        assert observed["ru-ch4-geometry"]["status"] == observed["ru-ch4-reassessment"]["status"] == "TEST_STALE"
        assert observed["ru-co2-geometry"] == retained["ru-co2-geometry"]
        assert observed["vacancy-geometry"] == retained["vacancy-geometry"]
        assert tampered["reasoning"]["observations"]["ru-ch4-contact"] == []
        assert tampered["reasoning"]["decision"]["action"] == "request_current_evidence"
        assert tampered["reasoning"]["decision"]["recommended_followup"] is None
        all_production_pending(tampered, before)
    finally:
        seed.write_bytes(data)
    restored = cli("inspect")
    assert restored["reasoning"]["current_is_recorded"]
    assert restored["reasoning"] == after["reasoning"]
    return {"retained_tests": retained, "original_hypothesis_binding": proof, "fresh": fresh,
            "after_replacement": after["reasoning"]["decision"], "production": pending,
            "tampered_statuses": {name: row["status"] for name, row in observed.items()},
            "tampered_decision": tampered["reasoning"]["decision"],
            "restored_source_sha256": W2["digest"](seed.read_bytes())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frozen_science", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--remediation", action="store_true", help="Exercise hypothesis revision and stale-source recovery")
    args = parser.parse_args()
    replay(args.frozen_science.resolve(strict=True), args.output.resolve(), remediation=args.remediation)
