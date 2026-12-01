"""Bounded structure review: mappings, periodic images, evidence and delegation."""

import json
from hashlib import sha256

import numpy as np
import pytest
from ase import Atoms
from ase.io import write
from PIL import Image

from sbq123.common.research_agent import construction, structure_assessment as review
from sbq123.common.research_agent.contracts import Blocked


@pytest.fixture
def request_files(tmp_path):
    slab = Atoms("Si2", positions=[[0.3, 1, 1], [5.7, 1, 1]], cell=[6, 6, 10], pbc=[True, True, False])
    path = tmp_path / "slab.vasp"
    write(path, slab, direct=True, format="vasp")
    ref = dict(path=path.name, sha256=sha256(path.read_bytes()).hexdigest())
    row = dict(
        id="edge",
        motif="edge",
        structure_kind="interface",
        structure="slab",
        format="vasp",
        pbc=[True, True, False],
        representation="coordinates",
        support=[1, 2],
        adsorbate=[],
        minimum_separation_A=0.5,
        approach_radius_A=1,
        face="positive",
        questions=["Interface compatibility?"],
    )
    return dict(
        version="structure-assessment/1",
        objective="Compare periodic support geometry",
        views=["comparison"],
        sources={"slab": ref},
        candidates=[row],
    )


def run(doc, root, out):
    raw = json.dumps(doc).encode()
    return review.export(raw, doc["sources"], root, out)


def test_mic_shared_camera_and_rejection(request_files, tmp_path):
    doc = request_files
    doc["candidates"].append(dict(doc["candidates"][0], id="clash", minimum_separation_A=0.8))
    out = tmp_path / "report"
    receipt = run(doc, tmp_path, out)
    review.verify(out, receipt)
    result = json.loads((out / "report.json").read_bytes())
    a, b = result["candidates"]
    assert a["disposition"] == "recommended_for_review" and b["disposition"] == "rejected"
    assert a["geometry"]["support_distances"][0]["distance_A"] == pytest.approx(0.6)
    assert b["geometry"]["overlaps"][0]["image"] != [0, 0, 0]
    assert result["views"]["comparison"]["camera_rows"][1][2] > 0
    assert result["views"]["comparison"]["panels"] == ["edge", "clash"]
    assert all(x["support"] for x in a["index_map"]) and not result["execution_authorized"]
    with Image.open(out / "comparison.png") as image:
        assert image.size[0] > image.size[1] and image.convert("RGB").getextrema()[0][0] < 200
    (out / "comparison.png").write_bytes(b"tampered")
    with pytest.raises(Blocked, match="Changed assessment artifact"):
        review.verify(out, receipt)


@pytest.mark.parametrize(
    "override",
    [
        dict(support=[0]),
        dict(support=[1, 1]),
        dict(adsorbate=[2]),
        dict(pbc=[1, 1, 0]),
        dict(reference="slab", reference_map=[1]),
        dict(adsorbate=[2], support=[1], representation="schematic"),
    ],
)
def test_invalid_mappings_are_not_published(request_files, tmp_path, override):
    request_files["candidates"][0].update(override)
    with pytest.raises(ValueError):
        run(request_files, tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_changed_source_and_unsupported_transfer(request_files, tmp_path):
    doc = request_files
    body = (tmp_path / "slab.vasp").read_bytes()
    (tmp_path / "slab.vasp").write_bytes(body + b"\n")
    with pytest.raises(Blocked, match="changed"):
        run(doc, tmp_path, tmp_path / "out")
    row = doc["candidates"][0]
    row.update(
        context=dict(phase="one", setting="one", facet="001", conditions="dry", motif="different"),
        evidence=[dict(kind="direct_literature", source="paper", note="Transfer")],
    )
    with pytest.raises(Blocked, match="motif"):
        review.evidence_rows(row, {"paper": b"{}", "slab": body})


def test_schematic_and_specialist_group_binding(request_files, tmp_path):
    doc = request_files
    doc["candidates"][0]["representation"] = "schematic"
    raw = json.dumps(doc).encode()
    (tmp_path / "review.json").write_bytes(raw)
    assigned = dict(
        sources=dict(doc["sources"], bundle=dict(path="review.json", sha256=sha256(raw).hexdigest())),
        recipe={"assessments": {"allowed": "bundle"}},
    )
    cache = {}
    arg = (assigned, {}, tmp_path / "snapshot", tmp_path, {}, cache)
    with pytest.raises(Blocked, match="Unknown"):
        construction.act(dict(action="assess", group="other"), *arg)
    msg = dict(action="assess", group="allowed")
    first = construction.act(msg, *arg)
    assert construction.act(msg, *arg) == first
    report = json.loads((tmp_path / first["package"] / "report.json").read_bytes())
    assert report["candidates"][0]["disposition"] == "caution"
    assert len(report["candidates"][0]["index_map"]) == 2
    np.testing.assert_allclose(report["candidates"][0]["geometry"]["center_A"], [0, 1, 1], atol=1e-9)


@pytest.mark.parametrize("purpose", ["bulk", "slab", "adsorption", "co-adsorption", "defect", "interface", "endpoint", "NEB image"])
def test_structure_kind_is_descriptive(request_files, tmp_path, purpose):
    from sbq123.common.research_agent.construction_geometry import activate_construction_runtime

    activate_construction_runtime()
    row = dict(request_files["candidates"][0], structure_kind=purpose)
    _, result = review.assess_row(row, {"slab": (tmp_path / "slab.vasp").read_bytes()})
    assert result["structure_kind"] == purpose and result["index_map"][1]["index"] == 2


def reviewed_record(kind, claim_type, raw=b"reference coordinates", relationship="supports", claim_id="fixture"):
    from sbq123.common.research_agent.construction_geometry import activate_construction_runtime

    activate_construction_runtime()
    from scripts.adsmind_lite.evidence_lifecycle import review_subject
    from scripts.artifact_io import sha256_json

    context = dict(phase="synthetic", setting="original", facet="001", conditions="fixture", motif="edge")
    target = dict(context, structure_sha256=sha256(raw).hexdigest())
    note = "Synthetic review binding for software verification."
    digest = sha256(note.encode()).hexdigest()
    scope = "motif_selection"
    domain = "surface_adsorption"
    ev = dict(
        claim=dict(
            id=claim_id,
            type=claim_type,
            statement=note,
            source_reference="fixture",
            status="reported",
            evidence_relationship=relationship,
            scope=scope,
            domain=domain,
            compatibility=target,
        ),
        source=dict(
            identity="test",
            reference="fixture",
            retrieved_at="2026-01-01T00:00:00Z",
            immutable_reference="fixture#sha256=" + digest,
            snapshot=dict(text=note, sha256=digest),
        ),
        content=dict(text=note, start=0, end=len(note), sha256=digest),
    )
    ev["review"] = dict(
        reviewer="fixture", reviewed_at="2026-01-02T00:00:00Z", decision="accepted", scope=scope, subject_sha256=review_subject(ev)
    )
    ev["transfer"] = dict(compatibility=target, scope=scope, domain=domain, review_sha256=sha256_json(ev["review"]))
    row = dict(context=context, structure="coords", motif="edge", evidence=[dict(kind=kind, source="record", note="Caller gloss")])
    sources = {"coords": raw, "record": json.dumps(ev).encode()}
    return row, sources


@pytest.mark.parametrize("kind,claim_type", [("direct_literature", "literature_claim"), ("existing_calculation", "calculated_result")])
def test_reviewed_evidence_binds_structure_and_setting(kind, claim_type):
    row, sources = reviewed_record(kind, claim_type)
    assert review.evidence_rows(row, sources)[0]["note"] == "Synthetic review binding for software verification."
    row["context"]["setting"] = "another"
    with pytest.raises(ValueError, match="compatibility mismatch"):
        review.evidence_rows(row, sources)


@pytest.mark.parametrize(
    "kind,claim_type,dimension,positive",
    [
        ("direct_literature", "literature_claim", "literature_support", "direct reviewed"),
        ("existing_calculation", "calculated_result", "existing_calculation_support", "reviewed matching claim"),
    ],
)
@pytest.mark.parametrize(
    "relationships",
    [("supports",), ("contradicts",), ("refutes",), ("disputes",), ("opposes",), ("supports", "contradicts"), ("extracted_from_source",)],
)
def test_review_relationship_disposition(request_files, tmp_path, kind, claim_type, dimension, positive, relationships):
    raw = (tmp_path / "slab.vasp").read_bytes()
    row = dict(request_files["candidates"][0], structure="coords", evidence=[])
    sources = {"coords": raw}
    for i, relationship in enumerate(relationships):
        key = f"claim{i}"
        bound, refs = reviewed_record(kind, claim_type, raw, relationship, key)
        row["context"] = bound["context"]
        row["evidence"].append(dict(kind=kind, source=key, note="test"))
        sources[key] = refs["record"]
    _, result = review.assess_row(row, sources)
    supporting = relationships == ("supports",)
    status = positive if supporting else "contradicting reviewed evidence"
    if len(relationships) > 1:
        status = "contested"
    elif relationships == ("extracted_from_source",):
        status = "unclassified reviewed relationship"
    assert result["dimensions"][dimension] == status
    assert result["disposition"] == ("recommended_for_review" if supporting else "caution")
    assert [e["evidence_relationship"] for e in result["evidence"]] == list(relationships)
    for i, e in enumerate(result["evidence"]):
        assert e["claim_id"] == e["source"] == f"claim{i}"
        assert e["sha256"] == sha256(sources[e["source"]]).hexdigest()


@pytest.mark.parametrize("flag", [None, False, "true", 1, True])
def test_bound_site_owner_status(request_files, tmp_path, flag):
    from sbq123.common.research_agent.construction_geometry import activate_construction_runtime

    activate_construction_runtime()
    raw = (tmp_path / "slab.vasp").read_bytes()
    row = dict(request_files["candidates"][0], site_manifest="sites", site_id="site", explicitly_validated=True)
    site = dict(site_class="edge", site_id="site", fractional_xy=[0, 1 / 6], support_indices_1based=[1, 2])
    if flag is not None:
        site["explicitly_validated"] = flag
    doc = dict(clean_slab_sha256=sha256(raw).hexdigest(), explicit_sites=[site])
    _, result = review.assess_row(row, {"slab": raw, "sites": json.dumps(doc).encode()})
    assert result["site_manifest_entry"]["explicitly_validated"] is (flag is True)
    assert result["disposition"] == ("recommended_for_review" if flag is True else "caution")
    assert result["geometry"]["support"] == [1, 2]


@pytest.mark.parametrize(
    "override,message",
    [
        ({}, None),
        ({"slab_atom_count": 2}, "count"),
        ({"motif_id": "another"}, "motif"),
        ({"initial_structure_sha256": "0" * 64}, "structure hash"),
        ({"slab_sha256": "0" * 64}, "slab hash"),
        ({"planned_site_class": "other"}, "site class"),
        ({"planned_site_id": "surf__other__Si__0001"}, "canonical"),
    ],
)
def test_adsmind_owner_binding(request_files, tmp_path, override, message):
    from sbq123.common.research_agent.configuration_geometry import structure

    raw = (tmp_path / "slab.vasp").read_bytes()
    row = dict(request_files["candidates"][0], support=[1], adsorbate=[2], site_class="edge", adsmind_metadata="meta", reference="clean")
    clean = b"bound reference"
    meta = dict(
        slab_atom_count=1,
        adsorbate_indices_structure_0based=[1],
        atom_symbols=["Si"],
        motif_id="edge",
        planned_site_class="edge",
        surface_name="surf",
        planned_site_id="surf__edge__Si__0001",
        initial_structure_sha256=sha256(raw).hexdigest(),
        slab_sha256=sha256(clean).hexdigest(),
    )
    meta.update(override)
    sources = {"meta": json.dumps(meta).encode(), "slab": raw, "clean": clean}
    atoms = structure(raw, "vasp", row["pbc"])
    if message:
        with pytest.raises(Blocked, match=message):
            review.bind_site(row, sources, atoms, raw)
    else:
        assert review.bind_site(row, sources, atoms, raw) == (row, None)


def test_periodic_view_instances_and_contacts():
    from itertools import product
    from sbq123.common.research_agent.configuration_geometry import neighbors
    from sbq123.common.research_agent.structure_views import contact_instances, view_instances

    atoms = Atoms(
        "Si2",
        scaled_positions=[[0.1, 0.15, 0.5], [0.92, 0.95, 0.56]],
        cell=[[2.3, 0, 0], [1.7, 2.1, 0], [0, 0, 5]],
        pbc=[True, True, False],
    )
    origin = atoms.positions[1] + atoms.cell[0]
    radius = 3.9
    points = view_instances(atoms, origin, radius, set(), True)
    expected = {
        (i, (a, b, 0)): pos + np.array([a, b, 0]) @ atoms.cell - origin
        for i, pos in enumerate(atoms.positions, 1)
        for a, b in product(range(-5, 6), repeat=2)
        if np.linalg.norm(pos + np.array([a, b, 0]) @ atoms.cell - origin) <= radius
    }
    assert points.keys() == expected.keys() and len(expected) > len(atoms)
    for key in points:
        np.testing.assert_allclose(points[key], expected[key])
    edges, _ = neighbors(atoms, 0.5)
    bonds = set(contact_instances(points, edges))
    # Independent all-instance distance check, including neighbors of the same source atom.
    from ase.data import covalent_radii
    from itertools import combinations

    within = {
        frozenset((a, b)) for a, b in combinations(expected, 2) if np.linalg.norm(expected[a] - expected[b]) < 2 * 1.15 * covalent_radii[14]
    }
    assert {frozenset(pair) for pair in bonds} == within
    global_points = view_instances(atoms, origin, radius, set(), False)
    assert len(global_points) == 2
    assert all(a[1] == b[1] == (0, 0, 0) for a, b in contact_instances(global_points, edges))


def test_report_is_invariant_to_ase_neighbor_order(request_files, tmp_path, monkeypatch):
    from sbq123.common.research_agent import configuration_geometry as geo
    from sbq123.common.research_agent.construction_geometry import activate_construction_runtime

    activate_construction_runtime()
    row = dict(request_files["candidates"][0], minimum_separation_A=1.7)
    atoms = Atoms("Si3", positions=[[0, 0, 1], [0.6, 0.5, 1], [1.1, 0.3, 1]], cell=[2, 4, 8], pbc=[True, True, False])
    path = tmp_path / "three.vasp"
    write(path, atoms, format="vasp")
    sources = {"slab": path.read_bytes()}
    _, first = review.assess_row(row, sources)
    original = geo.neighbor_list

    def reversed_list(*args, **kwargs):
        return tuple(a[::-1] for a in original(*args, **kwargs))

    monkeypatch.setattr(geo, "neighbor_list", reversed_list)
    _, second = review.assess_row(row, sources)
    for field in ("coordination", "overlaps"):
        items = first["geometry"][field]
        assert len(items) > 1 and items == sorted(items, key=lambda p: (p["atoms"], p["image"]))
    assert json.dumps(first) == json.dumps(second)
