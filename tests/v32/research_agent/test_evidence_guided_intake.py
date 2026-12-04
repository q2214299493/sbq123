"""Evidence intake tests exercise the real characterization and construction entry points."""
from io import BytesIO
import json

import numpy as np
import pytest
from PIL import Image

from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import characterization
from sbq123.common.research_agent.construction_geometry import read_bulk
from sbq123.common.research_agent.contracts import Blocked


def put(folder, name, data):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    (folder / name).write_bytes(raw)
    return dict(file=name, sha256=sha256_bytes(raw), origin="Test acquisition record")


def test_image_intake_reports_pixel_periods_then_bound_physical_constraints(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    yy, xx = np.indices((128, 128))
    img = Image.fromarray(np.uint8(128 + 100*np.cos(2*np.pi*(xx+yy)/12)))
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    ref = put(inputs, "source.png", buffer.getvalue())
    manifest = dict(schema="sbq123-characterization-intake/1",
                    modality="hrtem", representation="instrument_data", artifact=ref,
                    supplements=[])
    plan = inputs / "intake.json"
    plan.write_text(json.dumps(manifest))
    first = characterization.run_intake(plan, tmp_path / "pixels")
    rows = first["measurement"]["values"]["fringes"]
    assert any(8 < row.get("period_px", 0) < 9 for row in rows)
    assert first["constraints"] == {}
    assert "calibration" in first["missing_for_measurement"]

    metadata = dict(artifact_sha256=ref["sha256"], settings=dict(
        calibration=dict(nm_per_px=.025, uncertainty_nm_per_px=.001, reference="acquisition sidecar"),
        rois=[[0, 0, 128, 128]], d_range_nm=[.15, .3], minimum_peak_to_median=12, minimum_cycles=4))
    manifest["supplements"] = [dict(kind="user_provided", artifact=put(inputs, "meta.json", metadata))]
    plan.write_text(json.dumps(manifest))
    second = characterization.run_intake(plan, tmp_path / "physical")
    assert second["identity_status"] == "unverified"
    assert second["execution_authorization"] == []
    assert second["parameter_provenance"]["settings/calibration"][0]["kind"] == "user_provided"
    assert second["constraints"]["observed/0"]["value"] == pytest.approx(2.12, abs=.05)
    assert second["candidates"] == {}

    metadata["artifact_sha256"] = "0"*64
    manifest["supplements"][0]["artifact"] = put(inputs, "other.json", metadata)
    plan.write_text(json.dumps(manifest))
    with pytest.raises(Blocked, match="another acquisition"):
        characterization.run_intake(plan, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_text_construction_expands_only_stated_ordered_sites():
    text = b"formula: MgO\nspace_group: 225\nsetting: 1\ncell_A_deg: 4.21 4.21 4.21 90 90 90\n"
    sites = b"site: Mg 0 0 0\nsite: O 1/2 1/2 1/2\n"
    atoms = read_bulk(text + sites, "crystal_description")
    assert atoms.get_chemical_formula() == "Mg4O4"
    with pytest.raises(Blocked, match="sites"):
        read_bulk(text, "crystal_description")
    with pytest.raises(ValueError, match="Duplicate"):
        read_bulk(text + sites + b"setting: 2\n", "crystal_description")


def test_experimental_supplement_comparison_and_review_boundary(tmp_path):
    from test_experimental_characterization import cubic_prior, profile
    from ase.build import bulk

    root = tmp_path / "inputs"
    root.mkdir()
    (modality, representation, raw, settings), _ = profile(
        bulk("Ni", "fcc", a=3.52, cubic=True).cell, [[1, 1, 1], [2, 0, 0], [2, 2, 0]])
    ref = put(root, "scan.csv", raw)
    manifest = dict(schema="sbq123-characterization-intake/1", modality=modality,
                    representation=representation, artifact=ref, supplements=[])
    path = root / "intake.json"

    def execute(name):
        path.write_text(json.dumps(manifest))
        return characterization.run_intake(path, tmp_path / name)

    first = execute("angular")
    assert len(first["measurement"]["values"]["peaks"]) == 3
    assert not first["constraints"] and not first["candidates"]

    wavelength = settings["wavelength_A"]
    settings["radiation"] = dict(mode="single", components=[dict(label="test K-alpha 1", wavelength_A=wavelength)],
                                 source="manufactured profile setup")
    settings["instrument"] = dict(axis="as_measured", source="manufactured profile setup", geometry="other",
                                  radius_mm=None, shared_covariance=[
                                      [(settings["wavelength_sigma_A"]/wavelength)**2, 0, 0], [0, 0, 0], [0, 0, 0]])
    meta = dict(artifact_sha256=ref["sha256"], settings=settings, specimen=dict(sample_id="S1", formula="Ni", state="as-prepared"))
    manifest["supplements"].append(dict(kind="user_provided", artifact=put(root, "m.json", meta)))
    physical = execute("physical")
    assert len(physical["constraints"]) == 3
    assert not physical["candidates"] and physical["missing_for_model"] == ["independent_ordered_site_prior"]

    prior = dict(artifact_sha256=ref["sha256"], prototypes=dict(fcc=cubic_prior()))
    manifest["supplements"].append(dict(kind="original_literature", artifact=put(root, "prior.json", prior)))
    fitted = execute("fitted")
    candidate = fitted["candidates"]["bulk_fcc"]
    assert fitted["measurement"]["sha256"] == physical["measurement"]["sha256"]
    assert fitted["initial_hypotheses"]["prototypes"]["fcc"]["cell_A"] == pytest.approx([3.52]*3, abs=.0001)
    assert candidate["qualification"]["scientifically_qualified_for_dft"] is False
    assert candidate["parameter_provenance"]["phase_and_fractional_sites"][0]["kind"] == "original_literature"
    assert len(candidate["geometry"]["output_to_generated_index_0based"]) == 4

    opposite = dict(artifact_sha256=ref["sha256"], specimen=dict(state="reduced"))
    manifest["supplements"].append(dict(kind="original_literature", artifact=put(root, "opposite.json", opposite)))
    with pytest.raises(Blocked, match="Conflicting supplements"):
        execute("conflict")


@pytest.mark.parametrize("count", [384, 385])
def test_ordered_parent_read_respects_shared_atom_budget(count):
    import io
    from ase import Atom
    from ase.build import bulk
    from ase.io import write

    parent = bulk("Cu", "fcc", a=3.61, cubic=True).repeat((4, 4, 6))
    if count == 385:
        parent.append(Atom("Cu", [.8, .8, .8]))
    stream = io.StringIO()
    write(stream, parent, format="vasp")
    raw = stream.getvalue().encode()
    if count == 384:
        assert len(read_bulk(raw, "vasp")) == count
    else:
        with pytest.raises(ValueError, match="Invalid bulk"):
            read_bulk(raw, "vasp")


def test_modeling_assumption_uses_operator_review_and_cannot_supply_calibration(tmp_path, monkeypatch):
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_STORE", raising=False)
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_SHA256", raising=False)
    actual = "0"*64
    meta = dict(artifact_sha256=actual, settings=dict(rois=[[0, 0, 64, 64]]))
    grant = put(tmp_path, "assumption.json", meta)
    supplements = [dict(kind="user_approved_assumption", artifact=grant)]
    with pytest.raises(Blocked, match="independent hash-bound approval"):
        characterization.intake_supplements(tmp_path, supplements, actual)
    store = put(tmp_path, "review.json", dict(format="sbq123-project-trust/1", project="test",
                records=[dict(kind="modeling_assumptions", id="analysis", decision="approved", reviewer="test",
                              reviewed_at="2026-12-04T00:00:00+08:00", sha256=grant["sha256"])]))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_STORE", str(tmp_path / "review.json"))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_SHA256", store["sha256"])
    _, provenance = characterization.intake_supplements(tmp_path, supplements, actual)
    assert provenance["settings/rois"][0]["verification"] == "operator_approved"
    meta["settings"]["calibration"] = dict(nm_per_px=.01)
    supplements[0]["artifact"] = put(tmp_path, "physical.json", meta)
    with pytest.raises(Blocked, match="analysis controls only"):
        characterization.intake_supplements(tmp_path, supplements, actual)


@pytest.mark.parametrize("modality", ["hrtem", "xrd"])
def test_approved_preview_controls_govern_actual_measurement(tmp_path, monkeypatch, modality):
    import io

    inputs = tmp_path / "inputs"
    inputs.mkdir()
    if modality == "hrtem":
        yy, xx = np.indices((128, 256))
        left = 125 + 100 * np.cos(2 * np.pi * xx/8)
        right = 125 + 50 * np.cos(2 * np.pi * yy/16) + 35 * np.cos(2 * np.pi * xx/12)
        pixels = np.uint8(np.where(xx < 128, left, right))
        out = BytesIO()
        Image.fromarray(pixels).save(out, format="PNG")
        raw = out.getvalue()
        first_set, second_set = dict(rois=[[0,0,128,128]], peaks_per_roi=1), dict(rois=[[128,0,256,128]], peaks_per_roi=2, max_peaks=7)
    else:
        x = np.arange(20, 40, .01)
        y = 5 + sum(amplitude*np.exp(-.5*((x-center)/.045)**2) for center,amplitude in [(25,60),(33,100)])
        out = io.StringIO()
        np.savetxt(out,np.c_[x,y],delimiter=",",header="two_theta_deg,intensity",comments="")
        raw = out.getvalue().encode()
        first_set, second_set = dict(max_peaks=1), dict(max_peaks=2, min_prominence=45)
    artifact = put(inputs, "raw.dat", raw)
    grants = [put(inputs, f"settings{i}.json", dict(artifact_sha256=artifact["sha256"], settings=p))
              for i,p in enumerate((first_set,second_set))]
    trust = put(inputs, "trust.json", dict(format="sbq123-project-trust/1", project="tests",
                records=[dict(kind="modeling_assumptions", id=f"controls{i}", decision="approved", reviewer="test",
                    reviewed_at="2026-12-04T00:00:00+08:00", sha256=g["sha256"]) for i,g in enumerate(grants)]))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_STORE", str(inputs/"trust.json"))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_SHA256", trust["sha256"])
    runs = []
    for i, grant in enumerate(grants):
        mf = put(inputs, f"plan{i}.json", dict(schema="sbq123-characterization-intake/1", modality=modality,
            representation="instrument_data", artifact=artifact,
            supplements=[dict(kind="user_approved_assumption",artifact=grant)]))
        runs.append(characterization.run_intake(inputs/mf["file"], tmp_path/f"out{i}"))
    if modality == "hrtem":
        periods = [r["measurement"]["values"]["fringes"][0]["period_px"] for r in runs]
        assert periods == pytest.approx([8,16],abs=.1)
        assert [sum("period_px" in row for row in r["measurement"]["values"]["fringes"]) for r in runs] == [1,2]
        assert runs[1]["parameter_provenance"]["settings/max_peaks"][0]["application"] == "not_applied"
    else:
        assert [len(r["measurement"]["values"]["peaks"]) for r in runs] == [1,2]
    for result, requested in zip(runs,(first_set,second_set),strict=True):
        controls = result["measurement"]["analysis_parameters"]
        assert controls["requested"] == controls["approved"] == requested
        applied = requested.keys() - controls["unapplied"].keys()
        assert all(controls["applied"][k] == requested[k] for k in applied)
        assert not (controls["defaults"].keys() & requested.keys())
        assert all(result["parameter_provenance"]["settings/"+k][0]["application"]=="applied" for k in applied)


def test_intake_validate_nominal_and_report_blocked_cli(tmp_path, capsys):
    from argparse import Namespace

    root = tmp_path/"inputs"
    root.mkdir()
    out = BytesIO()
    Image.fromarray(np.zeros((8,8),dtype=np.uint8)).save(out,format="PNG")
    ref = put(root,"image.png",out.getvalue())
    manifest = dict(schema="sbq123-characterization-intake/1",modality="hrtem",representation="instrument_data",
                    artifact=ref,supplements=[])
    p = root/"intake.json"
    p.write_text(json.dumps(manifest))
    args = Namespace(intake=p,plan=None,compare_case=None,compare_plan=None,out=tmp_path/"out")
    assert characterization.cli(args)==2
    cli = json.loads(capsys.readouterr().out)
    assert cli["status"]=="BLOCKED" and cli["reason"]
    record = json.loads((args.out/"result.json").read_text())
    assert "indexed_fringe_assignment" in record["missing_for_model"]
    assert record["initial_hypotheses"]["reason_code"]=="measurement_blocked"
    supplemental = put(root,"metadata.json",dict(artifact_sha256=ref["sha256"],settings=dict(calibration=dict(nm_per_px=.01))))
    manifest["supplements"]=[dict(kind="user_provided",artifact=supplemental)]
    p.write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match="calibration.*reference"):
        characterization.run_intake(p,tmp_path/"bad")


def test_periodic_literature_coordinates_preserve_species_and_mapping():
    from sbq123.common.research_agent.construction_geometry import expand_ordered_crystal

    sites = [dict(element="Fe",fractional=[-.17,1.24,-1]),dict(element="O",fractional=[.51,.63,.72])]
    atom = expand_ordered_crystal("FeO",1,1,[4,5,6,90,90,90],sites)
    assert atom.get_chemical_symbols()==["Fe","O"]
    assert atom.get_scaled_positions() == pytest.approx(np.array([[.83,.24,0],[.51,.63,.72]]))
    assert atom.arrays["spacegroup_kinds"].tolist()==[0,1]
    sites[0]["fractional"][0]=float("nan")
    with pytest.raises(ValueError,match="finite fractional"):
        expand_ordered_crystal("FeO",1,1,[4,5,6,90,90,90],sites)
