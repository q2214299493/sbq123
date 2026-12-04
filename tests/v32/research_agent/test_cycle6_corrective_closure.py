"""Scientific contract regressions. Synthetic fixtures exercise code, not specimen validity."""
from io import BytesIO, StringIO
import json
from types import SimpleNamespace
from urllib.error import HTTPError

from ase import Atoms
from ase.build import bulk
from ase.io import write
import numpy as np
from PIL import Image
import pytest

from sbq123.common.artifacts.artifact_io import sha256_bytes, sha256_file
from sbq123.common.research_agent import atomistic_geometry, characterization, structure_recovery
from sbq123.common.research_agent.contracts import Blocked
from sbq123.common.research_agent.experimental_models import oxide_defect_candidates
from test_cycle6_structural_modeling import acquisition
from test_evidence_guided_intake import put
from test_structure_recovery import crystal


def test_cod_late_polymorph_and_next_page(tmp_path, monkeypatch):
    codes = [f"9{i:06}" for i in range(1, 31)]
    def service(url):
        if "/result?" in url:
            assert "formula=" not in url and "el1=Ni" in url
            return json.dumps([dict(file=code, formula="Ni", cellformula="Ni4",
                                    sg="I m -3 m" if code == codes[27] else "F m -3 m")
                               for code in codes]).encode()
        code = url.rsplit("/", 1)[-1][:7]
        raw = crystal(code, formula="Ni4")
        if code == codes[0]:
            return raw + b"Ni2 Ni 0.5 0.5 0 1\n_cell_formula_units_Z 1\n"
        if code == codes[27]:
            return raw.replace(b"225", b"229").replace(b"Ni4", b"Ni2") + b"_cell_formula_units_Z 1\n"
        return raw + b"_cell_formula_units_Z 1\n"
    monkeypatch.setattr(structure_recovery, "public_bytes", service)
    first = structure_recovery.recover(tmp_path / "first", formula="Ni")
    second = structure_recovery.recover(tmp_path / "second", formula="Ni", cod_offset=24)
    assert codes[27] in first["selection"]["accepted_accessions"]
    assert {r["crystal"]["space_group"] for r in first["structures"].values()} == {225, 229}
    assert first["selection"]["next_offset"] == 24
    assert second["selection"]["next_offset"] is None
    assert any(event.get("accession") == codes[0] and "symmetry-equivalent" in event["reason"]
               for event in first["events"])
    assert len(set(first["selection"]["accepted_accessions"] + second["selection"]["accepted_accessions"])) == 29


def test_cod_doped_ratio_and_real_elements(monkeypatch):
    rows = [dict(file="9000001", formula="Ce0.75Y0.25O1.875", cellformula="Ce6Y2O15"),
            dict(file="9000002", formula="Ce3YO7.5", cellformula="Ce7YO15"),
            dict(file="9000003", formula="CeO2")]
    def service(url):
        assert all(s in url for s in ("el1=Ce", "el2=O", "el3=Y", "strictmax=3"))
        return json.dumps(rows).encode()
    monkeypatch.setattr(structure_recovery, "public_bytes", service)
    assert list(structure_recovery.cod_catalog("Ce6Y2O15")[2]) == ["9000001"]
    with pytest.raises(Blocked, match="Expanded COD composition"):
        structure_recovery.decode_crystal(crystal(formula="Fe"), "9012345", "Fe", set())


def test_datacite_preserves_publication_file_and_provider_identity(tmp_path, monkeypatch):
    doi = "10.1000/dataset"
    url = "https://example.invalid/raw.zip"
    metadata = dict(doi=doi, url="https://example.invalid/dataset", relatedIdentifiers=[
        dict(relationType="IsReferencedBy", relatedIdentifierType="DOI", relatedIdentifier="https://doi.org/10.1000/Article"),
        dict(relationType="HasPart", relatedIdentifierType="URL", relatedIdentifier=url),
        dict(relationType="References", relatedIdentifierType="DOI", relatedIdentifier="malformed"),
    ])
    raw = json.dumps(dict(data=dict(id=doi, type="dois", attributes=metadata))).encode()
    def service(locator):
        if "crossref" in locator:
            raise HTTPError(locator, 404, "Not found", {}, None)
        assert locator.endswith(doi)
        return raw
    monkeypatch.setattr(structure_recovery, "public_bytes", service)
    result = structure_recovery.recover(tmp_path / "data", publication=doi, search_crystals=False)
    assert result["original_record"]["source"] == "datacite"
    assert result["original_record"]["sha256"] == sha256_bytes(raw)
    assert [(e["source"], e["status"]) for e in result["events"]] == [("crossref", "unavailable")]
    assert any(v.get("doi") == "10.1000/article" for v in result["published_links"])
    assert any(v.get("url") == url and v["kind"] == "declared_file_locator" for v in result["published_links"])
    assert any(v["kind"] == "unresolved_related_identifier" for v in result["published_links"])
    assert not result["structures"]
    metadata["doi"] = "10.1000/other"
    raw = json.dumps(dict(data=dict(id=doi, type="dois", attributes=metadata))).encode()
    wrong = structure_recovery.recover(tmp_path / "wrong", publication=doi, search_crystals=False)
    assert wrong.get("original_record") is None
    assert wrong["events"][-1]["source"] == "datacite"


@pytest.mark.parametrize("mode", ["applied", "pending", "wrong_direction", "singular", "calibration", "blocked",
                                  "different_specimen", "different_treatment"])
def test_multimodal_transform_and_blocked_exit(tmp_path, monkeypatch, mode):
    root = tmp_path / "inputs"
    root.mkdir()
    specimen = dict(sample_id="control", state="as-prepared", formula="Ni")
    ds = 3.52 / np.sqrt([3, 4, 8, 11, 12])
    xrd, xraw = acquisition(root, "x", "xrd", "reviewed_measurement",
                            dict(method="control", locator="control", uncertainty_scope="fixture",
                                 peaks=[dict(d_A=v, uncertainty_d_A=.001, reflection_family=f"f{i}")
                                        for i, v in enumerate(ds)]), {}, **specimen)
    xx = np.indices((128, 128))[1]
    pixels = np.uint8(128 + 100 * np.cos(2 * np.pi * xx / 16))
    png = BytesIO()
    Image.fromarray(pixels if mode != "blocked" else np.zeros_like(pixels)).save(png, format="PNG")
    scale = dict(nm_per_px=.0127, uncertainty_nm_per_px=.0002, reference="fixture calibration")
    image_scale = (dict(bar_roi=[2, 2, 50, 10], length_nm=1, length_sigma_nm=.01,
                        threshold=128, endpoint_sigma_px=.5) if mode == "blocked" else scale)
    h, hraw = acquisition(root, "h", "haadf_stem", "instrument_data", png.getvalue(),
                          dict(calibration=image_scale, rois=[[16, 16, 112, 112]], d_range_nm=[.14, .23],
                               minimum_peak_to_median=12, minimum_cycles=4), **specimen)
    eds = np.ones((2, 160, 160), dtype=np.uint8)
    eds[0, 23:119, 34:130] = 50
    eds[1, 130:, 110:] = 50
    cube = BytesIO()
    np.save(cube, eds)
    eds_specimen = specimen.copy()
    if mode == "different_specimen":
        eds_specimen["sample_id"] = "other"
    if mode == "different_treatment":
        eds_specimen["state"] = "reduced"
    em, eraw = acquisition(root, "e", "stem_eds", "instrument_data", cube.getvalue(),
                           dict(elements=["Ni", "O"], panels=None, thresholds_q95=[.25, .7],
                                registration="fixture aligned channels", registration_sigma_px=.2,
                                calibration=scale | ({"nm_per_px": .02} if mode == "calibration" else {})),
                           **eds_specimen)
    binding = put(root, "link.json", dict(specimen=dict(sample_id="control", state="as-prepared", treatments=[],
                   precursors=["reference material"]), source_locator="fixture identity",
                   acquisition_sha256=dict(x=xraw["sha256"], h=hraw["sha256"], e=eraw["sha256"])))
    matrix = [[0, -1, 145], [1, 0, 7]]
    landmarks = [dict(from_xy=[x, y], to_xy=[145-y, 7+x]) for x, y in ((16, 16), (80, 20), (23, 93), (92, 75))]
    if mode == "wrong_direction":
        matrix = [[0, 1, -7], [-1, 0, 145]]
    if mode == "singular":
        matrix = [[0, -1, 145], [0, 0, 7]]
    ref = put(root, "spatial.json", dict(registrations=[
        {"from": "h", "to": "e", "raw_sha256": [hraw["sha256"], eraw["sha256"]], "affine_px": matrix,
         "fiducials_px": landmarks, "rms_residual_px": .5, "locator": "fixture landmark list"}]))
    monkeypatch.setattr(characterization, "approved",
                        lambda kind, digest: mode != "pending" and kind == "experimental_spatial_registration"
                        and digest == ref["sha256"])
    doc = put(root, "intake.json", dict(schema="sbq123-characterization-intake/2", acquisitions=dict(x=xrd, h=h, e=em),
              specimen_binding=binding, spatial_registration=ref, initial_hypotheses=dict(measurement="x",
              fringe_bindings={"fcc": [dict(constraint="h/0", hkl=[1, 1, 1], model_sigma=.001)]},
              element_bindings={"fcc": [dict(constraint="e/0@h/0", modeled_elements=["Ni"])]})))
    out = tmp_path / "out"
    rc = characterization.cli(SimpleNamespace(intake=root / doc["file"], out=out, plan=None,
                                               compare_case=None, compare_plan=None))
    result = json.loads((out / "result.json").read_bytes())
    measurement = result["measurements"]["h"]
    assert measurement["acquisition"]["id"] == "h" and measurement["acquisition"]["modality"] == "haadf_stem"
    assert measurement["acquisition"]["artifact"]["sha256"] == hraw["sha256"]
    if mode == "applied":
        receipt = result["registered_spatial_relationships"][0]
        mapped = receipt["projected_measurements"]["h/0"]
        assert mapped["normal_deg"] == pytest.approx(90)
        assert mapped["roi_polygon_target_px"][0] == [129, 23]
        assert mapped["roi_polygon_target_nm"][0] == pytest.approx([129*.0127, 23*.0127])
        assert mapped["uncertainty_A"] > result["constraints"]["h/0"]["uncertainty"]
        path = out / receipt["overlay"]["path"]
        assert sha256_file(path) == receipt["overlay"]["sha256"]
        with np.load(path) as image:
            assert image["source_in_target_px"][23, 129] == pixels[16, 16]
            assert np.isnan(image["source_in_target_px"][0, 0])
        assert "e/0@h/0" in result["pooled_constraints"]
        assert result["candidates"]["bulk_fcc"]["constraints"]["h/0"]["spatial_registration"]
        assert result["candidates"]["bulk_fcc"]["constraints"]["e/0@h/0"]["registered_projection"]["elements"] == ["Ni"]
        assert rc == 0
    else:
        assert not result["candidates"] and not result["pooled_constraints"]
        assert rc == (0 if mode == "pending" else 2)
        if mode == "blocked":
            assert result["blocked_acquisitions"] == ["h"]
            assert measurement["declared_settings"]["calibration"] == image_scale
            assert result["acquisition_inputs"]["h"]["supplied_specimen"] == specimen
        if mode.startswith("different"):
            assert result["contradictions"]


@pytest.mark.parametrize("face, root, case", [
    ("top", 0, "correct"), ("bottom", 2, "correct"), ("top", 1, "interior"),
    ("top", 0, "inward"), ("top", 0, "tail"), ("top", 0, "periodic"),
    ("top", 0, "tampered_fragment"), ("top", 0, "tampered_plan"), ("top", 0, "tampered_slab"),
])
def test_adsorption_uses_exterior_periodic_geometry_and_exact_bytes(tmp_path, monkeypatch, face, root, case):
    a, b, c = ([6, 0, 0], [2, 6, 0], [1.5, -1, 14])
    tilt = np.deg2rad(42)
    rotation = np.asarray([[1, 0, 0], [0, np.cos(tilt), -np.sin(tilt)], [0, np.sin(tilt), np.cos(tilt)]])
    support = Atoms("Ni3", positions=np.array([[0, 0, 8], [2, 2, 5], [4, 3, 3]]) @ rotation.T,
                    cell=np.array([a, b, c]) @ rotation.T, pbc=[True, True, False])
    buf = StringIO()
    write(buf, support, format="vasp")
    raw = b"2\ncontrol\nC 0 0 0\nO 0 0 -3.0\n" if case == "tail" else b"1\ncontrol\nH 0 0 0\n"
    data = dict(slab=buf.getvalue().encode(), fragment=raw)
    sources = {name: dict(sha256=sha256_bytes(blob)) for name, blob in data.items()}
    normal = rotation[:, 2] * (1 if face == "top" else -1)
    offset = normal * (-1.5 if case == "inward" else 1.5)
    if case == "periodic":
        offset += support.cell[0]
    row = dict(site="one", fragment="fragment", sha256=sources["fragment"]["sha256"], surface_atom=root,
               binding_atom=0, rotation=rotation.tolist(), offset_A=offset.tolist(), contact_bounds_A=[1.49, 1.51])
    plan = dict(schema="sbq123-reviewed-rigid-adsorption/1", slab_sha256=sources["slab"]["sha256"],
                surface_family="fixture", face=face, source=dict(locator="fixture", review_scope="geometry only"),
                placements=[row])
    data["plan"] = json.dumps(plan).encode()
    sources["plan"] = dict(sha256=sha256_bytes(data["plan"]))
    monkeypatch.setattr("sbq123.common.evidence.trust.approved",
                        lambda kind, digest: kind == "adsorption_placement" and digest == sources["plan"]["sha256"])
    for label in ("fragment", "slab", "plan"):
        if case == "tampered_" + label:
            data[label] += b"\n"
    recipe = dict(plan="plan", slab="slab", surface_family="fixture")
    if case in ("correct", "periodic"):
        atomistic_geometry.reviewed_rigid_geometry(sources, data, recipe, plan, tmp_path / "out")
        value = json.loads((tmp_path / "out/result.json").read_bytes())["reviewed_placement"]
        assert value["outward_normal"] == pytest.approx(normal)
        assert value["placements"][0]["min_image_contact_A"] == pytest.approx(1.5)
        assert value["authorization"] == value["execution_authorization"] == []
        assert not value["scientifically_qualified_for_dft"]
    else:
        with pytest.raises(Blocked):
            atomistic_geometry.reviewed_rigid_geometry(sources, data, recipe, plan, tmp_path / "out")


def test_defect_orbit_full_record_survives_candidate_limit():
    pytest.importorskip("spglib")
    parent = bulk("CeO2", "fluorite", a=5.408, cubic=True)
    plan = dict(repeat=[2, 2, 1], substitution=dict(host="Ce", dopant="Y", count=2), oxygen_vacancies=1,
                formal_valences={"Ce": 4, "Y": 3, "O": -2}, electron_compensation=0, composition="Ce14Y2O31",
                source="controlled fluorite enumeration", max_candidates=21)
    structures, result = oxide_defect_candidates(parent, plan)
    preview, limited = oxide_defect_candidates(parent, plan | {"max_candidates": 3})
    assert len(structures) == len(result["orbits"]) == len(limited["orbits"]) == 21
    assert all(len(atoms) == 47 for atoms, _ in structures)
    assert sum(row["multiplicity"] for row in result["orbits"]) == result["enumerated_configuration_count"] == 3840
    assert len({mapping["dopant_pair_distances_A"] for _, mapping in preview}) == 3
    assert sum(row["status"] == "not_exported_limit" for row in limited["orbits"]) == 18
    assert [row["orbit_id"] for row in result["orbits"]] == [row["orbit_id"] for row in limited["orbits"]]
