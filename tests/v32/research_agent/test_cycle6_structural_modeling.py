"""Evidence-bound construction controls for the Cycle 6 method contracts."""
from argparse import Namespace
from io import BytesIO, StringIO
import json
from zipfile import ZipFile

import numpy as np
import pytest
from ase.build import bulk
from ase.io import write
from PIL import Image

from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import atomistic_geometry, characterization, initial_structure, structure_recovery
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.experimental_models import oxide_defect_candidates
from test_evidence_guided_intake import put
from test_experimental_characterization import cubic_prior
from test_structure_recovery import DOI, IDENTITY, crystal


def test_discovery_filters_before_result_cap_and_keeps_other_space_groups(tmp_path, monkeypatch):
    ids = [f"90{i:05}" for i in range(1,11)]
    def service(url):
        if "/result?" in url:
            return json.dumps([dict(file=code, formula=" - Ni4 - ", doi=DOI if i < 3 else f"10.1000/cod{i}")
                               for i, code in enumerate(ids)]).encode()
        code = url.rsplit("/",1)[1].split(".")[0]
        i = ids.index(code)
        raw = crystal(code,formula="Ni4",doi=f"10.1000/cod{i}",occupancy=".5" if i in (3,4,5) else "1")
        if i==9:
            raw=raw.replace(b"225",b"229").replace(b"Ni4",b"Ni2")
        return raw+b"_cell_formula_units_Z 1\n"
    monkeypatch.setattr(structure_recovery,"public_bytes",service)
    receipt=structure_recovery.recover(tmp_path/"s",formula="Ni",exclude_dois=[DOI])
    assert receipt["selection"]["validated"]==4
    assert [r["crystal"]["space_group"] for r in receipt["structures"].values()][:2]==[225,229]
    assert len(receipt["events"])==3
    assert structure_recovery.formula_counts("Ce0.914 Y0.086 O1.957")==dict(Ce=914,Y=86,O=1957)
    with pytest.raises(Blocked,match="cell Z"):
        structure_recovery.decode_crystal(crystal(formula="Ni4")+b"_cell_formula_units_Z 2\n",IDENTITY,"Ni",set())


def test_conditions_use_specimen_and_doi_less_bibliography():
    conditions={"temperature_K":dict(value=140,tolerance=4,source="measurement log")}
    _, metadata=structure_recovery.decode_crystal(crystal(temperature=140),IDENTITY,"Ni",set(),specimen_conditions=conditions)
    assert metadata["condition_compatibility"]["temperature_K"]["status"]=="compatible"
    assert metadata["condition_compatibility"]["pressure_kPa"]["status"]=="both_conditions_missing"
    with pytest.raises(Blocked,match="declared specimen temperature"):
        structure_recovery.decode_crystal(crystal(),IDENTITY,"Ni",set(),specimen_conditions=conditions)
    no_doi=crystal().replace(b"_journal_paper_doi",b"_unrelated_source")
    no_doi+=b"_publ_section_title 'Crystal test'\n_journal_name_full 'Control records'\n_journal_year 2020\n"
    model, metadata=structure_recovery.decode_crystal(no_doi,IDENTITY,"Ni",set())
    assert metadata["doi"] is None and metadata["bibliography"]["year"]==2020
    assert initial_structure.prototype(structure_recovery.diffraction_prior(model,metadata,IDENTITY),())[0].get_chemical_formula()=="Ni4"
    with pytest.raises(Blocked,match="publication exclusions"):
        structure_recovery.decode_crystal(no_doi,IDENTITY,"Ni",{DOI})


def test_complete_site_basis_skips_network_and_partial_basis_abstains(tmp_path,monkeypatch):
    def unavailable(url):
        pytest.fail(f"Unnecessary public request {url}")
    monkeypatch.setattr(structure_recovery,"public_bytes",unavailable)
    path=tmp_path/"description.txt"
    text="formula: Ni\nspace_group: 225\ncell_A_deg: 3.51 3.51 3.51 90 90 90\nsite: Ni 0 0 0\n"
    path.write_text(text+"setting: 1\n")
    args=Namespace(formula=None,description=path,publication_doi=None,cod=[],exclude_cod=[],exclude_doi=[],out=tmp_path/"full")
    assert structure_recovery.cli(args)==0
    path.write_text(text)
    args.out=tmp_path/"partial"
    assert structure_recovery.cli(args)==2
    assert json.loads((args.out/"result.json").read_bytes())["missing"]==["setting"]
    assert "independent_ordered_site_prior" in characterization.recovery_questions(
        "xrd",[],["independent_ordered_site_prior"])[0]["fields"]


def test_monoclinic_metric_and_fixed_angle_fit():
    entry=dict(role="sample",source=dict(doi=DOI,locator="control"),formula="CuO",space_group=15,setting=1,
               cell_A=[4.69,3.42,5.13],axis_convention="unique_b_fixed_beta",beta_deg=99.5,
               sites=[dict(element="Cu",fractional=[.25,.25,0]),dict(element="O",fractional=[0,.416,.25])],
               surfaces=[],relative_cell_bound=.005)
    atoms, lengths, transform, bound=initial_structure.prototype(entry,())
    coefficients, planes=initial_structure.reflection_lines(atoms,transform,1.25,bound)
    ds=initial_structure.line_d(coefficients,lengths)
    assert ds==pytest.approx(1/np.linalg.norm(planes @ atoms.cell.reciprocal(),axis=1))
    model_lengths = lengths*np.array([1.0005,.9998,1.0004])
    observed=initial_structure.line_d(coefficients,model_lengths)
    closest=[{"value":x,"uncertainty":.0003} for x in observed]
    matched=initial_structure.possible_lines(dict(enumerate(closest)),ds,bound)
    filtered={str(i): row for i,row in enumerate(closest) if len(matched[i])==1}
    fitted,_,reason,_=initial_structure.index_prototype(filtered,lengths,coefficients,planes,bound)
    assert reason is None and fitted==pytest.approx(model_lengths,abs=1e-6)
    with pytest.raises(Blocked,match="unique b"):
        initial_structure.prototype(entry|{"axis_convention":"orthogonal"},())


def test_intensity_rejects_reversed_relative_peaks():
    entry=cubic_prior()
    atoms,_,_,_=initial_structure.prototype(entry,())
    d=atoms.cell.reciprocal()
    hkl=[(1,1,1),(2,0,0),(2,2,0)]
    keys=["x/0","x/1","x/2"]
    values=[800,600,1200]
    digest="a"*64
    diffraction={k:dict(value=1/np.linalg.norm(h@d), uncertainty=.0001, measurement_sha256=digest,
                        integrated_intensity=i, uncertainty_intensity=10) for k,h,i in zip(keys,hkl,values,strict=True)}
    attribution={key:dict(possible_substrates={},compatible_candidates={"fcc":[h]}) for key,h in zip(keys,hkl,strict=True)}
    profile=dict(measurement_sha256=digest,source=dict(locator="controlled scattering table",sha256="b"*64,
                 correction_scope="ideal random powder",scattering_factors_scope="controlled fixed factors"),
                 domain="isolated_integrated_kinematic_powder_corrected",
                 lines={k:dict(factor=1,f0_e={"Ni":28}) for k in keys},max_reduced_chi2=2)
    assert initial_structure.intensity_screen(atoms,diffraction,profile,attribution,"fcc")["outcome"]=="compatible"
    diffraction["x/0"]["integrated_intensity"]=450
    assert initial_structure.intensity_screen(atoms,diffraction,profile,attribution,"fcc")["outcome"]=="rejected"
    with pytest.raises(Blocked,match="integrated random-powder"):
        initial_structure.intensity_screen(atoms,diffraction,profile|{"domain":"unknown_texture"},attribution,"fcc")


def acquisition(root,key,modality,representation,raw,settings,**specimen):
    source=put(root,key+".data",raw)
    metadata=put(root,key+"-meta.json",dict(artifact_sha256=source["sha256"],settings=settings,specimen=specimen))
    supplements=[dict(kind="user_provided",artifact=metadata)]
    if modality=="xrd":
        ref=put(root,key+"-prototype.json",dict(artifact_sha256=source["sha256"],prototypes=dict(fcc=cubic_prior())))
        supplements.append(dict(kind="original_literature",artifact=ref))
    manifest=put(root,key+".json",dict(schema="sbq123-characterization-intake/1",modality=modality,
                                        representation=representation,artifact=source,supplements=supplements))
    return manifest, source


@pytest.mark.parametrize("condition",["unbound","linked","conflicted","automatic","ambiguous","intensity",
                                       "same_publication_only"])
def test_multimodal_scopes_links_and_calibration(tmp_path,condition):
    root=tmp_path/"inputs"
    root.mkdir()
    specimen=dict(sample_id="control",state="as-prepared",formula="Ni")
    if condition == "same_publication_only":
        specimen.update(batch_id="publication-batch-label",
                        publication_identity=dict(doi="10.1000/fixture",sample_label="sample series"))
    ds=3.52/np.sqrt([3,4,8,11,12])
    xrd,xraw=acquisition(root,"x","xrd","reviewed_measurement",dict(method="control", locator="control",
        uncertainty_scope="fixture",peaks=[dict(d_A=v,uncertainty_d_A=.001,reflection_family=f"f{i}") for i,v in enumerate(ds)]),
        {},**specimen)
    if condition == "intensity":
        manifest = json.loads((root/xrd["file"]).read_bytes())
        manifest["intensity_evidence"] = dict(
            domain="unknown_texture", measurement_sha256="a"*64, source={}, lines={}, max_reduced_chi2=1)
        xrd = put(root,"with-profile.json",manifest)
    y,x=np.indices((128,128))
    image=Image.fromarray(np.uint8(128+100*np.cos(2*np.pi*x/16)))
    b=BytesIO()
    image.save(b,format="PNG")
    calibration=dict(calibration=dict(nm_per_px=.0127,uncertainty_nm_per_px=.0002,reference="control"),
                     rois=[[0,0,128,128]],d_range_nm=[.14,.23],minimum_peak_to_median=12,minimum_cycles=4)
    im,imraw=acquisition(root,"h","haadf_stem","instrument_data",b.getvalue(),calibration,
                        **(specimen|{"state":"reduced"} if condition=="conflicted" else specimen))
    request=dict(schema="sbq123-characterization-intake/2",acquisitions=dict(x=xrd,h=im),
                 initial_hypotheses=dict(measurement="x",fringe_bindings={"fcc":[dict(constraint="h/0",hkl=[1,1,1],model_sigma=.001)]}))
    hashes = dict(x=xraw["sha256"], h=imraw["sha256"])
    if condition in ("automatic", "ambiguous", "intensity"):
        del request["initial_hypotheses"]
    if condition == "ambiguous":
        xrd_other, raw_other = acquisition(root, "other", "xrd", "reviewed_measurement",
            dict(method="control", locator="second independent acquisition", uncertainty_scope="fixture",
                 peaks=[dict(d_A=v, uncertainty_d_A=.001, reflection_family=f"f{i}") for i,v in enumerate(ds)]),
            {}, **specimen)
        request["acquisitions"]["other"] = xrd_other
        hashes["other"] = raw_other["sha256"]
    if condition not in ("unbound","same_publication_only"):
        request["specimen_binding"]=put(root,"link.json",dict(specimen=dict(sample_id="control",state="as-prepared",
            treatments=[],precursors=["reference material"]),source_locator="control specimen journal",
            acquisition_sha256=hashes))
    manifest=put(root,"intake.json",request)
    result=characterization.run_intake(root/manifest["file"],tmp_path/"out")
    assert result["measurements"]["h"]["acquisition"]["artifact"]["sha256"]==imraw["sha256"]
    assert result["registered_spatial_relationships"]==[]
    if condition=="linked":
        assert result["candidates"]["bulk_fcc"]["geometry"]
        assert result["candidates"]["bulk_fcc"]["constraints"]["h/0"]["status"]=="consistent"
        assert result["identity_status"]=="declared_unverified"
    elif condition == "automatic":
        candidate = result["candidates"]["bulk_fcc"]
        assert candidate["geometry"]["formats"]["cif"]
        assert result["initial_hypotheses"]["measurement"] == "x"
        assert "h/0" not in candidate["constraints"]
        assert not candidate["qualification"]["scientifically_qualified_for_dft"]
    elif condition == "ambiguous":
        assert not result["candidates"]
        assert result["missing_for_model"] == ["primary_diffraction_acquisition"]
    elif condition == "intensity":
        screen = result["initial_hypotheses"]["prototypes"]["fcc"]["intensity_screen"]
        assert screen["outcome"] == "abstained"
        assert "integrated random-powder" in screen["reason"]
    elif condition == "same_publication_only":
        relation, = result["evidence_relationships"]
        assert relation["outcome"] == "UNCERTAIN"
        assert relation["claims"]["same_source"] == "same"
        assert relation["claims"]["same_specimen"] == relation["claims"]["same_batch"] == "unknown"
        assert {"same_specimen", "same_batch"} <= set(relation["missing_information"])
        assert not result["candidates"] and not result["pooled_constraints"]
    else:
        assert not result["candidates"] and not result["pooled_constraints"]
        assert (result["status"]=="BLOCKED")== (condition=="conflicted")


def test_charge_and_composition_are_conserved_and_orbits_distinct():
    pytest.importorskip("spglib")
    parent=bulk("CeO2","fluorite",a=5.41,cubic=True)
    plan=dict(repeat=[2,1,1],substitution=dict(host="Ce",dopant="Y",count=2),oxygen_vacancies=1,
              formal_valences={"Ce":4,"Y":3,"O":-2},electron_compensation=0,composition="Ce6Y2O15",
              source="explicit formal compensation fixture",max_candidates=12)
    candidates, result=oxide_defect_candidates(parent,plan)
    assert len(candidates)>1 and len(candidates)==result["total_orbits"]
    assert all(c.get_chemical_formula()=="Ce6O15Y2" for c,_ in candidates)
    assert len(parent)==12
    with pytest.raises(Blocked,match="not charge neutral"):
        oxide_defect_candidates(parent,plan|{"electron_compensation":1})
    with pytest.raises(Blocked,match="stoichiometry"):
        oxide_defect_candidates(parent,plan|{"composition":"Ce6O16Y2"})


def test_archive_extraction_produces_only_review_proposals(tmp_path):
    archive=BytesIO()
    with ZipFile(archive,"w") as z:
        z.writestr("calc/atoms.xyz","1\ncontrol\nNi 0 0 0\n")
        z.writestr("calc/results.txt","must not become coordinates")
    ref=put(tmp_path,"deposit.zip",archive.getvalue())
    ref.update(doi="10.1000/control",locator="Supplement S1",members=["calc/atoms.xyz","calc/results.txt"])
    result=structure_recovery.supplement_proposals(tmp_path,tmp_path/"out",dict(sources=[ref]))
    assert len(result["sources"][0]["proposals"])==1
    assert not result["sources"][0]["admitted_parameters"]
    ref["members"]=["../bad.xyz"]
    with pytest.raises(ValueError,match="outside"):
        structure_recovery.supplement_proposals(tmp_path,tmp_path/"bad",dict(sources=[ref]))


def test_coadsorption_requires_exact_source_and_preserves_support(tmp_path,monkeypatch):
    from ase import Atoms
    support=Atoms("Ni2",positions=[[0,0,4],[3,3,4]],cell=[6,6,12],pbc=[True,True,False])
    buf=StringIO()
    write(buf,support,format="vasp")
    data={"slab":buf.getvalue().encode(),"co":b"2\ncontrol\nC 0 0 0\nO 0 0 1.15\n","h":b"1\ncontrol\nH 0 0 0\n"}
    sources={k:dict(sha256=sha256_bytes(raw)) for k,raw in data.items()}
    placements=[dict(site=f"site{i}",fragment=k,sha256=sources[k]["sha256"],surface_atom=i,binding_atom=0,
        rotation=np.eye(3).tolist(),offset_A=[0,0,z],contact_bounds_A=[z-.01,z+.01]) for i,(k,z) in enumerate([("co",1.8),("h",1.4)])]
    plan=dict(schema="sbq123-reviewed-rigid-adsorption/1",slab_sha256=sources["slab"]["sha256"],surface_family="reviewed_nickel",
              face="top",source=dict(locator="test-only evidence",review_scope="placement fixture"),placements=placements)
    recipe=dict(plan="plan",slab="slab",surface_family="reviewed_nickel")
    data["plan"]=json.dumps(plan).encode()
    sources["plan"]=dict(sha256=sha256_bytes(data["plan"]))
    with pytest.raises(Blocked,match="independent"):
        atomistic_geometry.reviewed_rigid_geometry(sources,data,recipe,plan,tmp_path/"unreviewed")
    monkeypatch.setattr("sbq123.common.evidence.trust.approved",
                        lambda kind,sha:kind=="adsorption_placement" and sha==sources["plan"]["sha256"])
    atomistic_geometry.reviewed_rigid_geometry(sources,data,recipe,plan,tmp_path/"reviewed")
    receipt=json.loads((tmp_path/"reviewed/result.json").read_bytes())["reviewed_placement"]
    assert receipt["atom_count"]==5 and len(receipt["placements"])==2
    assert len(receipt["support_output_indices_0based"])==len(support)
    assert not receipt["scientifically_qualified_for_dft"]
    placements[1]["surface_atom"]=0
    data["plan"]=json.dumps(plan).encode()
    sources["plan"]=dict(sha256=sha256_bytes(data["plan"]))
    with pytest.raises(Blocked,match="overlap"):
        atomistic_geometry.reviewed_rigid_geometry(sources,data,recipe,plan,tmp_path/"overlap")


def test_spatial_registration_requires_exact_measurements_and_independent_review(tmp_path, monkeypatch):
    left, right="a"*64,"b"*64
    records={"image":dict(acquisition=dict(modality="haadf_stem",artifact=dict(sha256=left))),
             "map":dict(acquisition=dict(modality="stem_eds",artifact=dict(sha256=right)))}
    row={"from":"image","to":"map","raw_sha256":[left,right],"locator":"reviewed fiducial image",
         "affine_px":[[1,0,2],[0,1,3]],"rms_residual_px":.5}
    ref=put(tmp_path,"registration.json",dict(registrations=[row]))
    pending=characterization.spatial_registration(tmp_path,ref,records)
    assert pending[0]["status"]=="pending_independent_review"
    monkeypatch.setattr(characterization,"approved",lambda kind,digest: kind=="experimental_spatial_registration" and digest==ref["sha256"])
    assert characterization.spatial_registration(tmp_path,ref,records)[0]["status"]=="reviewed_projected_registration"
    row["raw_sha256"]=[right,left]
    ref=put(tmp_path,"misbound.json",dict(registrations=[row]))
    with pytest.raises(Blocked,match="different image artifacts"):
        characterization.spatial_registration(tmp_path,ref,records)


@pytest.mark.parametrize("symbol", ["CA", "Ca"])
def test_explicit_cif_element_case_preserves_calcium(symbol):
    # COD 7200686 declares the element in all caps in its neutron diffraction loop.
    raw = f"""data_7200686
_journal_paper_doi '10.1039/b820173k'
_chemical_formula_sum 'Ca O'
_space_group_IT_number 225
_cell_formula_units_z 4
_cell_length_a 4.81072
_cell_length_b 4.81072
_cell_length_c 4.81072
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
Ca1 {symbol} 0 0 0 1
O1 O 0.5 0.5 0.5 1
""".encode()
    from sbq123.common.research_agent.configuration_geometry import structure
    from sbq123.common.research_agent.construction_geometry import read_bulk

    chemistry = {"Ca": 4, "O": 4}
    assert read_bulk(raw, "cif").symbols.formula.count() == chemistry
    assert structure(raw, "cif", [True, True, True]).symbols.formula.count() == chemistry
    prior, _ = structure_recovery.decode_crystal(raw, "7200686", "CaO", set())
    assert [site["element"] for site in prior["sites"]] == ["Ca", "O"]
    with pytest.raises(Blocked, match="occupancy"):
        read_bulk(raw.replace(b"O1 O 0.5 0.5 0.5 1", b"O1 O 0.5 0.5 0.5 0.5"), "cif")


def test_cif_atom_labels_are_not_explicit_element_types():
    raw = crystal(formula="C").replace(b"_atom_site_type_symbol\n", b"")
    raw = raw.replace(b"\nNi1 Ni 0 0 0 ", b"\nCA 0 0 0 ")
    from sbq123.common.research_agent.construction_geometry import read_bulk

    assert set(read_bulk(raw, "cif").get_chemical_symbols()) == {"C"}
