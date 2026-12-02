"""Focused guards for the local reduced-deck preparation; these tests never call the engine."""

import hashlib
import re

import pytest

from native_study import REVIEW, generate, execute


def rates(raw):
    fields = re.findall(rb"^step (\S+)\n.*?^pre_expon (\S+)\n", raw, re.M | re.S)
    return {key.decode(): float(value) for key, value in fields}


def test_original_pilot_rebuilds_all_five_inputs():
    files = generate(8, 21173, 3.0, 0)
    assert {k: hashlib.sha256(v).hexdigest() for k, v in files.items()} == REVIEW["zacros"]["files"]


def test_time_grid_is_a_real_literal_and_initial_occupancy_follows_size():
    files = generate(16, 22813, 240, 1)
    assert b"process_statistics on time 1.00000000e+00\n" in files["simulation_input.dat"]
    assert b"species_numbers on time 1.00000000e+00\n" in files["simulation_input.dat"]
    assert files["state_input.dat"].count(b"seed_on_sites COplus4H* ") == 256
    assert b"repeat_cell 16 16" in files["lattice_input.dat"]


def test_first_passage_only_removes_exits_from_cleaved_endpoints():
    regular = rates(generate(8, 1, 240, 1)["mechanism_input.dat"])
    stopped = rates(generate(8, 1, 240, 1, True)["mechanism_input.dat"])
    assert regular.keys() - stopped.keys() == {"r2_reverse", "r6_reverse", "r10_reverse"}
    assert all(stopped[k] == regular[k] for k in stopped)


def test_prefactor_sensitivity_preserves_paired_ratio():
    regular = rates(generate(8, 1, 240, 1)["mechanism_input.dat"])
    shifted = rates(generate(8, 1, 240, 1, False, 20)["mechanism_input.dat"])
    for key, value in shifted.items():
        assert value == pytest.approx(regular[key] * (20 if key in {"r3_forward", "r4_reverse", "r5_forward", "r6_reverse"} else 1))
    for f, r in [("r3_forward", "r4_reverse"), ("r5_forward", "r6_reverse")]:
        assert shifted[f] / shifted[r] == pytest.approx(regular[f] / regular[r])


def test_unknown_prefactor_and_wrong_authority_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="Unknown prespecified"):
        generate(8, 21173, 3, 1, False, 37)
    source = tmp_path / "request.txt"
    source.write_text("unrelated instruction", encoding="utf-8")
    destination = tmp_path / "run"
    with pytest.raises(PermissionError, match="does not match"):
        execute(destination, source, 8, 21173, 3.0, 0)
    assert not destination.exists()
