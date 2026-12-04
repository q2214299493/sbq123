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
