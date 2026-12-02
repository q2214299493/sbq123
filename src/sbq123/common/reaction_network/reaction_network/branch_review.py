"""Read-only inspection of a declared finite inventory and completion events."""

from collections import Counter, deque
from dataclasses import dataclass, field

from sbq123.common.artifacts.artifact_io import sha256_json
from sbq123.common.reaction_network.reaction_network.builder import directions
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
    return Counter({
        (kind, key): n
        for kind, values in (("species", species), ("vacancies", vacancies or {}))
        for key, n in values.items()
    })


def packed(stock):
    return tuple(sorted(stock.items()))


@dataclass
class Step:
    required: Counter
    consumed: Counter
    produced: Counter
    unknown_sites: bool
    unknown_reverse: bool
    possible_releases: frozenset

    @classmethod
    def from_side(cls, side, check_sites, site_scope, unknown_reverse=False):
        take, release = side["sites_consumed"], side["sites_released"]
        before = inventory(side["reactants"], take if check_sites else None)
        after = inventory(side["products"], release if check_sites else None)
        return cls(before, before - after, after - before,
                   check_sites and (take is None or release is None), unknown_reverse,
                   site_scope if check_sites and release is None else frozenset())


def network_steps(network, check_sites):
    sites_by_surface = {}
    for site in network["catalog"]["sites"]:
        sites_by_surface.setdefault(site["surface_id"], set()).add(("vacancies", site["site_id"]))
    steps = {}
    for row in network["reactions"]:
        definition = row["definition"]
        rid, direction = definition["reaction_id"], row["direction"]
        scope = frozenset(slot for surface in definition["surface_ids"] for slot in sites_by_surface.get(surface, ()))
        steps[rid, "forward"] = Step.from_side(direction["forward"], check_sites, scope)
        reverse = direction["reverse"]
        unknown = direction["status"] == "unknown"
        if unknown:
            reverse = directions({**definition, "reversible": True})["reverse"]
        if reverse is not None:
            steps[rid, "reverse"] = Step.from_side(reverse, check_sites, scope, unknown)
    return dict(sorted(steps.items()))


@dataclass
class Search:
    queue: deque = field(default_factory=deque)
    seen: set = field(default_factory=set)
    sites: set = field(default_factory=set)
    reversals: set = field(default_factory=set)
    limited: bool = False

    def enqueue(self, state):
        if state in self.seen:
            return
        if len(self.seen) >= MAX_STATES_PER_BRANCH:
            self.limited = True
            return
        self.seen.add(state)
        self.queue.append(state)

    def unresolved(self, key, step):
        if step.unknown_sites:
            self.sites.add(key)
        if step.unknown_reverse:
            self.reversals.add(key)
        return step.unknown_sites or step.unknown_reverse

    @property
    def complete(self):
        return not (self.limited or self.sites or self.reversals)


def prerequisites(target, steps, focus_steps, outcomes):
    """Backward closure of possible suppliers of needed species or vacancies."""
    needed = set(target.required)
    eligible = {}
    while True:
        suppliers = {
            key: step for key, step in steps.items()
            if key not in focus_steps and key not in outcomes
            and (needed.intersection(step.produced) or needed.intersection(step.possible_releases))
        }
        if suppliers.keys() == eligible.keys():
            return suppliers
        eligible = suppliers
        needed.update(resource for step in suppliers.values() for resource in step.required)


def find_starts(key, initial, steps, focus_steps, outcomes):
    search = Search()
    target = steps[key]
    if target.required <= initial:
        return ([] if search.unresolved(key, target) else [packed(initial)]), search

    suppliers = prerequisites(target, steps, focus_steps, outcomes)
    search.enqueue(packed(initial))
    starts = {}
    while search.queue:
        state = search.queue.popleft()
        stock = Counter(dict(state))
        for other, step in suppliers.items():
            if step.required <= stock and not search.unresolved(other, step):
                successor = stock - step.consumed + step.produced
                # Check reached inventories even if the expansion budget is full.
                if target.required <= successor:
                    if not search.unresolved(key, target):
                        starts[packed(successor)] = None
                else:
                    search.enqueue(packed(successor))
    return list(starts), search


def events(keys, labels=None):
    result = [{"reaction_id": rid, "direction": direction} for rid, direction in sorted(keys)]
    if labels is not None:
        for row in result:
            row["observable"] = labels[row["reaction_id"], row["direction"]]
    return result


def inventory_view(state, check_sites):
    view = {"species": {}, "vacancies": {} if check_sites else None}
    for (kind, key), number in state:
        view[kind][key] = number
    return view


def advance_provenance(step, tagged, debt, initial_debt, branch_required):
    """Carry guaranteed origin counts and outstanding consumption bounds."""
    # Any compatible allocation may have consumed the tagged stock. Keep only
    # the tags that survive even when the largest possible tagged share is used.
    surviving = tagged - step.consumed
    # Repayments still held are background stock. A later consumption can
    # draw on them, so reopen the obligations that may have been consumed.
    held_repayments = initial_debt - debt
    debt = debt + (held_repayments & step.consumed)
    if not branch_required:
        # Background or ambiguous production cannot prove a branch repayment.
        return surviving, debt
    repaid = debt & step.produced
    return surviving + (step.produced - repaid), debt - repaid


def branch(initial, first, starts, preparation, steps, outcomes, check_sites):
    search = Search()
    initial = packed(initial)
    hits, unattributed, terminals = set(), set(), set()
    returns_initial = returns_start = False

    step_first = steps[first]
    for anchor in starts:
        if first in outcomes:
            hits.add(first)
        else:
            stock = Counter(dict(anchor)) - step_first.consumed + step_first.produced
            search.enqueue((anchor, packed(stock), packed(step_first.produced), packed(step_first.consumed)))

    while search.queue:
        anchor, state, provenance, outstanding = search.queue.popleft()
        stock, caused_by_branch = Counter(dict(state)), Counter(dict(provenance))
        debt = Counter(dict(outstanding))
        has_transition = False
        for key, step in steps.items():
            if not step.required <= stock:
                continue
            has_transition = True
            if search.unresolved(key, step):
                continue
            branch_required = bool(step.consumed - (stock - caused_by_branch))
            if key in outcomes:
                if branch_required:
                    hits.add(key)
                else:
                    unattributed.add(key)
                continue
            following = packed(stock - step.consumed + step.produced)
            if following == initial or following == anchor:
                returns_initial |= following == initial
                returns_start |= following == anchor
                continue
            following_tags, following_debt = advance_provenance(step, caused_by_branch, debt, step_first.consumed, branch_required)
            search.enqueue((anchor, following, packed(following_tags), packed(following_debt)))
        if not has_transition:
            terminals.add(state)

    complete = search.complete and preparation.complete
    negative = True if complete else None
    return {
        "completion_events": events(hits, outcomes),
        "unattributed_completion_events": events(unattributed, outcomes),
        "unresolved_site_events": events(search.sites | preparation.sites),
        "unresolved_reversibility_events": events(search.reversals | preparation.reversals),
        "returns_to_initial_inventory_without_completion": True if returns_initial else False if complete else None,
        "returns_to_branch_start_without_completion": True if returns_start else False if complete else None,
        "search_complete": complete,
        "prerequisite_search_complete": preparation.complete,
        "search_limit_reached": search.limited or preparation.limited,
        "visited_noncompletion_inventories": len({state for _, state, _, _ in search.seen}),
        "terminal_inventories_without_completion": [inventory_view(state, check_sites) for state in sorted(terminals)],
        "no_modeled_completion_before_return": False if hits else negative,
    }


def checked_outcomes(rows, steps):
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
        if key not in steps or key in result:
            raise ValueError("Unknown or repeated completion direction")
        result[key] = label
    return result


def branch_review(network, request):
    """Review causal support for a declared completion within the supplied graph."""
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
    check_sites = vacancies is not None
    steps = network_steps(network, check_sites)
    outcomes = checked_outcomes(request["completion_events"], steps)
    initial = inventory(species, vacancies)
    focus_steps = [key for key, step in steps.items() if step.consumed["species", focus]]
    candidates = []
    for key in focus_steps:
        starts, preparation = find_starts(key, initial, steps, focus_steps, outcomes)
        if starts or not preparation.complete:
            result = branch(initial, key, starts, preparation, steps, outcomes, check_sites)
            candidates.append({"reaction_id": key[0], "direction": key[1], **result})
    return {
        "format": "reaction-branch-review/1", "network_version": version, "focus": focus,
        "request_sha256": sha256_json(request),
        "scope": (
            "Finite stoichiometric inventories. Completions require guaranteed branch-derived net consumption. "
            "Ambiguous consumption and explicit branch debt limit attribution. Reachability within the supplied "
            "graph, without rates, spatial placement, "
            "atom lineage or proof that all mechanisms are known."
        ),
        "vacancy_counts_checked": check_sites,
        "unconfirmed_reverse_reaction_ids": sorted({rid for (rid, _), step in steps.items() if step.unknown_reverse}),
        "search_complete": all(row["search_complete"] for row in candidates),
        "completion_probabilities": None, "scientific_qualification": False,
        "execution_authorized": False, "branches": candidates,
    }
