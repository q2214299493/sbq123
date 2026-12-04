"""Bounded model construction, scientific scope, provenance and structural checks."""
import copy
import json
import os
from io import BytesIO, StringIO
from types import SimpleNamespace

import numpy as np
import pytest
from ase import Atoms
from ase.io import read, write
from jsonschema import ValidationError
from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import construction as c
from sbq123.common.research_agent.atomistic_contract import assignment, source_bytes
from sbq123.common.research_agent.construction_geometry import (
    construct, inspect_geometry, parameters, read_bulk, reviewed_adsorption, slab_from_bulk,
)
from sbq123.common.research_agent.contracts import Blocked


@pytest.fixture
def crystal():
    # Synthetic ordered cell for testing geometry mechanics only.
    return Atoms("FeC", positions=[[0, 0, 0], [1.4, 1.4, 1.4]], cell=[3.1, 3.2, 3.3], pbc=True)


def poscar(atoms):
    buf = StringIO()
    write(buf, atoms, format="vasp", direct=True)
    return buf.getvalue().encode()


def catalog(raw):
    card = dict(source="record", kind="observed", polarity="support", claims={"active_phase":"candidate A"},
                note="Synthetic structure record", locator="local:test")
    return dict(version="atomistic-construction/1", session_id="session", task="models", fingerprint="test-binding",
                sources={"record":dict(path="bulk.vasp",sha256=sha256_bytes(raw))},cards={"bulk":card},
                recipe=dict(bulks={"source":dict(card="bulk",format="vasp",family="iron_carbide",pair=["Fe","C"])},
                            placement=None))


def test_construction_delegation_retains_reviewed_and_unreviewed_hypotheses(tmp_path, crystal):
    from adaptive_examples import FIXTURES, script
    from sbq123.common.research_agent import atomistic, session, session_commands

    db = tmp_path / "session.db"
    session.create(db, FIXTURES / "contradictory.json", "surface study")

    def apply(op, args):
        session_commands.apply(db, atomistic.command(op, args, "Synthetic delegation test"))

    for message in script("contradictory"):
        apply("message", message)
    before_review = session.inspect(db)
    apply("reject-hypothesis", dict(task="path", hypothesis="compatible", reviewer="operator",
                                   reason="Retire this explanation", evidence=["crosscheck"]))
    apply("add-task", dict(id="models", objective="Compare models", method="atomistic_strategy", scope="surface study",
                           conditions={}, evidence=[], depends_on=[], requirements=[]))
    apply("transition", dict(task="models", to="ready", calculation_id=None))
    reviewed = session.inspect(db)
    raw = poscar(crystal)
    assignment = catalog(raw)
    assignment.update(session_id=reviewed["session_id"], fingerprint=reviewed["tasks"]["models"]["fingerprint"])
    (tmp_path / "bulk.vasp").write_bytes(raw)
    digest = atomistic.save(tmp_path / "assignment.json", assignment)
    atomistic.save(tmp_path / "script.json", [dict(action="read", ids=["bulk"])])
    out = tmp_path / "run"
    atomistic.run(SimpleNamespace(command="construct-atomistic", db=db, task="models", out=out,
                                  assignment=tmp_path / "assignment.json", sha256=digest, script=tmp_path / "script.json",
                                  model_config=None, max_turns=1, max_actions=1, timeout_seconds=30))

    turn, = json.loads((out / "turns.json").read_bytes())
    delivered = turn["input"]["assignment"]["hypotheses"]
    expected = {key: row["decision"]["hypotheses"] for key, row in reviewed["tasks"].items() if "decision" in row}
    assert delivered == expected
    hypothesis = delivered["path"]["compatible"]
    assert (hypothesis["status"], hypothesis["evidence_status"]) == ("rejected", "contested")
    assert hypothesis["supporting"] == ["review"] and hypothesis["contradicting"] == ["crosscheck"]
    assert delivered["conditions"] == before_review["tasks"]["conditions"]["decision"]["hypotheses"]
    historical = session.inspect(db, version=before_review["plan_version"])
    assert historical["tasks"]["path"]["decision"] == before_review["tasks"]["path"]["decision"]


@pytest.mark.parametrize("hkl,cut", [([0,0,0],0),([0,2,0],0),([1,True,0],0),([0,1],0),([1,0,0],1.5)])
def test_invalid_plane_or_termination(hkl, cut):
    with pytest.raises(ValueError):
        parameters(hkl, cut)


@pytest.mark.parametrize("hkl", [[1,0,0],[1,1,1],[-1,1,0]])
def test_slab_orientation_composition_vacuum_and_contacts(crystal,hkl):
    slab, info = slab_from_bulk(crystal, hkl, 0)
    assert len(slab) == len(crystal)*3
    assert list(slab.pbc) == [True,True,False]
    assert info["in_plane_area_A2"]*info["plane_spacing_A"] == pytest.approx(crystal.get_volume())
    assert np.dot(info["input_normal"],np.array(hkl) @ crystal.cell.reciprocal()) > 0
    assert inspect_geometry(slab,["Fe","C"])["scientific_qualification"] == "unresolved"


def test_distinct_terminations_and_unsupported_second_gap(crystal):
    _,a=slab_from_bulk(crystal,[0,0,1],0)
    _,b=slab_from_bulk(crystal,[0,0,1],1)
    assert a["fractional_cut"] != b["fractional_cut"]
    with pytest.raises(ValueError, match="second"):
        slab_from_bulk(crystal[:1],[0,0,1],1)


@pytest.mark.parametrize("count",[257,384,385])
def test_constructed_geometry_budget_through_parsing_mapping_and_assessment(tmp_path,count):
    from sbq123.common.research_agent.configuration_geometry import measure,structure
    from sbq123.common.research_agent.experimental_models import export,validate_geometry

    lattice = Atoms("Fe"*count,positions=np.array(list(np.ndindex(8,8,7)))[:count]*2.5,
                    cell=[20,20,31],pbc=[True,True,False])
    raw = poscar(lattice)
    if count > 384:
        with pytest.raises(ValueError,match="384"):
            structure(raw,"vasp",[True,True,False])
        with pytest.raises(Blocked):
            validate_geometry(lattice)
        return
    if count == 384:
        from ase.build import bulk
        parent = bulk("Fe","bcc",a=2.86,cubic=True).repeat((4,4,4))
        slab = construct(poscar(parent),"vasp",None,["Fe","Fe"],[0,0,1],0,tmp_path)
        assert slab["structural_validation"]["atom_count"]==count
        raw = (tmp_path/slab["path"]).read_bytes()
    candidate = structure(raw,"vasp",[True,True,False])
    validate_geometry(candidate)
    model = export(tmp_path,"bounded",candidate,raw,[],dict(kind="reference"))
    assert model["atom_count"]==count
    reloaded = structure((tmp_path/model["path"]).read_bytes(),"vasp",[True,True,False])
    c.activate_construction_runtime()
    metrics = measure(reloaded,dict(support=[1,2],adsorbate=[],representation="computed",minimum_separation_A=.5,
                                    reference_map=list(range(1,count+1))),candidate)
    assert not metrics["overlaps"]
    assert metrics["reference_mapping"]["max_displacement_A"]==pytest.approx(0,abs=1e-7)


def test_same_outer_composition_does_not_prove_equivalent_or_nonpolar_faces():
    from sbq123.common.research_agent.construction_geometry import surface_faces,verify_surface_faces

    atoms = Atoms("CCCCFe",positions=[[0,0,0],[2,0,0],[0,0,3],[3,0,3],[0,1,1]],cell=[8,8,19],pbc=[True,True,False])
    row = surface_faces(atoms)
    assert row["bottom_outer_plane"]==row["top_outer_plane"]=={"C":2}
    assert not row["exchange_operations"] and row["face_equivalence"]=="distinct_element_depth_profiles"
    with pytest.raises(Blocked,match="face_equivalence"):
        verify_surface_faces(atoms,dict(row,face_equivalence="equivalent_by_tested_operation"))
    assert row["electrostatic_polarity"].startswith("unresolved")
    atoms.positions[3,0] = 2
    atoms.positions[4,2] = 1.5
    assert "horizontal_reflection" in surface_faces(atoms)["exchange_operations"]


@pytest.mark.parametrize("mode", ["supported", "different_plane", "unread", "nonprimitive", "changed_bytes"])
def test_source_bound_high_index_slab_maps_atoms_to_parent(crystal, tmp_path, mode):
    parent = poscar(crystal)
    doc = catalog(parent)
    doc["recipe"]["bulks"]["source"]["family"] = None
    geometry = dict(parent_sha256=sha256_bytes(parent), miller=[5,1,0], cut=0, layers=5)
    raw = json.dumps(geometry).encode()
    (tmp_path / "bulk.vasp").write_bytes(parent)
    (tmp_path / "cut.json").write_bytes(raw)
    doc["sources"]["cut"] = dict(path="cut.json",sha256=sha256_bytes(raw))
    doc["cards"]["facet"] = dict(source="cut", kind="research_request", polarity="support",
                                claims=dict(surface_orientation="Declared cut"), note="Fixture", locator="test")
    c.validate_catalog(doc)
    snap = tmp_path / "assignment.json"
    seen = {key:c.read_card(key,doc,snap) for key in doc["cards"] if mode != "unread" or key == "bulk"}
    msg = dict(action="build", bulk="source", basis=list(seen), reason="Bound cut",
               miller=geometry["miller"], cut=geometry["cut"], layers=5, geometry_card="facet")
    if mode == "different_plane":
        msg["miller"] = [4,1,0]
    if mode == "nonprimitive":
        msg["miller"] = [4,2,0]
    if mode == "changed_bytes":
        (tmp_path / "cut.json").write_bytes(raw+b" ")
    rows, cache = {}, {}
    if mode != "supported":
        reason = dict(different_plane="differ", unread="inspected", nonprimitive="primitive", changed_bytes="changed")
        with pytest.raises((Blocked,ValueError), match=reason[mode]):
            c.act(msg,doc,seen,snap,tmp_path,rows,cache)
        assert not rows and len(list(tmp_path.glob("*.vasp"))) == 1
        return
    key = c.act(msg,doc,seen,snap,tmp_path,rows,cache)["constructed"]
    row = rows[key]
    exported = read(tmp_path / row["path"],format="vasp")
    mapping = row["structural_validation"]["poscar_to_bulk_index_0based"]
    assert mapping == [0]*5 + [1]*5 and len(exported) == 10
    assert exported.get_chemical_symbols() == [crystal[i].symbol for i in mapping]
    assert row["parameters"]["layers"] == 5 and row["parameters"]["miller"] == [5,1,0]
    assert row["surface_parameter_source"]["sha256"] == sha256_bytes(raw)
    assert row["structural_validation"]["scientific_qualification"] == "unresolved"


def test_cif_poscar_and_severe_overlap(crystal):
    buf=BytesIO()
    write(buf,crystal,format="cif")
    assert read_bulk(buf.getvalue(),"cif").get_chemical_formula()==read_bulk(poscar(crystal),"vasp").get_chemical_formula()
    crystal.positions[1]=crystal.positions[0]
    slab,_=slab_from_bulk(crystal,[0,1,0],0)
    with pytest.raises(Blocked,match="overlap"):
        inspect_geometry(slab,["Fe","C"])


def test_disorder_or_missing_elements_cannot_build(crystal,tmp_path):
    raw=json.dumps(dict(data=dict(attributes=dict(dimension_types=[1,1,1],structure_features=["disorder"],nsites=2)))).encode()
    with pytest.raises(Blocked):
        read_bulk(raw,"optimade")
    with pytest.raises(Blocked,match="elements"):
        construct(poscar(crystal),"vasp","iron_carbide",["Ni","C"],[0,1,0],0,tmp_path)


def test_bound_source_and_cross_session_rejection(crystal,tmp_path):
    raw=poscar(crystal)
    doc=catalog(raw)
    path=tmp_path/"assignment.json"
    path.write_text(json.dumps(doc))
    digest=sha256_bytes(path.read_bytes())
    state=dict(session_id="different",tasks={"models":{"fingerprint":"test-binding"}})
    with pytest.raises(Blocked,match="different research"):
        assignment(path,digest,state,"models",construction=True)
    state["session_id"]="session"
    assert assignment(path,digest,state,"models",construction=True)==doc
    (tmp_path/"bulk.vasp").write_bytes(raw+b"changed")
    with pytest.raises(Blocked):
        source_bytes(tmp_path,doc["sources"]["record"])
    with pytest.raises(ValueError):
        source_bytes(tmp_path,dict(path="../outside",sha256=digest))


def test_conflict_and_unknown_versus_model_hypothesis(crystal):
    doc=catalog(poscar(crystal))
    doc["cards"]["other"] = dict(doc["cards"]["bulk"],polarity="contradict",kind="hypothesis",claims={"active_phase":"candidate B"})
    c.validate_catalog(doc)
    msg=dict(action="propose",comparison={},hypotheses=["Conditional phase A"],questions=["Which working phase?"])
    spec=c.proposal(msg,doc["cards"],doc,{},dict(objective="Compare possible phases"))
    field=spec["model"]["active_phase"]
    assert [claim["value"] for claim in field["claims"]]==["candidate A","candidate B"]
    assert field["status"]=="contested" and spec["contradicting_evidence"]==["other"]
    assert spec["model"]["defects"]==dict(status="unresolved",claims=[])
    bad=copy.deepcopy(spec)
    bad["model"]["active_phase"]["status"]="established"
    with pytest.raises(ValidationError):
        c.VALIDATOR.validate(bad)


def test_build_reuse_and_model_cannot_supply_coordinates(crystal,tmp_path):
    raw=poscar(crystal)
    doc=catalog(raw)
    (tmp_path/"bulk.vasp").write_bytes(raw)
    snapshot=tmp_path/"assignment.json"
    msg=dict(action="build",bulk="source",miller=[0,1,0],cut=0,basis=["bulk"],reason="Explore coordination.")
    rows,cache={},{}
    with pytest.raises(ValueError):
        c.build(msg,doc,{},snapshot,tmp_path,rows,cache)
    with pytest.raises(ValueError):
        c.build(dict(msg,coordinates=[[0,0,0]]),doc,doc["cards"],snapshot,tmp_path,rows,cache)
    key=c.build(msg,doc,doc["cards"],snapshot,tmp_path,rows,cache)["constructed"]
    assert c.build(msg,doc,doc["cards"],snapshot,tmp_path,rows,cache)=={"reused":key}
    assert len(rows)==1 and rows[key]["adsorption"]["status"]=="NEEDS_REVIEW"
    assert read(tmp_path/rows[key]["path"],format="vasp").get_chemical_formula()=="C3Fe3"
    assert rows[key]["sha256"]==sha256_bytes((tmp_path/rows[key]["path"]).read_bytes())


def test_unauthorized_adsorption_and_unknown_format(crystal,tmp_path):
    with pytest.raises(Blocked,match="another slab"):
        reviewed_adsorption({"slab":"s","plan":"p","surface_family":"test"}, {"sources":{"s":{"sha256":"different"}}}, tmp_path, {"sha256":"requested"})
    doc=catalog(poscar(crystal))
    with pytest.raises(ValueError):
        c.act({"action":"execute","candidate":"key"},doc,{},SimpleNamespace(parent=tmp_path),tmp_path,{},{})
    with pytest.raises(ValueError):
        read_bulk(b"arbitrary","python")


def test_schema_requires_structured_conflicts_and_inspection(crystal):
    doc=catalog(poscar(crystal))
    msg=dict(action="propose",comparison={"fake":"unsupported"},questions=["a?"],hypotheses=["a"])
    with pytest.raises(ValueError):
        c.proposal(msg,{},doc,{},dict(objective="test"))
    doc["cards"]["bulk"]["source"]="../secret"
    with pytest.raises(ValueError):
        c.validate_catalog(doc)


def test_source_locator_and_reported_rank_are_verified(tmp_path):
    def observed(raw):
        doc = catalog(raw)
        doc["recipe"]["bulks"] = {}
        (tmp_path/"bulk.vasp").write_bytes(raw)
        return c.read_card("bulk", doc, tmp_path/"manifest.json")
    with pytest.raises(ValueError, match="DOI"):
        observed(b'{"message-type":"work","message":{"DOI":"10.1/other","title":["Other"]}}')
    with pytest.raises(ValueError, match="ranking"):
        observed(b'{"status_scope":"retrieval_ranking_only","production_ready":false}')
    row = {"record":{"id":"one","title":"Verified structure","source_url":"url"},"hybrid_score":.5}
    result = observed(json.dumps(dict(status_scope="retrieval_ranking_only", whitelist_valid=True,
                          production_ready=True, query="source",semantic_backend="model",results=[row])).encode())
    assert result["retrieval"]["results"][0]["id"] == "one"


def test_critic_revision_does_not_promote_science(tmp_path):
    import time
    raw=b"source"
    doc=catalog(raw)
    doc["recipe"]["bulks"]={}
    (tmp_path/"bulk.vasp").write_bytes(raw)
    prop=dict(action="propose",comparison={},hypotheses=["conditional"],questions=["Missing phase?"])
    critique=dict(action="critique",assumption="bulk unknown",alternative="different phases",
                  missing="structure",failure_pattern="unverified coordinates",verdict="revise")
    revised=dict(prop,questions=["Which phase has a reviewed structure?"])
    messages=iter([dict(action="read",ids=["bulk"]),prop,critique,revised,dict(critique,verdict="return")])
    journal=[]
    result=c.decision_loop(lambda payload:(json.dumps(next(messages)),None),doc,{"objective":"Compare"},
                           tmp_path/"manifest.json",tmp_path,time.monotonic()+20,5,1,journal)
    assert result["status"]=="completed" and result["spec"]["unresolved_questions"]==revised["questions"]
    assert result["candidates"]=={} and len(journal)==5


@pytest.mark.skipif(os.name != "nt", reason="Windows extended drive path")
def test_extended_drive_uri_reopens_same_session(tmp_path):
    from sbq123.common.research_agent import session_store
    path = tmp_path/"research #1.db"
    state = dict(schema_version=1, generation=0, observations=[])
    session_store.create(path, state)
    extended = "\\\\?\\" + str(path)
    assert session_store.inspect(extended) == state
    session_store.update(extended, lambda s: s["observations"].append("checked"), expected=0)
    assert session_store.inspect(path)["observations"] == ["checked"]


def described_catalog(tmp_path):
    description = dict(formula="FeC", space_group=1, setting=1,
                       cell_A_deg=[3.4,4.5,5.2,82,97,107],
                       sites=[dict(element="Fe", fractional=[0,0,0]),
                              dict(element="C", fractional=[.5,.5,.5])])
    raw = json.dumps(description).encode()
    doc = catalog(raw)
    doc["recipe"]["bulks"]["source"].update(format="crystal_description",family=None)
    doc["cards"]["bulk"]["kind"] = "literature"
    doc["sources"]["record"]["path"] = "description.json"
    (tmp_path / "description.json").write_bytes(raw)
    return doc, raw


def test_reviewed_description_builds_nonorthogonal_bulk_and_slab(tmp_path):
    doc, raw = described_catalog(tmp_path)
    c.validate_catalog(doc)
    snapshot = tmp_path / "assignment.json"
    seen = {"bulk": c.read_card("bulk", doc, snapshot)}
    assert seen["bulk"]["structure"]["coordinate_origin"] == "symmetry_expansion_of_declared_sites"
    bulk = dict(action="build-bulk", bulk="source", basis=["bulk"], reason="Construct the declared ordered cell")
    slab = dict(bulk, action="build", miller=[0,0,1], cut=0)
    candidates, cache = {}, {}
    key = c.act(bulk,doc,seen,snapshot,tmp_path,candidates,cache)["constructed"]
    row = candidates[key]
    assert row["qualification"]["scientifically_qualified_for_dft"] is False
    assert row["authorization"] == []
    assert row["bulk_sha256"] == sha256_bytes(raw)
    assert read(tmp_path / row["path"], format="vasp").cell.cellpar() == pytest.approx([3.4,4.5,5.2,82,97,107])
    slab_id = c.act(slab,doc,seen,snapshot,tmp_path,candidates,cache)["constructed"]
    assert candidates[slab_id]["parameters"]["miller"] == [0,0,1]
    final = dict(action="propose", comparison={key:"bulk", slab_id:"slab"},
                 hypotheses=["Ordered hypothesis"], questions=["Surface relaxation?"])
    spec = c.proposal(final,seen,doc,candidates,dict(objective="Compare models"))
    assert [g["id"] for g in spec["surface_hypotheses"]] == [slab_id]


def test_description_missing_sites_inconsistent_metric_and_unread_evidence_are_rejected(tmp_path):
    doc, raw = described_catalog(tmp_path)
    bad = json.loads(raw)
    bad["sites"].pop()
    with pytest.raises(Blocked, match="composition"):
        read_bulk(json.dumps(bad).encode(), "crystal_description")
    bad = json.loads(raw)
    bad["space_group"] = 221
    with pytest.raises(Blocked, match="metric"):
        read_bulk(json.dumps(bad).encode(), "crystal_description")
    snapshot = tmp_path / "assignment.json"
    msg = dict(action="build-bulk",bulk="source",basis=["bulk"],reason="Build the declared cell")
    with pytest.raises(ValueError, match="inspected"):
        c.act(msg,doc,{},snapshot,tmp_path,{}, {})
    (tmp_path / "description.json").write_bytes(raw+b" ")
    with pytest.raises(Blocked, match="changed"):
        c.read_card("bulk",doc,snapshot)
    assert not list(tmp_path.glob("*.vasp"))


@pytest.mark.parametrize("mode", ["unique", "ambiguous", "wrong_formula", "incomplete", "unread", "tampered"])
def test_assigned_vacancy_preserves_parent_indices_and_refuses_unsupported_occupancies(tmp_path, mode):
    atoms = Atoms("MgOO", positions=[[0,0,0], [1.9,0,0], [0,3.1,0]], cell=[9,9,9], pbc=True)
    parent = poscar(atoms)
    raw = ("parent_formula: MgO2\nformula: MgO\nvacancy: O\n"
           + ("anchor_A: 1 2.5 0.4\n" if mode == "ambiguous" else "anchor_A: 1 1.9 0.02\n")).encode()
    if mode == "wrong_formula":
        raw = raw.replace(b"formula: MgO\n", b"formula: Mg\n")
    if mode == "incomplete":
        raw = raw.split(b"anchor_A:")[0]
    doc = catalog(parent)
    doc["recipe"]["defects"] = {"source": "local_defect"}
    doc["sources"]["notes"] = dict(path="defect.txt", sha256=sha256_bytes(raw))
    doc["cards"]["local_defect"] = dict(source="notes", kind="research_request", polarity="support",
                                        claims=dict(defects="one oxygen vacancy"), note="synthetic control", locator="test")
    (tmp_path / "bulk.vasp").write_bytes(parent)
    (tmp_path / "defect.txt").write_bytes(raw)
    c.validate_catalog(doc)
    snapshot = tmp_path / "assignment.json"
    seen = {key: c.read_card(key,doc,snapshot) for key in doc["cards"] if mode != "unread" or key == "bulk"}
    if mode == "tampered":
        (tmp_path / "defect.txt").write_bytes(raw + b"\n")
    action = dict(action="build-defect", bulk="source", basis=list(doc["cards"]), reason="Test assigned distance")
    candidates, cache = {}, {}
    if mode != "unique":
        pattern = {"ambiguous": r"indices: \[2, 3\]", "wrong_formula": "conserve every site",
                   "incomplete": "missing: anchors_A", "unread": "requires inspected", "tampered": "changed"}[mode]
        with pytest.raises((Blocked, ValueError), match=pattern):
            c.act(action,doc,seen,snapshot,tmp_path,candidates,cache)
        assert not candidates and sorted(p.name for p in tmp_path.glob("*.vasp")) == ["bulk.vasp"]
        return
    key = c.act(action,doc,seen,snapshot,tmp_path,candidates,cache)["constructed"]
    row = candidates[key]
    assert row["output_to_parent_index_0based"] == [0,2]
    assert row["removed_parent_index_1based"] == 2
    assert row["parameter_source"]["sha256"] == sha256_bytes(raw)
    assert not row["qualification"]["scientifically_qualified_for_dft"] and row["authorization"] == []
    assert read(tmp_path / row["path"],format="vasp").positions == pytest.approx(atoms[[0,2]].positions)
    assert c.act(action,doc,seen,snapshot,tmp_path,candidates,cache) == {"reused": key}
