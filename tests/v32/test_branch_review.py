"""Review completion events with a bounded inventory, independent of material."""
from copy import deepcopy

import pytest

from sbq123.common.reaction_network.reaction_network.branch_review import branch_review
from sbq123.common.reaction_network.reaction_network.builder import build_network


def definition(*, continuation):
    def species(key, hydrogen, occupied):
        return dict(species_id=key, phase="surface", surface_ids=["slab"], interface_id=None,
                    material_ids=["solid"], composition={"H": hydrogen}, charge=0, configuration_id=key,
                    site_occupancy={"slot": occupied})

    def edge(key, left, right, *, consume=0, release=0, reversible=False):
        return dict(reaction_id=key, reactants=left, products=right, reaction_type="other",
                    reversible=reversible, surface_ids=["slab"], interface_id=None,
                    sites_consumed={"slot": consume} if consume else {},
                    sites_released={"slot": release} if release else {})

    result = {
        "format": "network-definition/1",
        "projects": [{"project_id": "coverage"}],
        "materials": [{"material_id": "solid", "project_id": "coverage"}],
        "phases": [{"material_id": "solid", "phase_id": "phase"}],
        "surfaces": [{"surface_id": "slab", "phase_id": "phase"}],
        "sites": [{"site_id": "slot", "site_type": "atop", "surface_id": "slab"}],
        "species": [species("a", 1, 1), species("b", 1, 1), species("c", 1, 1),
                    species("product", 2, 1), species("terminal", 1, 1), species("part1", 1, 1),
                    species("part2", 1, 1)],
        "reactions": [
            edge("enter", {"a": 1}, {"b": 1}, reversible=True),
            edge("associate", {"a": 1, "c": 1}, {"product": 1}, release=1),
            edge("terminal-branch", {"b": 1}, {"terminal": 1}),
            edge("split", {"product": 1}, {"part1": 1, "part2": 1}, consume=1),
        ],
    }
    if continuation:
        result["reactions"].append(edge("continue", {"b": 1, "c": 1}, {"product": 1}, release=1))
    return result


def marked(rid, direction="forward"):
    return {"reaction_id": rid, "direction": direction, "observable": rid}


def review(*, continuation=False, include_c=True, vacancies=None):
    case = definition(continuation=continuation)
    req = dict(focus="a", initial_species={"a": 1, **({"c": 1} if include_c else {})},
               initial_vacancies={} if vacancies is None else vacancies, completion_events=[marked("split")])
    answer = branch_review(build_network(case), req)
    return {row["reaction_id"]: row for row in answer["branches"]}


def test_return_and_dead_end_do_not_complete():
    report = review()
    entered = report["enter"]
    assert entered["completion_events"] == []
    assert entered["returns_to_initial_inventory_without_completion"]
    assert entered["no_modeled_completion_before_return"]
    assert entered["terminal_inventories_without_completion"] == [{"species": {"terminal": 1, "c": 1}, "vacancies": {}}]
    assert report["associate"]["completion_events"] == [marked("split")]


def test_downstream_mark_is_applied_only_with_coreactant_and_valid_vacancy():
    report = review(continuation=True)
    assert report["enter"]["completion_events"] == [marked("split")]
    assert report["enter"]["terminal_inventories_without_completion"]
    no_c = review(continuation=True, include_c=False)
    assert no_c["enter"]["completion_events"] == []
    assert "associate" not in no_c
    request = dict(focus="product", initial_species={"product": 1},
                   initial_vacancies={}, completion_events=[marked("split")])
    assert branch_review(build_network(definition(continuation=True)), request)["branches"] == []


def test_mark_must_be_an_existing_reviewed_direction():
    data = build_network(definition(continuation=True))
    request = dict(focus="a", initial_species={"a": 1}, initial_vacancies=None,
                   completion_events=[marked("split", "reverse")])
    with pytest.raises(ValueError, match="Unknown or repeated"):
        branch_review(data, request)


def test_missing_site_information_remains_unresolved_and_no_execution_authority():
    case = definition(continuation=True)
    case["reactions"][-1]["sites_released"] = None
    req = dict(focus="a", initial_species={"a": 1, "c": 1},
               initial_vacancies={}, completion_events=[marked("split")])
    result = branch_review(build_network(case), req)
    entered = result["branches"][0]
    assert entered["unresolved_site_events"] == [{"reaction_id": "continue", "direction": "forward"}]
    assert entered["no_modeled_completion_before_return"] is None
    assert result["completion_probabilities"] is None
    assert result["scientific_qualification"] is False
    assert result["execution_authorized"] is False


def test_mutated_snapshot_fails_digest_validation():
    data = build_network(definition(continuation=True))
    mutated = deepcopy(data)
    mutated["reactions"][0]["direction"]["reverse"] = None
    with pytest.raises(ValueError, match="digest mismatch"):
        branch_review(mutated, {})
