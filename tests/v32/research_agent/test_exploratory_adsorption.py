"""Exploratory AdsMind does not grant review or execution authority."""
import json
import sys
from hashlib import sha256

from ase.build import fcc100, fcc111, molecule
from ase.io import read, write
import numpy as np
import pytest

from sbq123.common.research_agent.__main__ import main
from sbq123.common.research_agent.atomistic_geometry import generate_from_sources
from sbq123.common.research_agent.construction_geometry import reviewed_adsorption
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.exploratory_adsorption import explore


def file_ref(path):
    return dict(path=path.name,sha256=sha256(path.read_bytes()).hexdigest())


@pytest.fixture
def inputs(tmp_path):
    slab = fcc100("Ni",size=(3,3,3),vacuum=8)
    slab_file = tmp_path/"slab.vasp"
    fragment = tmp_path/"fragment.xyz"
    evidence = tmp_path/"basis.txt"
    write(slab_file,slab)
    fragment.write_text("1\natomic sulfur\nS 0 0 0\n")
    evidence.write_text("Synthetic test evidence for a square surface and a 2.45 A setup.\n")
    files = {key:file_ref(file) for key,file in (("slab",slab_file),("sulfur",fragment),("evidence",evidence))}
    basis = dict(kind="geometric_hypothesis", source="evidence", locator="manufactured square control",
                 rationale="Choose distinct support coordination", assumptions=["Unrelaxed rigid test geometry"])
    plan = dict(schema="sbq123-exploratory-adsorption/1", mode="suggested", slab_sha256=files["slab"]["sha256"],
                surface_family="square_control", face="top", coverage=dict(adsorbates=1,surface_sites=9),
                suggestion=dict(site_model="square_net",fragment="sulfur",fragment_sha256=files["sulfur"]["sha256"],
                    contact_A=2.45,sites=[dict(site=s,basis=basis) for s in ("fourfold","bridge","top")]))
    return slab, files, plan


def manifest(tmp_path,files,plan):
    path = tmp_path/"plan.json"
    path.write_text(json.dumps(plan))
    files = dict(files,plan=file_ref(path))
    recipe = dict(slab="slab",plan="plan",surface_family="square_control")
    request = tmp_path/"manifest.json"
    request.write_text(json.dumps(dict(sources=files,recipe=recipe)))
    return request,files,recipe


def test_suggested_alternatives_via_installed_command(tmp_path, inputs, monkeypatch):
    _,files,plan = inputs
    src,_,_ = manifest(tmp_path,files,plan)
    out = tmp_path/"generated"
    def trust_error(*args):
        raise AssertionError("Exploratory generation must not query the approval registry")
    monkeypatch.setattr("sbq123.common.evidence.trust.approved",trust_error)
    monkeypatch.setattr(sys,"argv",["sbq123","explore-adsorption","--manifest",str(src),"--out",str(out)])
    assert main()==0
    records = json.loads((out/"result.json").read_bytes())
    assert list(records)==["fourfold","bridge","top"]
    positions = []
    for site,expected_count in (("fourfold",4),("bridge",2),("top",1)):
        row = records[site]
        assert row["status"]=="EXPLORATORY" and row["placement_approval"]=="UNAPPROVED"
        assert row["recommended_start"] is (site=="fourfold")
        assert row["energetic_validation"]=="NOT_ENERGETICALLY_VALIDATED"
        assert row["basis"]["source_sha256"]==files["evidence"]["sha256"]
        assert not row["execution_authorization"] and not row["scientifically_qualified_for_dft"]
        assert row["coverage"]["ML"]==pytest.approx(1/9)
        assert len(row["support_indices_0based"])==expected_count
        assert row["placements"][0]["min_image_contact_A"]==pytest.approx(2.45)
        model = read(out/site/"POSCAR",format="vasp")
        positions.append(model.positions[-1])
        assert len(model)==len(row["coordinates"])==28
        for fmt,record in row["formats"].items():
            assert sha256((out.parent/record["path"]).read_bytes()).hexdigest()==record["sha256"],fmt
    assert all(not np.allclose(a,b) for i,a in enumerate(positions) for b in positions[i+1:])


def user_plan(slab,files,plan):
    old = plan.pop("suggestion")
    plan["mode"] = "user_specified"
    basis = dict(old["sites"][0]["basis"],kind="user_provided")
    anchor = int(np.argmax(slab.positions[:,2]))
    placement = dict(site="requested",fragment="sulfur",sha256=files["sulfur"]["sha256"],
                     surface_atom=anchor,binding_atom=0,rotation=np.eye(3).tolist(),offset_A=[0,0,2.30],
                     contact_bounds_A=[2.29,2.31])
    plan["alternatives"] = [dict(id="requested",basis=basis,placements=[placement])]
    return placement


def test_one_user_placement_through_director_geometry_adapter(tmp_path,inputs):
    slab,files,plan = inputs
    row = user_plan(slab,files,plan)
    request,_,recipe = manifest(tmp_path,files,plan)
    out = tmp_path/"director"
    out.mkdir()
    assigned = dict(id="candidate",sha256=files["slab"]["sha256"])
    result = reviewed_adsorption(recipe,request,out,assigned)
    assert set(result)=={"requested"}
    item = result["requested"]
    assert item["basis"]["kind"]=="user_provided"
    assert item["placements"][0]["surface_atom_0based"]==row["surface_atom"]
    path = out/item["path"]
    assert path.is_file()
    assert all((out/ref["path"]).is_file() for ref in item["formats"].values())
    assert np.isclose(read(path).positions[-1,2]-slab.positions[row["surface_atom"],2],2.30)
    (out/item["formats"]["XYZ"]["path"]).write_text("changed")
    with pytest.raises(Blocked,match="changed assigned evidence"):
        reviewed_adsorption(recipe,request,out,assigned)


@pytest.mark.parametrize("change,reason",[
    ("no_offset","offset_A"),("stale_fragment","exact fragment"),("buried","through the selected slab face"),
    ("invalid_basis","registered evidence source"),("bad_coverage","denominator"),
    ("wrong_count","differs from 9"),("duplicate","Duplicate alternative geometry")])
def test_explicit_invalid_input_never_writes(tmp_path,inputs,change,reason):
    slab,files,plan = inputs
    placement = user_plan(slab,files,plan)
    if change=="no_offset":
        placement.pop("offset_A")
    elif change=="stale_fragment":
        placement["sha256"] = "0"*64
    elif change=="buried":
        placement["offset_A"] = [0,0,-2]
    elif change=="invalid_basis":
        plan["alternatives"][0]["basis"]["source"] = "unknown"
    elif change=="bad_coverage":
        plan["coverage"]["surface_sites"] = 100
    elif change=="wrong_count":
        plan["coverage"]["surface_sites"] = 2
    else:
        plan["alternatives"].append(dict(plan["alternatives"][0],id="same_elsewhere"))
    request,_,_ = manifest(tmp_path,files,plan)
    with pytest.raises(Blocked,match=reason):
        explore(request,tmp_path/"candidate")
    assert not (tmp_path/"candidate").exists()


def test_old_review_schema_still_requires_independent_approval(tmp_path,inputs,monkeypatch):
    slab,files,plan = inputs
    row = user_plan(slab,files,plan)
    old = {key:plan[key] for key in ("slab_sha256","surface_family","face")}
    old.update(schema="sbq123-reviewed-rigid-adsorption/1", placements=[row],
               source=dict(locator="manufactured",review_scope="reviewed contract"))
    _,files,recipe = manifest(tmp_path,files,old)
    monkeypatch.setattr("sbq123.common.evidence.trust.approved",lambda *roles: False)
    target = tmp_path/"reviewed"
    with pytest.raises(Blocked,match="independent exact"):
        generate_from_sources(tmp_path,files,recipe,target)
    assert not target.exists()


def cli_result(monkeypatch, capsys, source, output):
    monkeypatch.setattr(sys, "argv", ["sbq123", "explore-adsorption", "--manifest", str(source),
                                     "--out", str(output)])
    assert main() == 2 and not output.exists()
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("feature", ["buckled", "mixed", "hexagonal", "molecule", "two"])
def test_suggested_scope_returns_the_mapped_input_path(tmp_path, inputs, monkeypatch, capsys, feature):
    slab, files, plan = inputs
    slab_path = tmp_path / files["slab"]["path"]
    fragment = tmp_path / files["sulfur"]["path"]
    if feature == "two":
        plan["coverage"]["adsorbates"] = 2
    elif feature == "molecule":
        write(fragment, molecule("CO2"))
        files["sulfur"] = file_ref(fragment)
        plan["suggestion"]["fragment_sha256"] = files["sulfur"]["sha256"]
    else:
        root = int(np.argmax(slab.positions[:, 2]))
        if feature == "buckled":
            slab.positions[root, 2] += .05
        elif feature == "mixed":
            slab[root].symbol = "Fe"
        else:
            slab = fcc111("Ni", size=(3, 4, 3), vacuum=8)
            plan["coverage"]["surface_sites"] = 12
        write(slab_path, slab)
        files["slab"] = file_ref(slab_path)
        plan["slab_sha256"] = files["slab"]["sha256"]
    src, _, _ = manifest(tmp_path, files, plan)
    result = cli_result(monkeypatch, capsys, src, tmp_path / "output")
    assert result["status"] == "NEEDS_INPUT"
    assert result["input_mode"] == "user_specified"
    assert "alternatives[].placements[].rotation" in result["missing"]


def test_local_anchor_coverage_and_duplicate_simultaneous_anchor(tmp_path, inputs, monkeypatch, capsys):
    slab, files, plan = inputs
    row = user_plan(slab, files, plan)
    root = row["surface_atom"]
    plan["coverage"] = dict(adsorbates=1, surface_sites=1, local_anchor_indices=[root])
    src, _, _ = manifest(tmp_path, files, plan)
    out = tmp_path / "local"
    explore(src, out)
    item = json.loads((out / "result.json").read_bytes())["requested"]["coverage"]
    assert item == dict(adsorbates=1, surface_sites=1, local_anchor_indices=[root],
                        site_count_basis="mapped_local_anchors", ML=None, local_site_fraction=1)
    plan["coverage"] = dict(adsorbates=2, surface_sites=9)
    plan["alternatives"][0]["placements"].append(dict(row, site="elsewhere", offset_A=[0.1, 0, 2.3]))
    src, _, _ = manifest(tmp_path, files, plan)
    result = cli_result(monkeypatch, capsys, src, tmp_path / "bad")
    assert result["status"] == "REJECTED" and "Duplicate" in result["reason"]


def test_reviewed_worker_rejects_exploratory_plan_before_geometry(tmp_path, inputs):
    _, files, plan = inputs
    source, _, _ = manifest(tmp_path, files, plan)
    out = tmp_path / "reviewed"
    from sbq123.common.research_agent.atomistic_geometry import generate
    with pytest.raises(Blocked, match="Reviewed atomistic assignment cannot accept an exploratory"):
        generate(source, out)
    assert not out.exists()
