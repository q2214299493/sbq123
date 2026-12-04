"""End-to-end optical/data intake and literature recovery controls using public-service fixtures."""
from argparse import Namespace
from hashlib import sha256
import json
from urllib.error import URLError

import numpy as np
import pytest

from sbq123.common.research_agent import characterization, structure_recovery as recovery
from sbq123.common.research_agent.contracts import Blocked
from test_evidence_guided_intake import put


DOI = "10.1000/independent"
ORIGINAL = "10.5281/zenodo.42"
IDENTITY = "9012345"


def crystal(code=IDENTITY, formula="Ni", doi=DOI, occupancy="1.0", temperature=295):
    return f"""data_{code}
_cod_database_code {code}
_chemical_formula_sum '{formula}'
_journal_paper_doi '{doi}'
_diffrn_ambient_temperature {temperature}
_cell_length_a 3.51
_cell_length_b 3.51
_cell_length_c 3.51
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_IT_number 225
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
Ni1 Ni 0 0 0 {occupancy}
""".encode()


def service(url):
    if url.endswith("/records/42"):
        return json.dumps(dict(doi=ORIGINAL, files=[dict(key="supplement.csv", links={"self": "https://zenodo.org/public"})])).encode()
    if "/result?" in url:
        assert "formula=" not in url and "strictmax=1" in url and "el1=Ni" in url
        return json.dumps([dict(file=IDENTITY, formula="- Ni -", doi=DOI),
                           dict(file="9912345", formula="- Cr -", doi="10.1000/other")]).encode()
    if url.endswith("/" + IDENTITY + ".cif"):
        return crystal()
    raise AssertionError("Unexpected endpoint " + url)


def test_intake_searches_then_fits_without_changing_the_measured_record(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, "public_bytes", service)
    folder = tmp_path/"inputs"
    folder.mkdir()
    spacing = 3.52 / np.sqrt([3, 4, 8, 11, 12])
    raw = put(folder, "lines.json", dict(method="published diffraction spacings", locator="fabricated test",
        uncertainty_scope="test-only grid", peaks=[dict(d_A=d, uncertainty_d_A=.001, reflection_family=f"p{i}")
                                                    for i,d in enumerate(spacing)]))
    inputs = dict(schema="sbq123-characterization-intake/1", artifact=raw, modality="xrd",
                  representation="reviewed_measurement", supplements=[], holdout_peaks=[3, 4])
    plain = put(folder,"plain.json",inputs)
    a = characterization.run_intake(folder/plain["file"], tmp_path/"a")
    supplement = put(folder,"meta.json",dict(artifact_sha256=raw["sha256"],
        specimen=dict(formula="Ni",state="control",sample_id="Ni-A",
                      publication_identity=dict(doi=ORIGINAL,sample_label="Ni-A"))))
    inputs["supplements"] = [dict(kind="user_provided",artifact=supplement)]
    plan = put(folder,"plan.json",inputs)
    b = characterization.run_intake(folder/plan["file"], tmp_path/"b")
    c = characterization.run_intake(folder/plan["file"], tmp_path/"c", recovery={})
    assert a["measurement"]["sha256"] == b["measurement"]["sha256"] == c["measurement"]["sha256"]
    assert not a["candidates"] and not b["candidates"]
    assert b["missing_for_model"] == ["independent_ordered_site_prior"]
    key = "cod_" + IDENTITY
    candidate = c["candidates"]["bulk_" + key]
    assert c["initial_hypotheses"]["prototypes"][key]["cell_A"] == pytest.approx([3.52]*3, abs=2e-5)
    assert len(c["initial_hypotheses"]["prototypes"][key]["held_out_compatible"]) == 2
    assert candidate["qualification"]["scientifically_qualified_for_dft"] is False
    for ref in candidate["geometry"]["formats"].values():
        assert sha256((tmp_path/"c"/ref["path"]).read_bytes()).hexdigest() == ref["sha256"]
    valid = candidate["parameter_provenance"]["phase_and_fractional_sites"][0]
    assert sha256((tmp_path/"c"/valid["source"]["path"]).read_bytes()).hexdigest() == valid["source"]["sha256"]
    assert c["execution_authorization"] == []
    d = characterization.run_intake(folder/plan["file"], tmp_path/"d", recovery=dict(exclude_cods=[IDENTITY]))
    assert not d["candidates"]
    assert d["constraints"] == c["constraints"]


@pytest.mark.parametrize("kwargs,formula,excluded,error,reason",[
    (dict(code="9012346"),"Ni",set(),ValueError,"accession"),
    ({},"Cr",set(),Blocked,"chemical formula"),
    (dict(occupancy="0.5"),"Ni",set(),Blocked,"occupancy"),
    (dict(temperature=140),"Ni",set(),Blocked,"near-ambient"),
    ({},"Ni",{DOI},Blocked,"sealed reference publication"),
])
def test_incompatible_public_prior_abstains(kwargs,formula,excluded,error,reason):
    with pytest.raises(error,match=reason):
        recovery.decode_crystal(crystal(**kwargs), IDENTITY, formula, excluded)


def test_literature_recovery_keeps_explicit_cell_and_coordinates_source(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, "public_bytes", service)
    description = tmp_path/"request.txt"
    description.write_text("formula: Ni\nspace_group: 225\ncell_A_deg: 3.52 3.52 3.52 90 90 90\n",encoding="utf8")
    args = Namespace(formula=None,description=description,publication_doi=None,cod=[IDENTITY],
                     exclude_cod=[],exclude_doi=[],out=tmp_path/"first")
    assert recovery.cli(args)==0
    result = json.loads((args.out/"result.json").read_bytes())
    value = result["candidates"]["cod_"+IDENTITY]
    assert value["parameter_provenance"]["cell_A_deg"]["kind"]=="user_provided"
    assert value["parameter_provenance"]["sites"]["kind"]=="independent_database"
    assert value["atom_count"]==4
    assert value["cell_A"][0][0]==pytest.approx(3.52)
    description.write_text("formula: Ni\nspace_group: 229\n",encoding="utf8")
    args.out=tmp_path/"second"
    assert recovery.cli(args)==2
    result=json.loads((args.out/"result.json").read_bytes())
    assert "disagrees" in result["excluded"]["cod_"+IDENTITY]


def test_unavailable_database_retains_explicit_abstention(tmp_path, monkeypatch):
    def unavailable(url):
        raise URLError("test offline")
    monkeypatch.setattr(recovery, "public_bytes", unavailable)
    result = recovery.recover(tmp_path/"attempt",formula="Ni",publication=ORIGINAL)
    assert result["structures"] == {}
    assert {r["stage"] for r in result["events"]} == {"cod_discovery","original_publication"}
    assert result["execution_authorization"]==[]
