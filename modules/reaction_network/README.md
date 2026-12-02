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
validation. The review traces directions that consume the focus species, then
follows allowed inventory updates until a declared completion event or a
return to the initial inventory. Reports identify terminals, unknown vacancy
changes, and branches that reach the search limit. Completion labels describe
the requested observation and require scientific review. The result is
reachability for the supplied graph and counts. It carries no probabilities,
spatial assignments, atom lineage, scientific acceptance or execution
permission. A branch with no modeled completion is a reason to inspect
missing chemistry or model scope.
