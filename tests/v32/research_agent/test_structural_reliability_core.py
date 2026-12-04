"""Checks for radiation, held reflection families, non-orthogonal indexing and reference custody."""

from copy import deepcopy
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy

import numpy as np
import pytest

from sbq123.common.research_agent.characterization import constraints_for
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.diffraction import xrd
from sbq123.common.research_agent.initial_structure import generate, measurement_covariance, prototype, reflection_lines


DATA = Path(__file__).parent / "data" / "ordered_hexagonal_prototypes.json"


def prior(name):
    return json.loads(DATA.read_text(encoding="utf-8"))[name]


def fcc():
    return dict(role="sample",source=dict(doi="10.1107/S0021889875010965",locator="Synthetic test prior"),
                formula="Si",space_group=227,setting=1,cell_A=[5.431]*3,
                sites=[dict(element="Si",fractional=[0,0,0])],relative_cell_bound=.01,surfaces=[])


def profile(reflections, primary, secondary=None):
    angle = np.linspace(15,100,17001)
    intensity = np.full_like(angle,10)
    for d in reflections:
        a = np.rad2deg(2*np.arcsin(primary/(2*d)))
        intensity += 480*np.exp(-.5*((angle-a)/.024)**2)
        if secondary:
            a = np.rad2deg(2*np.arcsin(secondary/(2*d)))
            intensity += 210*np.exp(-.5*((angle-a)/.024)**2)
    out = io.StringIO()
    np.savetxt(out,np.column_stack((angle,intensity)),delimiter=",",header="two_theta_deg,intensity",comments="")
    return out.getvalue().encode()


def settings(mode):
    primary = 1.540591
    spectra = [dict(label="CuKa1",wavelength_A=primary)]
    if mode=="cu_ka_doublet":
        spectra.append(dict(label="CuKa2",wavelength_A=1.544399))
    return dict(wavelength_A=primary,wavelength_sigma_A=.00002,angle_sigma_deg=.003,
                min_prominence=35,separation_samples=24,fit_half_window=10,max_peaks=35,curve=None,
                radiation=dict(mode=mode,components=spectra,source="Synthetic control; declared radiation"),
                instrument=dict(axis="externally_corrected",source="Synthetic corrected coordinates",geometry="bragg_brentano",
                    radius_mm=200,shared_covariance=[[(.00002/primary)**2,0,0],[0,.002**2,0],[0,0,.01**2]]))


def test_doublet_produces_one_family_and_never_fits_the_upper_peak_as_primary(tmp_path):
    cells = 5.43/np.sqrt([11,16,19,24])
    p = settings("cu_ka_doublet")
    measurement = xrd(profile(cells,1.540591,1.544399),"instrument_data",p)
    assert len(measurement["peaks"])==4
    for peak,d in zip(measurement["peaks"],cells,strict=True):
        assert [member["label"] for member in peak["components"]]==["CuKa1","CuKa2"]
        assert peak["components"][1]["observed_two_theta_deg"]>peak["two_theta_deg"]
        assert peak["d_A"]==pytest.approx(d,abs=1e-5)
    rows = constraints_for("xrd","xrd",measurement)
    rows["xrd/4"] = deepcopy(rows["xrd/1"])
    trial,_,_ = generate(tmp_path,{"si":fcc()},rows,sample_formula="Si",holdout=[4])
    assert {name for name,row in trial["peak_attribution"].items() if row["partition"]=="holdout"}=={"xrd/1","xrd/4"}
    assert set(trial["prototypes"]["si"]["indexed"]).isdisjoint({"xrd/1","xrd/4"})
    with pytest.raises(Blocked,match="No quantitatively resolved"):
        xrd(profile(cells,1.540591),"instrument_data",p)


@pytest.mark.parametrize("step,second,accepted", [(.005,True,True),(.04,True,False),(.005,False,False)])
def test_overlapping_low_angle_doublet_requires_supported_components(step, second, accepted):
    p = settings("cu_ka_doublet")
    p.update(fit_half_window=20 if step < .01 else 5,separation_samples=42 if step < .01 else 12)
    x = np.arange(18.,24.,step)
    w, w2 = (component["wavelength_A"] for component in p["radiation"]["components"])
    center = 21.23
    expected = w/(2*np.sin(np.deg2rad(center/2)))
    upper = np.rad2deg(2*np.arcsin(w2/(2*expected)))
    y = 53 + 2*x + 1100*np.exp(-.5*((x-center)/.056)**2)
    if second:
        y += 545*np.exp(-.5*((x-upper)/.056)**2)
    y += np.random.default_rng(913).normal(0,.8,len(x))
    source = io.StringIO()
    np.savetxt(source,np.c_[x,y],delimiter=",",header="two_theta_deg,intensity",comments="")
    raw = source.getvalue().encode()
    if not accepted:
        with pytest.raises(Blocked,match="No quantitatively resolved"):
            xrd(raw,"instrument_data",p)
        return
    row, = xrd(raw,"instrument_data",p)["peaks"]
    assert row["d_A"] == pytest.approx(expected, abs=.0004)
    assert row["components"][1]["fitted_two_theta_deg"] == pytest.approx(upper,abs=.003)
    assert row["fit_diagnostics"]["doublet_sse"] < row["fit_diagnostics"]["single_sse"]
    assert measurement_covariance(list(constraints_for("x","xrd",dict(peaks=[row])).values()))[1]


def test_single_wavelength_preserves_corrected_angles_and_propagates_shared_error(tmp_path):
    a=5.4301
    p=settings("single")
    obs=xrd(profile(a/np.sqrt([3,8,11,16]),1.540591),"instrument_data",p)
    assert obs["calibration"]["angle_axis_action"]=="supplied coordinates used unchanged"
    rows=constraints_for("xrd","xrd",obs)
    covariance,explicit=measurement_covariance(list(rows.values()))
    assert explicit and np.count_nonzero(covariance-np.diag(np.diag(covariance)))>0
    assert np.sqrt(np.diag(covariance))==pytest.approx([r["uncertainty"] for r in rows.values()])
    result,_,_=generate(tmp_path,{"si":fcc()},rows,sample_formula="Si",holdout=[3])
    guess=result["prototypes"]["si"]
    assert guess["cell_A"]==pytest.approx([a]*3,abs=2e-5)
    assert guess["cell_covariance_A2"][0][0]>0
    assert guess["cell_covariance_A2"][0][1]==guess["cell_covariance_A2"][0][0]
    assert guess["held_out_compatible"]==["xrd/3"]
    p["instrument"]["zero_deg"]=.08
    with pytest.raises(ValueError,match="Expected fields"):
        xrd(profile(a/np.sqrt([3,8,11]),1.540591),"instrument_data",p)


def spacing_rows(atoms, planes):
    lengths=1/np.linalg.norm(np.array(planes)@atoms.cell.reciprocal(),axis=1)
    return {f"xrd/{i}":dict(kind="diffraction_spacing",value=value,uncertainty=.0015)
            for i,value in enumerate(lengths)}


@pytest.mark.parametrize("name,planes,expected",[
    ("corundum",[(0,1,2),(1,0,4),(1,1,0),(0,0,6),(1,1,3)],"Al12O18"),
    ("zincite",[(1,0,0),(0,0,2),(1,0,1),(1,0,2),(1,1,0)],"O2Zn2"),
])
def test_hexagonal_axes_match_ase_and_fit_independent_cell_axes(tmp_path,name,planes,expected):
    p=prior(name)
    atoms,axes,transform,bound=prototype(p,())
    assert atoms.get_chemical_formula()==expected
    assert atoms.cell.angles()==pytest.approx([90,90,120])
    assert np.linalg.norm([1,1,0]@atoms.cell.reciprocal())==pytest.approx(np.sqrt(3)*np.linalg.norm([1,0,0]@atoms.cell.reciprocal()))
    coefficients,planes_out=reflection_lines(atoms,transform,1.3,bound)
    np.testing.assert_allclose(coefficients@(axes**-2),np.linalg.norm(planes_out@atoms.cell.reciprocal(),axis=1)**2)
    lengths=atoms.cell.lengths()*[1.001,1.001,.999]
    atoms.set_cell([*lengths,90,90,120],scale_atoms=True)
    result,_,_=generate(tmp_path,{name:p},spacing_rows(atoms,planes),sample_formula=p["formula"],holdout=[4])
    candidate=result["prototypes"][name]
    assert candidate["cell_A"]==pytest.approx(lengths,abs=1e-5)
    assert candidate["held_out_compatible"]==["xrd/4"]
    p["axis_convention"]="orthogonal"
    with pytest.raises(Blocked,match="explicit hexagonal"):
        prototype(p,())


def test_overlap_remains_visible_and_rank_deficiency_abstains(tmp_path):
    p=prior("zincite")
    atoms,*_=prototype(p,())
    rows=spacing_rows(atoms,[(1,0,0),(0,0,2),(1,0,1),(1,0,2)])
    mixed,_,_=generate(tmp_path,{"a":p,"b":p},rows,sample_formula="ZnO")
    assert mixed["prototypes"]["a"]["phase_support"]["overlapping"]==list(rows)
    assert mixed["prototypes"]["a"]["phase_support"]["unique_training"]==[]
    rows=spacing_rows(atoms,[(1,0,0),(1,1,0),(2,0,0)])
    poor,proposals,_=generate(tmp_path,{"c":p},rows,sample_formula="ZnO")
    assert poor["outcome"]=="abstained" and proposals==[]
    assert "independent cell axes" in poor["prototypes"]["c"]["reason"]


def test_reference_registration_distinguishes_material_accession_and_replacement(tmp_path):
    tools=Path(__file__).resolve().parents[3]/"tools/v32/seal_blind_validation.py"
    seal=runpy.run_path(str(tools))
    inputs=tmp_path/"prediction_inputs"
    vault=tmp_path/"reference_vault"
    inputs.mkdir()
    vault.mkdir()
    (inputs/"preregistration.json").write_text('{"cases":{"case1":{"formula":"Si"}}}',encoding="utf-8")
    (tmp_path/"predict.py").write_text("# isolated predictor",encoding="utf-8")
    template="""data_1000001
_cod_database_code 1000001
_chemical_formula_sum {symbol}
_chemical_name_mineral Silicon
_journal_name_full 'Fixture Journal'
_diffrn_ambient_temperature 300
_diffrn_radiation_type xray
_cell_length_a 5.43
_cell_length_b 5.43
_cell_length_c 5.43
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_IT_number 1
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
{symbol}1 {symbol} 0 0 0
"""
    path=vault/"reference.cif"
    declaration=dict(path=path.name,formula="Si",accession="1000001",reference_type="experimental_cod_crystal",
                     source_identity=dict(field="_journal_name_full",value="Fixture Journal"),temperature_K=300,
                     sample=dict(field="_chemical_name_mineral",value="Silicon"))
    def setup(symbol,**changes):
        raw=template.format(symbol=symbol).encode()
        path.write_bytes(raw)
        spec=dict(declaration,sha256=sha256(raw).hexdigest())
        spec.update(changes)
        (vault/"references.json").write_text(json.dumps({"case1":spec}),encoding="utf-8")
    setup("Ge")
    with pytest.raises(ValueError,match="incorrect reference formula|Incorrect reference formula"):
        seal["register"](tmp_path)
    setup("Si",accession="1000002")
    with pytest.raises(ValueError,match="Incorrect COD accession"):
        seal["register"](tmp_path)
    setup("Si",temperature_K=301)
    with pytest.raises(ValueError,match="incorrect reference temperature"):
        seal["register"](tmp_path)
    setup("Si")
    seal["register"](tmp_path)
    predictions=tmp_path/"predictions"
    predictions.mkdir()
    (predictions/"result.json").write_text('{"generated":true}',encoding="utf-8")
    seal["freeze"](tmp_path)
    seal["verify"](tmp_path)
    path.write_bytes(path.read_bytes()+b"\n# replaced\n")
    with pytest.raises(ValueError,match="Registered reference replaced"):
        seal["verify"](tmp_path)


def test_mixed_phases_cannot_train_on_indistinguishable_peak_positions(tmp_path):
    a = dict(fcc(), formula="Si")
    b = dict(a, formula="Ge", sites=[dict(element="Ge", fractional=[0,0,0])])
    atoms, *_ = prototype(a, ())
    rows = spacing_rows(atoms, [(1,1,1),(2,2,0),(3,1,1),(4,0,0)])
    mixed, proposals, _ = generate(tmp_path, {"silicon": a, "germanium": b}, rows,
                                   sample_formula=["Si", "Ge"], holdout=[3])
    assert proposals == []
    assert mixed["outcome"] == "abstained"
    assert set(mixed["phase_overlap"]) == set(rows)


def test_mixed_phases_fit_disjoint_training_and_verify_disjoint_holdout(tmp_path):
    a = dict(fcc(), cell_A=[5.43]*3)
    b = dict(a, formula="Ge", cell_A=[5.66]*3, sites=[dict(element="Ge", fractional=[0,0,0])])
    pa, *_ = prototype(a, ())
    pb, *_ = prototype(b, ())
    planes = [(1,1,1),(2,2,0),(3,1,1),(4,0,0)]
    da = spacing_rows(pa, planes)
    db = spacing_rows(pb, planes)
    rows = da | {f"xrd/{i+len(da)}": row for i,row in enumerate(db.values())}
    result, proposals, _ = generate(tmp_path, {"si":a,"ge":b}, rows, sample_formula=["Si","Ge"], holdout=[3,7])
    assert len(proposals) == 2
    assert result["prototypes"]["si"]["phase_support"]["unique_holdout"] == ["xrd/3"]
    assert result["prototypes"]["ge"]["phase_support"]["unique_holdout"] == ["xrd/7"]
    assert not result["phase_overlap"]
    assert len(result["prototypes"]["si"]["reflection_residual_d_A"]) == 3


@pytest.mark.parametrize("step,width,secondary,expected",
    [(.005,.010,True,True),(.008,.014,True,True),(.012,.021,True,True),
     (.04,.012,True,False),(.005,.010,False,False)])
def test_sharp_doublet_uses_joint_evidence_below_peak_search_distance(step,width,secondary,expected):
    p = settings("cu_ka_doublet")
    p.update(fit_half_window=8, separation_samples=30)
    x = np.arange(20,23,step)
    primary, repeat = [c["wavelength_A"] for c in p["radiation"]["components"]]
    center = 21.23
    second = np.rad2deg(2*np.arcsin(repeat/primary*np.sin(np.deg2rad(center/2))))
    y = 23 + x + 1100*np.exp(-.5*((x-center)/width)**2)
    if secondary:
        y += 545*np.exp(-.5*((x-second)/width)**2)
    y += np.random.default_rng(71).normal(0,.6,len(x))
    buffer = io.StringIO()
    np.savetxt(buffer,np.c_[x,y],delimiter=",",header="two_theta_deg,intensity",comments="")
    raw = buffer.getvalue().encode()
    if not expected:
        with pytest.raises(Blocked,match="No quantitatively resolved"):
            xrd(raw,"instrument_data",p)
        return
    row, = xrd(raw,"instrument_data",p)["peaks"]
    assert row["two_theta_deg"]==pytest.approx(center,abs=.001)
    assert row["components"][1]["fitted_two_theta_deg"]==pytest.approx(second,abs=.002)
    assert row["fit_diagnostics"]["doublet_sse"] < row["fit_diagnostics"]["single_sse"]
