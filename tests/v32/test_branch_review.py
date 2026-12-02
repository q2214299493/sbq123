"""Review completion events with a bounded inventory, independent of material."""
from copy import deepcopy

import importlib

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
    entered = next(row for row in result["branches"] if row["reaction_id"] == "enter")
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


def inspect(case, species, *, focus="a", vacancies=None, completion=None):
    result = branch_review(build_network(case), {
        "focus": focus, "initial_species": species,
        "initial_vacancies": {} if vacancies is None else vacancies,
        "completion_events": [marked("split")] if completion is None else completion,
    })
    return {(row["reaction_id"], row["direction"]): row for row in result["branches"]}


def test_spectator_completion_is_not_attributed_to_the_first_branch():
    rows = inspect(definition(continuation=False), {"a": 2, "c": 1})
    spectator = rows["enter", "forward"]
    assert spectator["returns_to_initial_inventory_without_completion"] is True
    assert spectator["completion_events"] == []
    assert spectator["unattributed_completion_events"] == [marked("split")]
    assert spectator["no_modeled_completion_before_return"] is True
    assert rows["associate", "forward"]["completion_events"] == [marked("split")]


def test_required_coreactant_can_be_produced_by_a_non_focus_transition():
    case = definition(continuation=False)
    case["reactions"].append(dict(case["reactions"][2], reaction_id="supply",
                                  reactants={"terminal": 1}, products={"c": 1}))
    assert ("associate", "forward") not in inspect(case, {"a": 1})
    result = inspect(case, {"a": 1, "terminal": 1})["associate", "forward"]
    assert result["completion_events"] == [marked("split")]
    assert result["prerequisite_search_complete"] is True


def vacancy_supplier(case, release):
    case["reactions"].append(dict(case["reactions"][1], reaction_id="free-slot",
                                  reactants={"c": 1, "terminal": 1},
                                  sites_released=release))


def test_required_vacancy_can_be_released_by_a_non_focus_transition():
    case = definition(continuation=False)
    stock = {"product": 1, "c": 1, "terminal": 1}
    assert inspect(case, stock, focus="product") == {}
    vacancy_supplier(case, {"slot": 1})
    result = inspect(case, stock, focus="product")["split", "forward"]
    assert result["completion_events"] == [marked("split")]
    assert result["prerequisite_search_complete"] is True


def test_unresolved_vacancy_supplier_does_not_create_a_confirmed_negative():
    case = definition(continuation=False)
    vacancy_supplier(case, None)
    result = inspect(case, {"product": 1, "c": 1, "terminal": 1}, focus="product")["split", "forward"]
    assert result["completion_events"] == []
    assert result["unresolved_site_events"] == [{"reaction_id": "free-slot", "direction": "forward"}]
    assert result["prerequisite_search_complete"] is False
    assert result["no_modeled_completion_before_return"] is None


def test_truncation_drains_admitted_states_and_keeps_discovered_completion(monkeypatch):
    module = importlib.import_module(branch_review.__module__)
    monkeypatch.setattr(module, "MAX_STATES_PER_BRANCH", 2)
    case = definition(continuation=True)
    rows = inspect(case, {"a": 1, "c": 1})
    branch = rows["enter", "forward"]
    assert branch["completion_events"] == [marked("split")]
    assert branch["search_limit_reached"] is True
    assert branch["search_complete"] is False
    assert branch["no_modeled_completion_before_return"] is False
    case["reactions"].reverse()
    assert inspect(case, {"a": 1, "c": 1}) == rows


def test_truncation_without_a_witness_is_unknown(monkeypatch):
    module = importlib.import_module(branch_review.__module__)
    monkeypatch.setattr(module, "MAX_STATES_PER_BRANCH", 1)
    branch = inspect(definition(continuation=True), {"a": 1, "c": 1})["enter", "forward"]
    assert branch["completion_events"] == []
    assert branch["search_limit_reached"] is True
    assert branch["no_modeled_completion_before_return"] is None
    assert branch["returns_to_initial_inventory_without_completion"] is True


@pytest.mark.parametrize("reversible,negative", [(None, None), (False, True)])
def test_unknown_reverse_is_not_a_terminal_or_a_proven_negative(reversible, negative):
    case = definition(continuation=False)
    enter, split = case["reactions"][0], case["reactions"][3]
    enter["reversible"] = reversible
    case["reactions"] = [enter, split]
    branch = inspect(case, {"a": 1})["enter", "forward"]
    assert branch["completion_events"] == []
    assert branch["no_modeled_completion_before_return"] is negative
    assert branch["search_complete"] is (reversible is False)
    if reversible is None:
        assert branch["unresolved_reversibility_events"] == [{"reaction_id": "enter", "direction": "reverse"}]
        assert branch["terminal_inventories_without_completion"] == []
        assert branch["returns_to_initial_inventory_without_completion"] is None
        marked_unknown = inspect(case, {"a": 1}, completion=[marked("enter", "reverse")])
        assert marked_unknown["enter", "forward"]["completion_events"] == []
    else:
        assert branch["terminal_inventories_without_completion"] == [{"species": {"b": 1}, "vacancies": {}}]
