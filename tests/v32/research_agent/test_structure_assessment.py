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


@pytest.mark.parametrize("kind,claim_type", [("direct_literature", "literature_claim"), ("existing_calculation", "calculated_result")])
def test_reviewed_evidence_binds_structure_and_setting(kind, claim_type):
    from sbq123.common.research_agent.construction_geometry import activate_construction_runtime

    activate_construction_runtime()
    from scripts.adsmind_lite.evidence_lifecycle import review_subject
    from scripts.artifact_io import sha256_json

    raw = b"reference coordinates"
    context = dict(phase="synthetic", setting="original", facet="001", conditions="fixture", motif="edge")
    target = dict(context, structure_sha256=sha256(raw).hexdigest())
    note = "Synthetic review binding for software verification."
    digest = sha256(note.encode()).hexdigest()
    scope = "motif_selection"
    domain = "surface_adsorption"
    ev = dict(
        claim=dict(
            id="fixture",
            type=claim_type,
            statement=note,
            source_reference="fixture",
            status="reported",
            evidence_relationship="supports",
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
    assert review.evidence_rows(row, sources)[0]["note"] == note
    context["setting"] = "another"
    with pytest.raises(ValueError, match="compatibility mismatch"):
        review.evidence_rows(row, sources)
