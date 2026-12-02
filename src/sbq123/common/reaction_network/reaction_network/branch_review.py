"""Read-only inspection of a declared finite inventory and completion events."""

from collections import Counter, deque

from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.reaction_network.reaction_network.catalog import check_network_version

MAX_STATES_PER_BRANCH = 256


def counts(value, known, label):
    if not isinstance(value, dict) or any(
        key not in known or type(number) is not int or number <= 0
        for key, number in value.items()
    ):
        raise ValueError(f"Invalid {label}; expected known IDs and positive integer counts")
    return Counter(value)


def inventory(species, vacancies):
    pairs = tuple(sorted((key, n) for key, n in species.items() if n))
    sites = None if vacancies is None else tuple(sorted((key, n) for key, n in vacancies.items() if n))
    return pairs, sites


def unpack(state):
    species, vacancies = state
    return Counter(dict(species)), None if vacancies is None else Counter(dict(vacancies))


def successors(state, directions):
    species, vacancies = unpack(state)
    for key, side in directions.items():
        used = Counter(side["reactants"])
        if not used <= species:
            continue
        slots = vacancies
        if vacancies is not None:
            if side["sites_consumed"] is None or side["sites_released"] is None:
                yield key, None
                continue
            consumed = Counter(side["sites_consumed"])
            if not consumed <= vacancies:
                continue
            slots = vacancies - consumed + Counter(side["sites_released"])
        yield key, inventory(species - used + Counter(side["products"]), slots)


def branch(initial, first, following, directions, outcomes):
    hits, blocked, terminals = set(), set(), []
    back = False
    # The branch's first event counts only if it is an explicit observable.
    queue = deque([(first, following)])
    seen = set()
    while queue:
        key, state = queue.popleft()
        if state is None:
            blocked.add(key)
        elif key in outcomes:
            hits.add(key)
        elif state == initial:
            back = True
        elif state not in seen:
            if len(seen) >= MAX_STATES_PER_BRANCH:
                return summary(hits, blocked, back, True, seen, terminals, outcomes)
            seen.add(state)
            next_events = list(successors(state, directions))
            if not next_events:
                species, vacancies = state
                terminals.append({"species": dict(species),
                                  "vacancies": None if vacancies is None else dict(vacancies)})
            queue.extend(next_events)
    return summary(hits, blocked, back, False, seen, terminals, outcomes)


def summary(hits, blocked, back, limited, seen, terminals, outcomes):
    return {
        "completion_events": [
            {"reaction_id": rid, "direction": direction, "observable": outcomes[rid, direction]}
            for rid, direction in sorted(hits)
        ],
        "unresolved_site_events": [
            {"reaction_id": rid, "direction": direction} for rid, direction in sorted(blocked)
        ],
        "returns_to_initial_inventory_without_completion": back,
        "search_limit_reached": limited,
        "visited_noncompletion_inventories": len(seen),
        "terminal_inventories_without_completion": terminals,
        "no_modeled_completion_before_return": None if not hits and (limited or blocked) else not hits,
    }


def checked_outcomes(rows, directions):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Declare at least one completion event")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"reaction_id", "direction", "observable"}:
            raise ValueError("Invalid completion event fields")
        rid, direction, label = row["reaction_id"], row["direction"], row["observable"]
        if any(not isinstance(value, str) or not value.strip() for value in (rid, direction, label)):
            raise ValueError("Completion event fields must be nonempty strings")
        key = rid, direction
        if key not in directions or key in result:
            raise ValueError("Unknown or repeated completion direction")
        result[key] = label
    return result


def branch_review(network, request):
    """Apply represented directions to counts. Missing chemistry remains outside the graph."""
    version = check_network_version(network)
    if not isinstance(request, dict) or request.keys() != {
        "focus", "initial_species", "initial_vacancies", "completion_events"
    }:
        raise ValueError("Invalid branch review request fields")
    known = {row["species_id"] for row in network["species"]}
    species = counts(request["initial_species"], known, "initial species")
    focus = request["focus"]
    if not isinstance(focus, str) or focus not in species:
        raise ValueError("Focus species must occur in the initial inventory")
    vacancies = request["initial_vacancies"]
    if vacancies is not None:
        sites = {row["site_id"] for row in network["catalog"]["sites"]}
        vacancies = counts(vacancies, sites, "initial vacancies")
    directions = {
        (row["definition"]["reaction_id"], direction): row["direction"][direction]
        for row in network["reactions"] for direction in ("forward", "reverse")
        if row["direction"][direction] is not None
    }
    unknown_reverse = [row["definition"]["reaction_id"] for row in network["reactions"]
                       if row["direction"]["status"] == "unknown"]
    outcomes = checked_outcomes(request["completion_events"], directions)
    start = inventory(species, vacancies)
    candidates = [
        {"reaction_id": key[0], "direction": key[1], **branch(start, key, following, directions, outcomes)}
        for key, following in successors(start, directions)
        if directions[key]["reactants"].get(focus, 0) > directions[key]["products"].get(focus, 0)
    ]
    return {
        "format": "reaction-branch-review/1", "network_version": version, "focus": focus,
        "request_sha256": sha256_json(request),
        "scope": (
            "Declared finite inventory and reaction directions only. Structural reachability with no rates, "
            "spatial placement, atom tracking, or proof that all mechanisms are known."
        ),
        "vacancy_counts_checked": vacancies is not None,
        "unconfirmed_reverse_reaction_ids": unknown_reverse,
        "completion_probabilities": None, "scientific_qualification": False,
        "execution_authorized": False, "branches": candidates,
    }
