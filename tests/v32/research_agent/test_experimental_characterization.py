"""End-to-end synthetic controls separated from public material validation."""
from copy import deepcopy
from io import BytesIO, StringIO
import json

import numpy as np
import pytest
from ase import Atoms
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


def make_case(tmp, monkeypatch, channels, change=lambda book: None, *, specimen=SPECIMEN):
    inputs = tmp / "input"
    inputs.mkdir()
    acquisitions, measurements = {}, {}
    for name, (modality, representation, raw, settings) in channels.items():
        acquisition = save(inputs, name + ".dat", raw)
        acquisitions[name] = dict(specimen=deepcopy(specimen), modality=modality, representation=representation,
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
        experiment=dict(specimen=specimen, inventory=inventory),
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


def test_publication_sample_is_admitted_without_implying_batch(tmp_path, monkeypatch):
    specimen = {k: v for k, v in SPECIMEN.items() if k != "batch_id"}
    specimen["publication_identity"] = dict(doi="10.1000/test", sample_label="Published specimen A")
    channels = dict(saed=spectroscopy("saed", dict(observable="interplanar_spacing", value=2.1,
                                                    uncertainty=.02, unit="A", locator="Figure 2a", method="indexing")),
                    xafs=spectroscopy("xafs", dict(observable="bond_length", value=2.2,
                                                    uncertainty=.03, unit="A", locator="Figure 3", method="EXAFS")))

    def bind_locators(book):
        for key, row in book.items():
            row["review"]["source_locator"] = f"https://doi.org/10.1000/test specimen A {key}"

    inputs, plan = make_case(tmp_path, monkeypatch, channels, bind_locators, specimen=specimen)
    result = execute(tmp_path, inputs, plan)
    pair, = result["evidence_relationships"]
    assert pair["outcome"] == "COMPATIBLE"
    assert pair["claims"]["same_specimen"] == pair["claims"]["same_source"] == "same"
    assert pair["claims"]["same_batch"] == "unknown"
    assert pair["claims"]["structural_compatibility"] == "unknown"
    assert result["execution_authorization"] == []
    assert result["production_status"] == "AWAITING_APPROVAL"
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_STORE")
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_SHA256")
    with pytest.raises(Blocked, match="separate operator review"):
        read_case(inputs)


@pytest.mark.parametrize("issue", ["missing_locator", "different_publication_sample", "missing_identity"])
def test_publication_identity_cannot_override_acquisition_binding(tmp_path, monkeypatch, issue):
    specimen = {k: v for k, v in SPECIMEN.items() if k != "batch_id"}
    if issue != "missing_identity":
        specimen["publication_identity"] = dict(doi="10.1000/test", sample_label="A")

    def issue_with_row(book):
        if issue == "different_publication_sample":
            book["data"]["specimen"]["publication_identity"]["sample_label"] = "B"
            book["data"]["review"]["source_locator"] = "https://doi.org/10.1000/test Figure 3"

    inputs, _ = make_case(tmp_path, monkeypatch, dict(data=("hrtem", "instrument_data", b"original", {})),
                          issue_with_row, specimen=specimen)
    with pytest.raises(Blocked, match="acquisition locator|does not belong|batch_id"):
        read_case(inputs)


@pytest.mark.parametrize("change,shared,expected,claim,value", [
    (None, False, "UNCERTAIN", "same_batch", "unknown"),
    ("batch", True, "CONFLICTED", "same_batch", "distinct"),
    ("state", True, "CONFLICTED", "same_treatment", "distinct"),
    ("material", False, "CONFLICTED", "same_material", "distinct"),
    ("phase", True, "CONFLICTED", "structural_compatibility", "distinct"),
    ("morphology", True, "CONFLICTED", "structural_compatibility", "distinct"),
    ("different_scope", True, "COMPATIBLE", "structural_compatibility", "unknown"),
])
def test_compatibility_does_not_conflate_distinct_claims(change, shared, expected, claim, value):
    from sbq123.common.research_agent.experimental_evidence import assess_relationship

    left = dict(specimen=deepcopy(SPECIMEN), artifact=dict(sha256="a" * 64, origin="local record"),
                review=dict(source_locator="local record"),
                comparison=dict(scope="indexed feature in film", material="Ni alloy", phase="fcc"))
    right = deepcopy(left)
    if change == "batch":
        right["specimen"]["batch_id"] = "Batch-B"
    if change == "state":
        right["specimen"].update(state="annealed", treatments=SPECIMEN["treatments"][:1])
    if change == "material":
        right["comparison"]["material"] = "Cu alloy"
    if change in ("phase", "different_scope"):
        right["comparison"]["phase"] = "bcc"
    if change == "different_scope":
        right["comparison"]["scope"] = "separate substrate"
    if change == "morphology":
        left["comparison"]["morphology"], right["comparison"]["morphology"] = "plate", "needle"
    assessed = assess_relationship(left, right, [], [], shared_inventory=shared)
    assert assessed["outcome"] == expected
    assert assessed["claims"][claim] == value
    assert any(row["claim"] == "same_artifact_bytes" for row in assessed["supporting_evidence"])


@pytest.mark.parametrize("second,expected", [(2.02, "same"), (2.24, "distinct")])
def test_scoped_quantitative_disagreement_gates_modeling(tmp_path, monkeypatch, second, expected):
    def row(value, locator):
        return spectroscopy("saed", dict(observable="interplanar_spacing", value=value, uncertainty=.01,
                                         unit="A", locator=locator, method="SAED indexing"))

    def bind_scope(book):
        for entry in book.values():
            entry["comparison"] = dict(scope="identified experimental film", feature="same indexed hkl")

    inputs, plan = make_case(tmp_path, monkeypatch, dict(first=row(2.0, "first"), second=row(second, "second")), bind_scope)
    if expected == "distinct":
        plan["candidates"] = [{"id": "unreachable_without_resolving_conflict"}]
    result = execute(tmp_path, inputs, plan)
    pair, = result["evidence_relationships"]
    assert pair["claims"]["same_specimen"] == "same"
    assert pair["claims"]["structural_compatibility"] == expected
    assert pair["outcome"] == ("COMPATIBLE" if expected == "same" else "CONFLICTED")
    assert result["modeling_admission"] == ("admitted_evidence_scope" if expected == "same" else "conflicted_evidence")
    assert len(result["constraints"]) == 2


def test_cross_case_comparison_keeps_separate_model_inputs(tmp_path, monkeypatch):
    stores = []
    plans = []
    for key, batch, value in (("first", "Batch-A", 2.0), ("second", "Batch-B", 2.01)):
        parent = tmp_path / key
        parent.mkdir()
        signal = spectroscopy("saed", dict(observable="interplanar_spacing", value=value, uncertainty=.02,
                                              unit="A", locator=key, method="SAED"))
        specimen = dict(SPECIMEN, batch_id=batch)
        inputs, plan = make_case(parent, monkeypatch, dict(signal=signal), specimen=specimen)
        stores.extend(dict(row, id=key) for row in json.loads((inputs / "trust.json").read_bytes())["records"])
        save(inputs, "plan.json", plan)
        plans.append((inputs / "case.json", inputs / "plan.json"))
    trust = save(tmp_path, "combined-trust.json", dict(format="sbq123-project-trust/1", project="control", records=stores))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_STORE", str(tmp_path / trust["file"]))
    monkeypatch.setenv("SBQ123_PROJECT_TRUST_SHA256", trust["sha256"])
    result = run(*plans[0], tmp_path / "compare", compare_with=plans[1])
    pair, = result["cross_case_relationships"]["relationships"]
    assert pair["outcome"] == "UNCERTAIN"
    assert pair["claims"]["same_batch"] == "unknown"
    assert pair["left_sha256"] != pair["right_sha256"]
    constraint, = result["constraints"].values()
    assert constraint["value"] == 2.0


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


def cubic_prior(element="Ni", a=3.50, group=225, role="sample"):
    return dict(role=role, source=dict(doi="10.1000/prototype", locator="synthetic test fixture"),
                formula=element, space_group=group, setting=1, cell_A=[a]*3, relative_cell_bound=.01,
                sites=[dict(element=element, fractional=[0, 0, 0])], surfaces=[])


def test_experiment_generates_initial_bulk_and_exploratory_slab_without_seed_file(tmp_path, monkeypatch):
    actual = bulk("Ni", "fcc", a=3.52, cubic=True)
    control, _ = profile(actual.cell, [[1,1,1], [2,0,0], [2,2,0]])
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control))
    prior = cubic_prior()
    prior["surfaces"] = [dict(miller=[1,0,0], source=dict(doi="10.1000/facet", locator="synthetic facet"))]
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula="Ni", prototypes=dict(fcc=prior))
    result = execute(tmp_path, inputs, plan)
    assert plan["references"] == {} and plan["candidates"] == []
    fit = result["initial_hypotheses"]["prototypes"]["fcc"]
    assert fit["cell_A"] == pytest.approx([3.52]*3, abs=1e-4)
    assert set(result["retained_alternatives"]) == {"bulk_fcc", "slab1_fcc"}
    for candidate in result["candidates"].values():
        assert candidate["qualification"]["geometry_validated"]
        assert not candidate["qualification"]["scientifically_qualified_for_dft"]
        assert not candidate["qualification"]["execution_authorization"]
        assert candidate["geometry"]["sha256"] == sha256_file(tmp_path / "output" / candidate["geometry"]["path"])
    assert "surface and termination remain unverified" in result["candidates"]["slab1_fcc"]["assumptions"][-1]
    assert result == execute(tmp_path, inputs, plan, "deterministic-replay")


@pytest.mark.parametrize("hkl,outcome", [([1,1,1], "consistent_hypothesis"), ([2,0,0], "rejected")])
def test_joint_xrd_and_admitted_fringe_can_change_candidate_admission(tmp_path, monkeypatch, hkl, outcome):
    control, _ = profile(bulk("Ni", "fcc", a=3.52, cubic=True).cell, [[1,1,1], [2,0,0], [2,2,0]])
    image = np.tile(125 + 70 * np.cos(2 * np.pi * np.arange(160) / 8), (100, 1)).astype(np.uint8)
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control,
                            fringe=("hrtem", "instrument_data", png(image), FRINGE_SETTINGS)))
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula="Ni", prototypes=dict(fcc=cubic_prior()),
                                      fringe_bindings=dict(fcc=[dict(constraint="fringe/0", hkl=hkl, model_sigma=0)]))
    result = execute(tmp_path, inputs, plan)
    row = result["candidates"]["bulk_fcc"]
    assert row["qualification"]["outcome"] == outcome
    assert not row["qualification"]["scientifically_qualified_for_dft"]
    assert bool(row["geometry"]) == (outcome == "consistent_hypothesis")
    assert row["constraints"]["fringe/0"]["measurement_sha256"] == result["measurements"]["fringe"]["sha256"]
    assert result["initial_hypotheses"]["prototypes"]["fcc"]["cell_A"] == pytest.approx([3.52]*3, abs=1e-4)


def test_initial_model_abstains_when_required_fringe_is_unavailable(tmp_path, monkeypatch):
    control, _ = profile(bulk("Ni", "fcc", a=3.52, cubic=True).cell, [[1,1,1], [2,0,0], [2,2,0]])
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control))
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula="Ni", prototypes=dict(fcc=cubic_prior()),
                                      fringe_bindings=dict(fcc=[dict(constraint="xrd/0", hkl=[1,1,1], model_sigma=0)]))
    result = execute(tmp_path, inputs, plan)
    assert result["initial_hypotheses"]["outcome"] == "abstained"
    assert "admitted measurement binding" in result["initial_hypotheses"]["reason"]
    assert not result["candidates"]


@pytest.mark.parametrize("mode", ["consistent", "wrong_angle", "wrong_spacing", "different_acquisition"])
def test_joint_xrd_requires_compatible_projected_fringe_angle(tmp_path, monkeypatch, mode):
    cell = bulk("Ni", "fcc", a=3.52, cubic=True).cell
    control, _ = profile(cell, [[1,1,1], [2,0,0], [2,2,0]])
    y, x = np.mgrid[:100, :160]
    raster = png((125 + 50*np.cos(2*np.pi*x*.25/1.76) + 50*np.cos(2*np.pi*y*.25/(3.52/np.sqrt(8)))).astype(np.uint8))
    first = ("hrtem", "instrument_data", raster, dict(FRINGE_SETTINGS, d_range_nm=[.161,.19]))
    second = dict(FRINGE_SETTINGS, d_range_nm=[.113,.138])
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control, first=first,
                             second=("hrtem", "instrument_data", raster, second)))
    if mode != "different_acquisition":
        plan["measurements"]["second"]["acquisition"] = "first"
    planes = [[2,0,0], [2,2,0] if mode == "wrong_angle" else [0,2,2]]
    if mode == "wrong_spacing":
        planes[1] = [0,4,4]  # Same direction and angle, different lattice spacing.
    pair = ["first/0", "second/0"]
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula="Ni", prototypes=dict(fcc=cubic_prior()),
                                      fringe_bindings=dict(fcc=[dict(constraint=k,hkl=h,model_sigma=0)
                                                               for k,h in zip(pair,planes,strict=True)]),
                                      orientation_pairs=dict(fcc=pair))
    row = execute(tmp_path, inputs, plan)["candidates"]["bulk_fcc"]
    if mode == "different_acquisition":
        assert row["qualification"]["outcome"] == "unresolved"
        assert "same calibrated image and ROI" in row["qualification"]["reason"]
        return
    angular = row["constraints"]["first/0"]["projected_orientation"]
    if mode == "wrong_spacing":
        assert angular["zone_axis_hypothesis"] is None
        assert angular["status"] == "unresolved"
        assert row["constraints"]["first/0"]["status"] == "consistent"
        assert row["constraints"]["second/0"]["status"] == "inconsistent"
        assert row["qualification"]["outcome"] == "rejected" and not row["geometry"]
        return
    assert angular["measured"] == pytest.approx(90)
    assert row["constraints"]["second/0"]["status"] == "consistent"
    assert not row["qualification"]["scientifically_qualified_for_dft"]
    if mode == "consistent":
        assert angular["zone_axis_hypothesis"] == [0,1,-1] and row["geometry"]
    else:
        assert angular["model"] == pytest.approx(45) and angular["zone_axis_hypothesis"] is None
        assert row["qualification"]["outcome"] == "rejected" and not row["geometry"]


@pytest.mark.parametrize("fraction,outcome", [(0.5, "consistent_hypothesis"), (0.2, "rejected")])
def test_vacancy_candidate_checks_actual_parent_oxygen_count(tmp_path, monkeypatch, fraction, outcome):
    observed = dict(observable="oxygen_vacancy_fraction", value=fraction, uncertainty=.02, unit="fraction",
                    locator="synthetic composition", method="test only")
    inputs, plan = make_case(tmp_path, monkeypatch, dict(composition=spectroscopy("composition", observed)))
    parent = Atoms("MgOO", positions=[[0,0,0],[1.9,0,0],[0,3.1,0]], cell=[9,9,9], pbc=True)
    buffer = StringIO()
    write(buffer, parent, format="vasp", direct=True)
    data = save(inputs, "parent.vasp", buffer.getvalue().encode())
    plan["references"]["parent"] = dict(artifact=dict(path=data["file"], sha256=data["sha256"]),
                                        format="vasp", origin="synthetic parent", review="test fixture")
    defect = dict(parent_formula="MgO2", formula="MgO", vacancy="O",
                  anchors_A=[dict(parent_index=1, distance_A=1.9, uncertainty_A=.02)])
    plan["candidates"] = [dict(id="vacancy", hypothesis="Ordered parent with one missing site",
                               assumptions=["Site distances supplied as a structural hypothesis"],
                               recipe=dict(kind="vacancy", reference="parent", defect=defect),
                               checks=[dict(constraint="composition/0", model_sigma=0)], adsorption=None)]
    row = execute(tmp_path, inputs, plan)["candidates"]["vacancy"]
    assert row["constraints"]["composition/0"]["model"] == .5
    assert row["qualification"]["outcome"] == outcome
    assert not row["qualification"]["scientifically_qualified_for_dft"]
    if row["geometry"]:
        assert row["geometry"]["output_to_parent_index_0based"] == [0,2]


def test_autonomous_alternatives_and_incompatible_prototype_are_preserved(tmp_path, monkeypatch):
    fcc = bulk("Ni", "fcc", a=3.52, cubic=True)
    bcc = bulk("Cu", "bcc", a=3.10, cubic=True)
    fcc_scan, _ = profile(fcc.cell, [[1,1,1], [2,0,0], [2,2,0]])
    bcc_scan, _ = profile(bcc.cell, [[1,1,0], [2,0,0], [2,1,1]])
    x, y = np.loadtxt(BytesIO(fcc_scan[2]), delimiter=",", skiprows=1, unpack=True)
    y += np.loadtxt(BytesIO(bcc_scan[2]), delimiter=",", skiprows=1, usecols=1)
    mixed = "two_theta_deg,intensity\n" + "\n".join(f"{pos},{value}" for pos, value in zip(x, y, strict=True))
    control = (*fcc_scan[:2], mixed.encode(), dict(fcc_scan[3], max_peaks=6))
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control))
    priors = dict(first=cubic_prior(), second=cubic_prior("Cu", a=3.09, group=229),
                  wrong_lattice=cubic_prior(a=4.2, group=229), wrong_elements=cubic_prior("Co"))
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula=["Ni","Cu"], prototypes=priors)
    result = execute(tmp_path, inputs, plan)
    assert result["retained_alternatives"] == ["bulk_first", "bulk_second"]
    tested = result["initial_hypotheses"]["prototypes"]
    assert tested["first"]["indexed"].keys().isdisjoint(tested["second"]["indexed"])
    assert tested["wrong_lattice"]["outcome"] == "rejected_in_scope"
    assert "Composition differs" in tested["wrong_elements"]["reason"]
    assert result["structure_identification"] == "unresolved"


def test_registered_xrd_holdout_does_not_change_coordinates(tmp_path):
    from sbq123.common.research_agent.initial_structure import generate

    priors = dict(fcc=cubic_prior())
    indices = (3, 4, 8, 11)
    rows = {f"xrd/{i}": dict(kind="diffraction_spacing", value=3.52/np.sqrt(index), uncertainty=.002)
            for i,index in enumerate(indices)}
    a, b = tmp_path / "aligned", tmp_path / "contradicted"
    a.mkdir()
    b.mkdir()
    matched, _, refs = generate(a, priors, rows, sample_formula="Ni", holdout=[3])
    rows["xrd/3"]["value"] = 1.033
    failed, _, other_refs = generate(b, priors, rows, sample_formula="Ni", holdout=[3])
    assert refs["fcc"]["artifact"]["sha256"] == other_refs["fcc"]["artifact"]["sha256"]
    assert "xrd/3" not in matched["prototypes"]["fcc"]["indexed"]
    assert matched["prototypes"]["fcc"]["held_out_compatible"] == ["xrd/3"]
    assert failed["prototypes"]["fcc"]["held_out_compatible"] == []
    assert failed["peak_attribution"]["xrd/3"]["partition"] == "holdout"


def test_crystal_and_substrate_share_possible_peaks_without_using_them_to_fit(tmp_path):
    from sbq123.common.research_agent.initial_structure import generate

    priors = dict(fcc=cubic_prior(), substrate=cubic_prior("Fe", a=2.874, group=229, role="substrate"))
    rows = {f"xrd/{i}": dict(kind="diffraction_spacing", value=3.52/np.sqrt(index), uncertainty=.002)
            for i,index in enumerate((3, 4, 8, 11))}
    result, _, _ = generate(tmp_path, priors, rows, sample_formula="Ni")
    assert "xrd/0" in result["possible_substrate_peaks"]
    assert "fcc" in result["peak_attribution"]["xrd/0"]["compatible_candidates"]
    assert "xrd/0" not in result["prototypes"]["fcc"]["indexed"]


def test_uniform_eds_channels_are_not_interface_support():
    from sbq123.common.research_agent.characterization import constraints_for, measures
    from sbq123.common.research_agent.experimental_models import interface_projection

    raw = BytesIO()
    np.save(raw, np.full((2, 12, 12), 7, dtype=np.int16))
    measurement = measures(dict(modality="stem_eds", representation="instrument_data"), raw.getvalue(),
                           dict(elements=["Fe","O"], panels=None, thresholds_q95=[.4,.7],
                                registration="synthetic spacing", registration_sigma_px=0))
    c = constraints_for("eds", "stem_eds", measurement)["eds/0"]
    assert c["unresolved_channels"] == ["Fe","O"]
    assert c["uncertainty"]["threshold_checks"][0]["overlaps"][0]["iou"] == 1
    assert interface_projection(c, ["Fe","O"])["status"] == "unresolved"


@pytest.mark.parametrize("cause", ["too_few_peaks", "substrate_overlap", "target_prior"])
def test_initial_geometry_abstains_without_independent_lines(tmp_path, monkeypatch, cause):
    actual = bulk("Ni", "fcc", a=3.52, cubic=True)
    control, _ = profile(actual.cell, [[1,1,1], [2,0,0], [2,2,0]])
    if cause == "too_few_peaks":
        control[-1]["max_peaks"] = 2
    specimen = deepcopy(SPECIMEN)
    specimen["publication_identity"] = dict(doi="10.1000/prototype", sample_label="test sample")

    def bind(book):
        book["xrd"]["review"]["source_locator"] = "https://doi.org/10.1000/prototype Figure 1"

    options = dict(change=bind, specimen=specimen) if cause == "target_prior" else {}
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control), **options)
    priors = dict(fcc=cubic_prior())
    if cause == "substrate_overlap":
        priors["substrate"] = cubic_prior("Cu", a=3.52, role="substrate")
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula="Ni", prototypes=priors)
    result = execute(tmp_path, inputs, plan)
    audit = result["initial_hypotheses"]
    assert audit["outcome"] == "abstained" and not result["candidates"]
    assert not (tmp_path / "output" / "prototype-seeds").exists()
    if cause == "substrate_overlap":
        assert set(audit["possible_substrate_peaks"]) == {"xrd/0", "xrd/1", "xrd/2"}
    if cause == "target_prior":
        assert "Target publication" in audit["prototypes"]["fcc"]["reason"]


def test_initial_hypotheses_preserve_inventory_review_and_exclude_coordinate_inputs(tmp_path, monkeypatch):
    control, _ = profile(bulk("Ni", "fcc", a=3.52, cubic=True).cell, [[1,1,1], [2,0,0], [2,2,0]])
    inputs, plan = make_case(tmp_path, monkeypatch, dict(xrd=control))
    plan["initial_hypotheses"] = dict(measurement="xrd", sample_formula="Ni", prototypes=dict(fcc=cubic_prior()))
    plan["references"]["target"] = {}
    with pytest.raises(ValueError, match="empty caller"):
        execute(tmp_path, inputs, plan)
    plan["references"] = {}
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_STORE")
    monkeypatch.delenv("SBQ123_PROJECT_TRUST_SHA256")
    with pytest.raises(Blocked, match="separate operator review"):
        execute(tmp_path, inputs, plan)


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



@pytest.mark.parametrize("kind", ["reference", "particle", "interface"])
def test_oxygen_fraction_requires_a_verified_slab_recipe(kind, tmp_path):
    from ase import Atoms
    from sbq123.common.research_agent.experimental_models import check_observation, prepare

    with pytest.raises(Blocked, match="verified slab removal"):
        prepare(tmp_path, dict(kind=kind, oxygen_sites=8), {})
    model = Atoms("Ce4O7")
    measurement = dict(kind="oxygen_vacancy_fraction", value=.125, uncertainty=.01)
    result = check_observation(measurement, model, None, dict(kind=kind, oxygen_sites=8),
                               dict(constraint="composition/0", model_sigma=.01))
    assert result["status"] == "inapplicable"


def stack_input(cell):
    # Use explicit POSCAR text to preserve the audit inputs' signed axes.
    cell_lines = "\n".join(" ".join(str(q) for q in v) for v in cell)
    return f"interface\n1.0\n{cell_lines}\nNi\n1\nDirect\n0.2 0.3 0.5\n".encode()


STACK_CELL = np.diag([4.0, 4.4, 18.0])
STACK_RECIPE = dict(max_strain_fraction=.02, gap_A=2.4, shift_fractional=[0., 0.])


@pytest.mark.parametrize("modification", ["left_hand", "tilted_c", "downward_double_flip", "sheared_ab"])
def test_interface_rejects_incompatible_basis_before_stack(modification):
    from sbq123.common.research_agent.experimental_models import stack_interface

    upper = STACK_CELL.copy()
    if modification == "left_hand":
        upper[1] *= -1
    elif modification == "tilted_c":
        upper[2, 0] = 1.7
    elif modification == "downward_double_flip":
        upper[1:] *= -1
    else:
        upper[1, 0] = .9
    with pytest.raises((Blocked, ValueError)):
        stack_interface([stack_input(STACK_CELL), stack_input(upper)], [dict(format="vasp")]*2, STACK_RECIPE)


def test_interface_accepts_proper_in_plane_rotation():
    from sbq123.common.research_agent.experimental_models import stack_interface

    phi = np.deg2rad(37.)
    r = np.array([[np.cos(phi), np.sin(phi), 0], [-np.sin(phi), np.cos(phi), 0], [0, 0, 1]])
    stack = stack_interface([stack_input(STACK_CELL), stack_input(STACK_CELL @ r)],
                            [dict(format="vasp")]*2, STACK_RECIPE)
    assert np.linalg.det(stack.cell) > 0 and stack.cell[2, 2] > 0
    assert stack.positions[1, :2] == pytest.approx(stack.positions[0, :2])
    assert np.ptp(stack.positions[:, 2]) == pytest.approx(2.4)


FRINGE_SETTINGS = dict(calibration=dict(nm_per_px=.025, uncertainty_nm_per_px=.0005, reference="test calibration"),
                       rois=[[0, 0, 160, 100]], d_range_nm=[.15, .28],
                       minimum_peak_to_median=20, minimum_cycles=4)


@pytest.mark.parametrize("degrees", [0, 27, 45, 74, 90])
def test_hrtem_step_edge_has_no_strict_two_dimensional_peak(degrees):
    from sbq123.common.research_agent.measurement_images import lattice

    y, x = np.mgrid[:100, :160]
    angle = np.deg2rad(degrees)
    step = np.cos(angle) * (x - 79.5) + np.sin(angle) * (y - 49.5)
    image = np.where(step >= 0, 230, 25).astype(np.uint8)
    row, = lattice(png(image), FRINGE_SETTINGS)["fringes"]
    assert row["status"] == "unresolved"


def test_hrtem_periodic_fringe_carries_native_angular_resolution():
    from sbq123.common.research_agent.characterization import constraints_for
    from sbq123.common.research_agent.measurement_images import lattice

    image = np.tile(125 + 70 * np.cos(2 * np.pi * np.arange(160) / 8), (100, 1)).astype(np.uint8)
    result = lattice(png(image), FRINGE_SETTINGS)
    row, = result["fringes"]
    assert row["d_A"] == pytest.approx(2, abs=.02)
    measured = row["uncertainty_projected_normal_deg"]
    assert measured == pytest.approx(np.rad2deg(.5/(100*.125)))
    assert constraints_for("fft", "hrtem", result)["fft/0"]["uncertainty_normal_deg"] == measured


@pytest.mark.parametrize("kind", ["crossed", "step", "noise"])
def test_same_band_equal_spacing_crossed_fringe_and_orientation(tmp_path, monkeypatch, kind):
    y,x = np.mgrid[:160,:160]
    a = 3.52
    d = a/np.sqrt(3)
    phi = np.arccos(1/3)
    if kind == "crossed":
        values = 125+55*np.cos(2*np.pi*x*.25/d)+48*np.cos(2*np.pi*(x*np.cos(phi)+y*np.sin(phi))*.25/d)
    elif kind == "step":
        values = np.where(.7*x+.3*y < 74,25,230)
    else:
        values = np.random.default_rng(701).normal(125,15,(160,160))
    source = png(np.clip(values,0,255).astype(np.uint8))
    settings = dict(FRINGE_SETTINGS,rois=[[0,0,160,160]],d_range_nm=[.178,.232],peaks_per_roi=2)
    if kind != "crossed":
        from sbq123.common.research_agent.measurement_images import lattice
        assert all(row["status"] == "unresolved" for row in lattice(source,settings)["fringes"])
        return
    control,_ = profile(bulk("Ni","fcc",a=a,cubic=True).cell,[[1,1,1],[2,0,0],[2,2,0]])
    inputs,plan = make_case(tmp_path,monkeypatch,dict(xrd=control,fft=("hrtem","instrument_data",source,settings)))
    pair = ["fft/0","fft/1"]
    hkl = [[1,-1,1],[1,-1,-1]]
    plan["initial_hypotheses"] = dict(measurement="xrd",sample_formula="Ni",prototypes=dict(fcc=cubic_prior()),
        fringe_bindings=dict(fcc=[dict(constraint=k,hkl=h,model_sigma=0) for k,h in zip(pair,hkl,strict=True)]),
        orientation_pairs=dict(fcc=pair))
    result = execute(tmp_path,inputs,plan)
    row = result["candidates"]["bulk_fcc"]
    assert row["qualification"]["outcome"]=="consistent_hypothesis"
    orientation = row["constraints"][pair[0]]["projected_orientation"]
    assert orientation["zone_axis_hypothesis"]==[1,1,0]
    assert orientation["measured"]==pytest.approx(np.rad2deg(phi),abs=1.5)


def test_facet_combines_independent_edge_and_fft_uncertainties():
    from sbq123.common.research_agent.experimental_models import facet_result

    ni = bulk("Ni", "fcc", a=3.52, cubic=True)
    measured = dict(normal_deg=0, uncertainty_normal_deg=2.0)
    review = dict(zone=[1,-1,0], edge_direction_deg=87, angle_sigma_deg=1., locator="test edge")
    result = facet_result(measured, ni, [1,1,1], [1,1,1], review)
    assert result["tolerance_2sigma"] == pytest.approx(2*np.sqrt(5))
    assert result["status"] == "consistent"
    assert facet_result(measured, ni, [1,1,1], [1,1,1], dict(review, edge_direction_deg=82))["status"] == "inconsistent"


def test_particle_is_invariant_when_reference_atoms_move_by_lattice_vectors():
    from sbq123.common.research_agent.experimental_models import particle

    original = bulk("Au", "fcc", a=4.08, cubic=True)
    shifted = original.copy()
    shifted.positions += np.array([[7,-3,0],[0,4,-2],[-5,0,7],[4,3,-4]]) @ shifted.cell
    positions = shifted.positions.copy()
    recipe = dict(diameter_A=9.6, center_fractional=[.5,.5,.5])
    result = particle(shifted, recipe)
    expected = particle(original, recipe)
    assert result.get_chemical_symbols() == expected.get_chemical_symbols()
    assert np.allclose(result.positions, expected.positions)
    assert np.array_equal(shifted.positions, positions)


@pytest.mark.parametrize("placeholder", ["unknown", "Unavailable", "  N/A ", "none", "TBD"])
def test_every_precursor_requires_identity(placeholder):
    from sbq123.common.research_agent.experimental_evidence import specimen_identity

    assert specimen_identity(dict(SPECIMEN, precursors=["known precursor", "known support"]))
    with pytest.raises(Blocked, match="precursor"):
        specimen_identity(dict(SPECIMEN, precursors=["known precursor", placeholder]))


def test_particle_measurement_csv_accepts_crlf():
    from sbq123.common.research_agent.measurement_images import particles

    raw = b"diameter_nm,uncertainty_nm\n1.2,0.1\n2.0,0.2\n"
    assert particles(raw.replace(b"\n", b"\r\n"), "reviewed_measurement", {}) == particles(
        raw, "reviewed_measurement", {})


def test_xrd_csv_accepts_crlf_and_reports_empty_input():
    from sbq123.common.research_agent.diffraction import xrd

    fixture, _ = profile(bulk("Ni", "fcc", a=3.52, cubic=True).cell, [[1,1,1],[2,0,0],[2,2,0]])
    _, _, raw, params = fixture
    assert xrd(raw.replace(b"\n", b"\r\n"), "instrument_data", params) == xrd(raw, "instrument_data", params)
    for empty in (b"", b"two_theta_deg,intensity\r\n"):
        with pytest.raises(ValueError, match="no measurement data"):
            xrd(empty, "instrument_data", params)


def test_xrd_display_reports_half_a_sample_angle():
    from sbq123.common.research_agent.diffraction import display_profile

    data = np.zeros((15, 30, 3), dtype=np.uint8)
    data[5, :, 0] = 200
    settings = dict(roi=[1,1,28,14], axis_ticks=[[0,10],[10,20],[20,30]],
                    channel=0, contrast_min=40, minimum_coverage=.9)
    x, _, meta = display_profile(png(data), settings)
    assert meta["sampling_half_width_deg"] == pytest.approx((x[1]-x[0])/2)


@pytest.mark.parametrize("nominal", [12, 60])
def test_particle_threshold_unresolved_is_recorded_before_constraint(nominal):
    from sbq123.common.research_agent.characterization import constraints_for
    from sbq123.common.research_agent.measurement_images import particles

    image = np.full((30, 30), 200, np.uint8)
    image[10:20, 10:20] = 10
    settings = dict(calibration=dict(nm_per_px=.1, uncertainty_nm_per_px=.003, reference="test scale"),
                    fields=[dict(roi=[0,0,30,30], cutoff=nominal, polarity="dark")], min_area_px=3,
                    threshold_delta=5)
    report = particles(png(image), "instrument_data", settings)
    assert report["threshold_sensitivity"]["status"] == ("unresolved" if nominal == 12 else "resolved")
    assert bool(constraints_for("psd", "particle_size", report)) == (nominal == 60)


@pytest.mark.parametrize("iou", [0., .2])
def test_eds_interface_requires_projected_overlap_support(iou):
    from ase import Atoms
    from sbq123.common.research_agent.experimental_models import check_observation

    constraint = dict(kind="element_distribution", value=["Ni","O"], uncertainty=dict(threshold_checks=[
        dict(overlaps=[dict(elements=["Ni","O"], iou=iou)]),
        dict(overlaps=[dict(elements=["Ni","O"], iou=iou / 2)]),
    ]))
    check = dict(constraint="eds/0", modeled_elements=["Ni","O"])
    result = check_observation(constraint, Atoms("NiO"), None, dict(kind="interface"), check)
    assert result["status"] == ("unresolved" if iou == 0 else "consistent")
    assert "interface connectivity unresolved" in result["evidence_scope"]


def test_calibrated_stem_reports_projected_period_without_column_identity():
    from sbq123.common.research_agent.characterization import constraints_for, measures
    from sbq123.common.research_agent.experimental_evidence import MODALITIES

    image = np.tile(125 + 70 * np.cos(2 * np.pi * np.arange(160) / 8), (100, 1)).astype(np.uint8)
    acquisition = dict(modality="stem", representation="instrument_data")
    assert "stem" in MODALITIES
    result = measures(acquisition, png(image), FRINGE_SETTINGS)
    row, = result["fringes"]
    assert row["d_A"] == pytest.approx(2, abs=.02)
    assert result["coordinate_reconstruction"] == "unresolved"
    assert constraints_for("stem","stem",result)["stem/0"]["kind"] == "fringe_spacing"
    with pytest.raises(ValueError, match="calibrated raster"):
        measures(dict(acquisition, representation="reviewed_measurement"), png(image), FRINGE_SETTINGS)
    flat = np.full((100, 160), 125, dtype=np.uint8)
    unresolved = measures(acquisition, png(flat), FRINGE_SETTINGS)
    assert constraints_for("stem","stem",unresolved) == {}
