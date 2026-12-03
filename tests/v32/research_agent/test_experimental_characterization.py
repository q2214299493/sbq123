"""End-to-end synthetic controls separated from public material validation."""
from copy import deepcopy
from io import BytesIO
import json

import numpy as np
import pytest
from ase.build import bulk
from ase.io import write
from ase.spacegroup import crystal
from PIL import Image

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_file
from sbq123.common.research_agent.characterization import run
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.tools import Case


SPECIMEN = dict(sample_id="S1", batch_id="Batch-A", precursors=["assay precursor"], state="reduced-annealed",
                treatments=[dict(operation="annealing", conditions="N2, 600 K, 1 h"),
                            dict(operation="reduction", conditions="H2, 400 K, 2 h")])


def save(root, name, value):
    path = root / name
    raw = json.dumps(value).encode() if isinstance(value, dict) else value
    path.write_bytes(raw)
    return dict(file=name, sha256=sha256_bytes(raw), origin="test control")


def spectroscopy(modality, observation):
    return modality, "reviewed_measurement", json.dumps(observation).encode(), {}


def make_case(tmp, monkeypatch, channels, change=lambda book: None):
    inputs = tmp / "input"
    inputs.mkdir()
    acquisitions, measurements = {}, {}
    for name, (modality, representation, raw, settings) in channels.items():
        acquisition = save(inputs, name + ".dat", raw)
        acquisitions[name] = dict(specimen=deepcopy(SPECIMEN), modality=modality, representation=representation,
                                  relationship="measured_on", artifact=acquisition,
                                  review=dict(reviewer="test operator", source_locator="identifiable test ROI"))
        measurements[name] = dict(evidence="obs", acquisition=name, settings=settings)
    change(acquisitions)
    inventory = save(inputs, "inventory.json", dict(schema="sbq123-experimental-inventory/1", acquisitions=acquisitions))
    record = save(inputs, "observation.json", dict(kind="experimental_characterization", text="observed control",
                  findings=dict(acquired="met"), characterizations=list(channels)))
    record.pop("origin")
    case = save(inputs, "case.json", dict(
        kind="scoped_research", goal="Bound characterization", question="What models fit?",
        tasks=dict(task="Test the measured constraints"), evidence=dict(obs=record),
        planning=dict(requirements=dict(acquired="Acquisition reviewed"), dependencies=dict(task=["acquired"]),
                      batches=[["obs"]]),
        experiment=dict(specimen=SPECIMEN, inventory=inventory),
    ))
    trust = save(inputs, "trust.json", dict(format="sbq123-project-trust/1", project="control",
                 records=[dict(kind="experimental_inventory", id="review", sha256=inventory["sha256"],
                               decision="approved", reviewer="test", reviewed_at="2026-12-03T14:00:00+08:00")]))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_STORE", str(inputs / trust["file"]))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_SHA256", trust["sha256"])
    plan = dict(schema="sbq123-experimental-model-plan/1", case_sha256=case["sha256"],
                measurements=measurements, references={}, candidates=[])
    return inputs, plan


def read_case(inputs):
    return Case(inputs / "case.json").execute(dict(tool="read", arguments=dict(id="obs")))


@pytest.mark.parametrize("field,value", [
    ("sample_id", "S2"), ("batch_id", "Batch-B"), ("precursors", ["different precursor"]),
    ("state", "annealed"), ("treatments", [dict(operation="annealing", conditions="air, 700 K, 3 h"),
                                          dict(operation="reduction", conditions="H2, 400 K, 2 h")]),
])
def test_valid_hash_of_wrong_sample_is_rejected(tmp_path, monkeypatch, field, value):
    inputs, _ = make_case(tmp_path, monkeypatch, dict(data=("hrtem", "instrument_data", b"real bytes", {})),
                          lambda book: book["data"]["specimen"].__setitem__(field, value))
    with pytest.raises(Blocked, match="does not belong"):
        read_case(inputs)


def test_identity_acquisition_and_operator_review(tmp_path, monkeypatch):
    inputs, _ = make_case(tmp_path, monkeypatch, dict(data=("hrtem", "instrument_data", b"real original", {})))
    record = read_case(inputs)
    assert record["characterizations"][0]["specimen"] == SPECIMEN
    assert record["characterizations"][0]["id"] == "data"
    (inputs / "data.dat").write_bytes(b"changed")
    with pytest.raises(Blocked, match="hash changed"):
        read_case(inputs)
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_STORE")
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_SHA256")
    with pytest.raises(Blocked, match="separate operator review"):
        read_case(inputs)


@pytest.mark.parametrize("mutation,message", [
    (lambda b: b["data"].__setitem__("relationship", "reference_only"), "does not belong"),
    (lambda b: b.__setitem__("other", b.pop("data")), "absent from"),
    (lambda b: b["data"]["specimen"].__setitem__("treatments", []), "conditions"),
])
def test_relationship_acquisition_and_treatment_negative(tmp_path, monkeypatch, mutation, message):
    inputs, _ = make_case(tmp_path, monkeypatch, dict(data=("hrtem", "instrument_data", b"original", {})), mutation)
    with pytest.raises(Blocked, match=message):
        read_case(inputs)


def png(array):
    out = BytesIO()
    Image.fromarray(array).save(out, format="PNG")
    return out.getvalue()


def ref(root, name, atoms):
    path = root / (name + ".vasp")
    write(path, atoms, format="vasp")
    return dict(artifact=dict(path=path.name, sha256=sha256_file(path)), format="vasp",
                origin="ASE manufactured reference", review="fixture identity checked against lattice and species")


def proposal(name, recipe, checks):
    return dict(id=name, hypothesis=name, recipe=recipe, checks=checks, assumptions=["manufactured geometry"],
                adsorption=None)


def execute(tmp, root, plan, name="output"):
    save(root, "plan.json", plan)
    return run(root / "case.json", root / "plan.json", tmp / name)


def profile(cell, hkls):
    wavelength = 1.54059
    x = np.linspace(20, 87, 1341)
    centers = np.rad2deg(2 * np.arcsin(wavelength * np.array([np.linalg.norm(np.asarray(h) @ cell.reciprocal())
                                                             for h in hkls]) / 2))
    y = 7 + .05*x + sum(a*np.exp(-.5*((x-c)/.075)**2) for a, c in zip([60, 90, 100], centers, strict=True))
    raw = "two_theta_deg,intensity\n" + "\n".join(f"{a:.8f},{b:.9f}" for a,b in zip(x, y, strict=True))
    p = dict(wavelength_A=wavelength, wavelength_sigma_A=.0001, angle_sigma_deg=.03, min_prominence=30,
             separation_samples=24, fit_half_window=8, max_peaks=3, curve=None)
    return ("xrd", "instrument_data", raw.encode(), p), centers


def test_metal_quantifies_xrd_and_fringe_preserves_facets(tmp_path, monkeypatch):
    ni = bulk("Ni", "fcc", a=3.52, cubic=True)
    xrd, centers = profile(ni.cell, [[1, 1, 1], [2, 0, 0], [2, 2, 0]])
    y, x = np.mgrid[:176, :192]
    img = np.asarray(115+65*np.cos(2*np.pi*x/8), dtype=np.uint8)
    img[154:166, 20:112] = 2
    img[158:161, 38:88] = 255
    calibration = dict(bar_roi=[20,154,112,166], length_nm=1.27, length_sigma_nm=.01, threshold=240, endpoint_sigma_px=1)
    h = ("hrtem", "instrument_data", png(img), dict(calibration=calibration, rois=[[10,10,145,144]],
         d_range_nm=[.15,.25], minimum_peak_to_median=20, minimum_cycles=4))
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=xrd, fringe=h))
    plan["references"] = dict(ni=ref(inputs, "ni", ni), cu=ref(inputs, "cu", bulk("Cu", "fcc", a=3.8, cubic=True)))
    checks = [dict(constraint=f"xrd/{i}", hkl=hkl, model_sigma=.002) for i,hkl in enumerate(
        [[1,1,1],[2,0,0],[2,2,0]])]
    checks += [dict(constraint="fringe/0", hkl=[1,1,1], model_sigma=.007)]
    slab = dict(kind="slab", reference="ni", cut=0, family=None, pair=["Ni","Ni"], removals=[])
    facet = dict(zone=[1,-1,0], edge_direction_deg=90, angle_sigma_deg=2, locator="manufactured trace and zone")
    plan["candidates"] = [
        proposal("ni111", dict(slab, miller=[1,1,1]), [*checks[:-1], dict(checks[-1], facet_review=facet)]),
        proposal("ni100", dict(slab, miller=[1,0,0]), checks),
        proposal("contradicted", dict(slab, miller=[1,1,1], reference="cu", pair=["Cu","Cu"]), checks),
    ]
    result = execute(tmp_path, inputs, plan)
    assert result["retained_alternatives"] == ["ni111", "ni100"]
    assert result["rejected_alternatives"] == ["contradicted"]
    fringe = result["measurements"]["fringe"]["values"]["fringes"][0]
    assert fringe["d_A"] == pytest.approx(2.032, abs=.012)
    assert result["candidates"]["ni111"]["constraints"]["fringe/0"]["facet_projection"]["status"] == "consistent"
    assert [p["two_theta_deg"] for p in result["measurements"]["xrd"]["values"]["peaks"]] == pytest.approx(centers, abs=.02)
    repeat = execute(tmp_path, inputs, plan, "replay")
    assert result == repeat
    for key in result["retained_alternatives"]:
        row = result["candidates"][key]
        assert row["geometry"]["sha256"] == sha256_file(tmp_path / "output" / row["geometry"]["path"])
        assert row["qualification"]["execution_authorization"] == []
        assert not row["qualification"]["scientifically_qualified_for_dft"]
        assert "measurement_sha256" in row["constraints"]["fringe/0"]


def test_metal_oxide_interface_keeps_projected_ambiguity(tmp_path, monkeypatch):
    y, x = np.mgrid[:36, :48]
    counts = np.array([1 + 80*(x<30), 1 + 100*(x>18), 1 + 80*(x>18)], dtype=np.int16)
    stream = BytesIO()
    np.save(stream, counts)
    settings = dict(elements=["Ni","Mg","O"], panels=None, thresholds_q95=[.35,.6],
                    registration="manufactured same scan grid", registration_sigma_px=.5)
    inputs, plan = make_case(tmp_path, monkeypatch, dict(maps=("stem_eds", "instrument_data", stream.getvalue(), settings)))
    # Coincident interface lattice is a manufactured two-layer control, independent of the microscopy raster.
    lower = bulk("Ni","fcc",a=4.2,cubic=True)
    upper = bulk("MgO","rocksalt",a=4.2,cubic=True)
    plan["references"] = {k:ref(inputs,k,v) for k,v in (("metal",lower),("oxide",upper))}
    recipe = dict(kind="interface", lower="metal", upper="oxide", max_strain_fraction=.03, gap_A=2.4)
    checks = [dict(constraint="maps/0", modeled_elements=["Ni","Mg","O"])]
    plan["candidates"] = [proposal("stack_a", dict(recipe, shift_fractional=[0,0]), checks),
                           proposal("stack_b", dict(recipe, shift_fractional=[.5,.5]), checks)]
    result = execute(tmp_path, inputs, plan)
    assert result["retained_alternatives"] == ["stack_a", "stack_b"]
    assert result["measurements"]["maps"]["values"]["interface_status"] == "unresolved_in_three_dimensions"
    assert result["measurements"]["maps"]["values"]["thresholds"][0]["overlaps"][0]["iou"] == pytest.approx(11/48)


def test_oxide_defects_require_complementary_composition_and_preserve_positions(tmp_path, monkeypatch):
    ce = crystal(["Ce","O"], [(0,0,0),(.25,.25,.25)], spacegroup=225, cellpar=[5.41,5.41,5.41,90,90,90])
    xrd, _ = profile(ce.cell, [[1,1,1],[2,0,0],[2,2,0]])
    fraction = dict(observable="oxygen_vacancy_fraction", value=1/24, uncertainty=.004, unit="fraction",
                    locator="synthetic independent assay", method="manufactured absolute oxygen content")
    xps = dict(observable="oxidation_state_fraction", value=.12, uncertainty=.018, unit="fraction",
               locator="synthetic photoelectron", method="manufactured fit")
    xas = dict(observable="coordination_number", value=7.7, uncertainty=.2, unit="count",
               locator="synthetic local coordination", method="manufactured EXAFS fit")
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=xrd, xps=spectroscopy("xps",xps),
                            invalid=spectroscopy("xps",fraction), comp=spectroscopy("composition",fraction),
                            xas=spectroscopy("xafs",xas)))
    plan["references"] = dict(ceria=ref(inputs,"ceria",ce))
    recipe = dict(kind="slab", reference="ceria", miller=[1,1,1], cut=0, family=None, pair=["Ce","O"], oxygen_sites=24)
    checks = [dict(constraint="comp/0",model_sigma=.003), dict(constraint="xrd/0",hkl=[1,1,1],model_sigma=.01)]
    plan["candidates"] = [proposal("vac_surface",dict(recipe,removals=[5]),checks),
                           proposal("vac_other",dict(recipe,removals=[29]),checks),
                           proposal("stoichiometric",dict(recipe,removals=[]),checks)]
    result = execute(tmp_path, inputs, plan)
    assert "invalid" in result["unresolved_measurements"]
    assert result["retained_alternatives"] == ["vac_surface", "vac_other"]
    assert result["rejected_alternatives"] == ["stoichiometric"]
    assert result["constraints"]["xas/0"]["kind"] == "coordination_number"
    assert "xas/0" in result["candidates"]["vac_surface"]["remaining_constraints"]


def test_finite_particle_population_control(tmp_path, monkeypatch):
    csv = b"diameter_nm,uncertainty_nm\n1.08,0.12\n1.01,0.12\n0.95,0.12\n"
    inputs, plan = make_case(tmp_path, monkeypatch, dict(sizes=("particle_size","reviewed_measurement",csv,{})))
    plan["references"] = dict(au=ref(inputs,"au",bulk("Au","fcc",a=4.08,cubic=True)))
    size = dict(kind="particle", reference="au", diameter_A=9.6)
    check = [dict(constraint="sizes/0", model_sigma=.13)]
    plan["candidates"] = [proposal("corner",dict(size,center_fractional=[0,0,0]),check),
                          proposal("centered",dict(size,center_fractional=[.5,.5,.5]),check)]
    result = execute(tmp_path, inputs, plan)
    assert result["retained_alternatives"] == ["corner","centered"]
    assert result["measurements"]["sizes"]["values"]["quantiles"][1] == pytest.approx(1.01)
    assert not any(result["candidates"]["corner"]["geometry"]["pbc"])
    assert result["production_status"] == "AWAITING_APPROVAL"


def test_xrd_excludes_center_fit_with_unbounded_uncertainty(monkeypatch):
    from sbq123.common.research_agent.diffraction import fit_peak

    def unidentifiable_fit(*args, **kwargs):
        return (0., 0., 1., 0., .2), np.eye(5) * 100.

    monkeypatch.setattr("scipy.optimize.curve_fit", unidentifiable_fit)
    x = np.linspace(20, 22, 21)
    with pytest.raises(Blocked, match="exceeds its local window"):
        fit_peak(x, np.exp(-((x - 21) ** 2)), 10, 5)


def test_unrecognized_reviewed_observable_never_becomes_constraint():
    from sbq123.common.research_agent.characterization import reviewed_measurement

    row = dict(observable="unsupported", value=1, uncertainty=.1, unit=None, locator="test", method="test")
    with pytest.raises(ValueError, match="Unrecognized reviewed modality"):
        reviewed_measurement(json.dumps(row).encode(), "xps", {})


def test_imported_metal_geometry_rejects_species_relative_clash(tmp_path, monkeypatch):
    from ase import Atoms

    csv = b"diameter_nm,uncertainty_nm\n1.0,0.1\n"
    inputs, plan = make_case(tmp_path, monkeypatch, dict(sizes=("particle_size", "reviewed_measurement", csv, {})))
    atoms = Atoms("Ni2", positions=[[0, 0, 0], [.9, 0, 0]], cell=[10, 10, 10], pbc=True)
    plan["references"] = dict(metal=ref(inputs, "metal", atoms))
    candidate = proposal("clash", dict(kind="reference", reference="metal", pbc=[True] * 3),
                         [dict(constraint="sizes/0", model_sigma=.1)])
    plan["candidates"] = [candidate]
    result = execute(tmp_path, inputs, plan)
    assert "overlaps" in result["candidates"]["clash"]["qualification"]["reason"]
    assert not (tmp_path / "output" / "clash").exists()
