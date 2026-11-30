"""Regression tests for grouped POSCAR indices, durable placement and the MKM boundary."""

import gzip
import json
from pathlib import Path
from time import monotonic

import numpy as np
import pytest
from ase.constraints import FixAtoms
from ase.io import read, write
from sbq123.common.artifacts.artifact_io import sha256_bytes
from sbq123.common.research_agent import atomistic_geometry, construction, construction_geometry as geometry
from sbq123.common.research_agent.contracts import Blocked

BULK = Path(__file__).parent / "fixtures/construction/fe3c.vasp.gz"


@pytest.mark.parametrize("hkl,cut", [([0, 1, 0], 0), ([0, 1, 0], 1), ([1, 1, 1], 0), ([1, 1, 1], 1)])
def test_fe3c_poscar_indices_and_site_support(tmp_path, hkl, cut):
    raw = gzip.decompress(BULK.read_bytes())
    row = geometry.construct(raw, "vasp", "iron_carbide", ["Fe", "C"], hkl, cut, tmp_path)
    path = tmp_path / row["path"]
    assert row["sha256"] == sha256_bytes(path.read_bytes()) and row["bulk_sha256"] == sha256_bytes(raw)
    header = path.read_text().splitlines()
    assert header[5].split() == ["Fe", "C"] and header[6].split() == ["36", "12"]
    original, _ = geometry.slab_from_bulk(geometry.read_bulk(raw, "vasp"), hkl, cut)
    report = row["structural_validation"]
    order = report["poscar_to_slab_index_0based"]
    expected = [a.index for symbol in ("Fe", "C") for a in original if a.symbol == symbol]
    assert order == expected
    parsed = read(path, format="vasp")
    assert parsed.get_chemical_symbols() == ["Fe"] * 36 + ["C"] * 12
    np.testing.assert_allclose(parsed.positions, original.positions[order], rtol=0, atol=1e-12)
    np.testing.assert_allclose(parsed.cell, original.cell, rtol=0, atol=1e-12)
    assert report["contact_count"] == geometry.inspect_geometry(original, ["Fe", "C"])["contact_count"]
    for item in report["contacts"]:
        i, j = item["indices"]
        assert (parsed[i].symbol, parsed[j].symbol) == ("Fe", "C")
        vector = parsed.positions[j] - parsed.positions[i] + np.array(item["image_shift"]) @ parsed.cell
        assert np.linalg.norm(vector) == pytest.approx(item["distance_A"])
    # A synthetic manifest exercises the actual one-based AdsMind consumer.
    from scripts.adsmind_lite.core import detect_surface_sites
    from scripts.runtime_resources import resource_path

    i, j = report["contacts"][0]["indices"]
    support = [i + 1, j + 1]
    xy = parsed.get_scaled_positions()[i, :2].tolist()
    manifest = dict(
        surface_name=row["id"],
        surface_family="iron_carbide",
        enabled_site_classes=["bridge_FeC_lattice"],
        atom_labels={i + 1: "Fe", j + 1: "C_lattice"},
        explicit_sites=[dict(site_class="bridge_FeC_lattice", fractional_xy=xy, support_indices_1based=support, explicitly_validated=True)],
    )
    site_path = tmp_path / "site.json"
    site_path.write_text(json.dumps(manifest))
    sites = detect_surface_sites(
        path,
        row["id"],
        "iron_carbide",
        resource_path("configs/adsmind_lite/surfaces.yaml"),
        resource_path("configs/adsmind_lite/site_rules.yaml"),
        site_path,
    )
    assert sites["sites"][0]["support_indices_1based"] == support
    assert [original[order[n - 1]].symbol for n in support] == ["Fe", "C"]


def test_grouping_remaps_fixed_atoms_and_preserves_relative_species_order(tmp_path):
    slab, _ = geometry.slab_from_bulk(read(BULK, format="vasp"), [0, 1, 0], 0)
    fixed = [0, 12, 16, 47]
    slab.set_constraint(FixAtoms(indices=fixed))
    grouped, order = geometry.group_species(slab)
    new_indices = grouped.constraints[0].get_indices().tolist()
    assert sorted(order[n] for n in new_indices) == fixed
    assert new_indices != fixed
    np.testing.assert_array_equal(grouped.positions, slab.positions[order])
    np.testing.assert_array_equal(grouped.cell, slab.cell)
    path = tmp_path / "fixed.vasp"
    write(path, grouped, direct=True, format="vasp")
    assert read(path, format="vasp").constraints[0].get_indices().tolist() == new_indices
    reversed_species = slab[[12, 0, 13, 1]]
    stable, perm = geometry.group_species(reversed_species)
    assert stable.get_chemical_symbols() == ["C", "C", "Fe", "Fe"] and perm == [0, 2, 1, 3]


@pytest.fixture
def placement(tmp_path):
    root, out = tmp_path / "snapshot elsewhere", tmp_path / "delegation"
    root.mkdir()
    out.mkdir()
    raw = b"bound slab"
    (root / "slab.source").write_bytes(raw)
    sources = {"slab": dict(path="slab.source", sha256=sha256_bytes(raw))}
    snapshot = root / "snapshot.json"
    snapshot.write_text(json.dumps({"sources": sources}))
    return ({"slab": "slab", "plan": "plan", "surface_family": "test"}, snapshot, out, {"id": "candidate", "sha256": sha256_bytes(raw)})


def test_retry_then_persistent_reuse(placement, monkeypatch):
    recipe, snapshot, out, candidate = placement
    attempts = []

    def generate(root, sources, assignment, output):
        assert root == snapshot.parent and assignment == recipe
        assert (root / sources["slab"]["path"]).read_bytes() == b"bound slab"
        attempts.append(output)
        output.mkdir()
        artifact = output / "POSCAR"
        artifact.write_bytes(b"fixture")
        if len(attempts) == 1:
            raise Blocked("simulated owner rejection after partial output")
        row = dict(path=artifact.relative_to(output.parent).as_posix(), sha256=sha256_bytes(b"fixture"))
        (output / "result.json").write_text(json.dumps({"model": row}))

    monkeypatch.setattr(atomistic_geometry, "generate_from_sources", generate)
    with pytest.raises(Blocked, match="owner rejection"):
        geometry.reviewed_adsorption(*placement)
    assert not list(out.iterdir()) and not list(snapshot.parent.glob("*-placement.json"))
    rows = geometry.reviewed_adsorption(*placement)
    assert attempts[0] == attempts[1] and (out / rows["model"]["path"]).read_bytes() == b"fixture"
    assert geometry.reviewed_adsorption(*placement) == rows and len(attempts) == 2

    # A different reviewed binding fails without changing the successful placement.
    def fail_binding(*args):
        raise Blocked("second binding failed")

    monkeypatch.setattr(atomistic_geometry, "generate_from_sources", fail_binding)
    with pytest.raises(Blocked, match="second binding"):
        geometry.reviewed_adsorption(dict(recipe, plan="other"), snapshot, out, candidate)
    assert geometry.reviewed_adsorption(*placement) == rows
    (out / rows["model"]["path"]).write_bytes(b"changed")
    with pytest.raises(Blocked, match="changed"):
        geometry.reviewed_adsorption(*placement)


def test_historical_placement_is_preserved(placement, monkeypatch):
    recipe, snapshot, out, candidate = placement
    manifest = snapshot.parent / "candidate-placement.json"
    previous = json.loads(snapshot.read_bytes())
    manifest.write_text(json.dumps(dict(recipe=recipe, sources=previous["sources"])))
    folder = out / "candidate-adsorption"
    folder.mkdir()
    (folder / "POSCAR").write_bytes(b"original")
    rows = {"model": dict(path="candidate-adsorption/POSCAR", sha256=sha256_bytes(b"original"))}
    result = folder / "result.json"
    result.write_text(json.dumps(rows))
    before = [p.read_bytes() for p in (manifest, result)]

    def unexpected(*args):
        raise AssertionError("Historical placement must be reused")

    monkeypatch.setattr(atomistic_geometry, "generate_from_sources", unexpected)
    assert geometry.reviewed_adsorption(*placement) == rows
    assert [p.read_bytes() for p in (manifest, result)] == before


def test_repeated_action_checks_returned_artifacts(placement, monkeypatch):
    recipe, snapshot, out, row = placement
    msg = {"action": "adsorb", "candidate": row["id"]}
    doc = {"recipe": {"placement": recipe}}
    row["adsorbates"] = {"prior": {}}

    def changed(*args):
        raise Blocked("changed artifact")

    monkeypatch.setattr(construction, "reviewed_adsorption", changed)
    with pytest.raises(Blocked, match="changed artifact"):
        construction.act(msg, doc, set(), snapshot, out, {row["id"]: row}, {})


def test_decision_loop_reports_filesystem_collision(placement, monkeypatch):
    recipe, snapshot, out, _ = placement
    doc = dict(cards={}, recipe={"bulks": {}, "placement": recipe})

    def collision(*args):
        raise FileExistsError("existing result")

    monkeypatch.setattr(construction, "act", collision)
    journal = []
    result = construction.decision_loop(
        lambda payload: ('{"action":"adsorb","candidate":"candidate"}', None), doc, {}, snapshot, out, monotonic() + 5, 1, 1, journal
    )
    assert result["status"] == "budget_exhausted" and "existing result" in journal[0]["rejected"]


@pytest.mark.parametrize("missing,expected", [("sbq123.mkm", Blocked), ("another.module", ModuleNotFoundError)])
def test_runtime_guard_is_specific(monkeypatch, missing, expected):
    import sbq123.common.compat as compat

    def unavailable(role):
        assert role == "mkm"
        raise ModuleNotFoundError("missing module", name=missing)

    monkeypatch.setattr(compat, "activate", unavailable)
    with pytest.raises(expected) as exc:
        geometry.activate_construction_runtime()
    if expected is Blocked:
        assert "sbq123-common and sbq123-mkm" in str(exc.value)
