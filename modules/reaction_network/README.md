---
document_class: CURRENT_REFERENCE
as_of: '2026-09-09T00:00:00+08:00'
as_of_scope: B6 document review, not a live scientific observation
source_scope: publication document at B5 baseline; observations retain original dates
source_version: 3a1bb3f461147a7dc9b5df5efca89de621d27f38
source_version_role: B6 base commit
source_branch: codex/b6-documentation-data-governance
evidence_kind: MODULE_CONTRACT_AND_LAST_RECORDED_OBSERVATION
production_schema_version: NOT_VERIFIED_IN_B6
governance: docs/DOCUMENT_GOVERNANCE.md
---

# Reaction Network

## Purpose

Assemble validated states and transition states into atom- and site-balanced elementary reactions.

## Required Inputs

- registered species and site definitions
- validated IS/FS pairs and Grade A TSs
- consistent reaction/free-energy and forward/reverse barrier data

## Outputs

- stoichiometric reaction table
- site-balance rules and reversibility
- source geometry and TS links
- consistency checks for atoms, sites, and thermodynamic cycles

## Done Criteria

Every elementary step balances atoms and sites, links source states/TSs, and passes forward/reverse thermodynamic consistency checks.

## Branch review for a declared observable

Use the existing network CLI with `--branch-review REQUEST.json` to inspect
branches from a finite inventory. The JSON request has four fields:

- `focus` is a species ID present in the initial inventory.
- `initial_species` is a map of species IDs to positive integer counts.
- `initial_vacancies` is a map of vacant site IDs to positive integer counts, or
  null for species-only review. An empty map means zero available vacancies.
- `completion_events` is a list of objects with `reaction_id`, `direction`
  (`forward` or `reverse`), and `observable`.

The CLI first builds the usual source-bound snapshot and applies its existing
validation. A focus direction that cannot start in the declared inventory is
checked after bounded preparatory transitions. These transitions can supply the
direction's required species or vacancies, or supply one of those suppliers.
Directions that already have their prerequisites start from the declared
inventory. Preparatory paths stop when the focus direction becomes available.

A branch directly completes an explicitly marked first event. Later marked
events are attributable when net consumption must use branch-derived stock.
For each resource, total stock follows stoichiometry and the origin counts
retain only guaranteed branch-derived units. The difference is the maximum
stock that might be available without branch provenance. When mixed stock is
consumed, any guaranteed tags that might have been used are removed.
Ambiguous production does not carry a guaranteed tag.

The first event's net consumption initializes a separate debt per resource.
Background replenishment does not pay that debt. Confirmed branch-dependent
production pays outstanding debt first and tags only any excess. Repayment
stock has no branch tag. Later consumption that could have used held
repayment stock reopens that portion of the debt. The search tracks both
origin counts and debt even when different paths reach identical total
inventories.

A marked event with unproven branch dependence ends that path and appears
under `unattributed_completion_events`. The report preserves separate
reachability of an exact return to the request's initial inventory and to
the inventory where the focus direction started.

Directions are processed by reaction ID and direction. The state budget bounds
admitted inventories and causality states. Admitted states are processed even
after the budget is reached, so discovered events remain in the report.
Applicable directions with incomplete vacancy changes or unconfirmed reverse
behavior are recorded as unresolved and are never traversed.

`search_complete` is true when the scoped search was exhausted without a
limit or applicable unresolved transition. Confirmed events remain reported
when other paths are incomplete. `no_modeled_completion_before_return` is
false when a completion witness exists, true when a complete search has no
witness, and null when an incomplete search has no witness. A return witness
remains true during an incomplete search, while an unwitnessed return is null.

Completion labels describe the requested observation and require scientific
review. This is a review of stoichiometric dependencies in the supplied graph
and inventory. It does not track atom lineage, infer rates or spatial
assignments, establish missing chemistry, or grant scientific qualification
or execution permission.
