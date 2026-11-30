# Delegated atomistic strategy (v0.4)

## Capability audit before implementation

| Capability inspected | Reuse and boundary |
|---|---|
| ASE and structural I/O | AdsMind calls ASE to read structure bytes and validate initial geometry. The Fe adsorption builder reads and writes Direct POSCAR and preserves the supported cell and constraints. ASE also supports CIF, and pymatgen is an optional VASP extra. Neither file conversion nor a formula identifies the working surface termination. CIF conversion is outside this demonstration. |
| Site detection | AdsMind dispatches from surface family and configuration. Fe(110) uses top-layer and pair geometry in the Fe builder. Other surfaces can require an explicit reviewed site manifest. There is no general active-site predictor here. |
| Candidate generation | AdsMind checks reviewed plans, motif coverage, binding and geometry before publishing coordinates. Use the existing reviewed local single-species route with no relaxation. The demonstration uses the registered clean slab and three previously reviewed local CO motifs. |
| Geometry validation | AdsMind independently checks the generated tree using ASE and the owned analysis rules. A pass describes an initial structure. Stability, reaction connectivity, barriers, kinetics and the working active phase require separate evidence. |
| Evidence and Registry | The persistent session owns research-task identity and evidence hashes. Existing step-12A promotion receipts and their parent audit identify the reviewed calculations. The adapter consumes those references read-only. |
| Installed runtime | Legacy AdsMind imports use the installed role resolver. Run the existing common-owned algorithms in a fixed isolated Python subprocess with the compatibility role and ASE available. The role contributes the import inventory. No solver entry point is called. |
| Missing boundary | The baseline lacks a bounded delegation, a model specification with field-level evidence, a critic and a verified handoff. Implement those inside the existing common Research Agent. Keep surface-specific branches in their owning scientific modules. |

## Director and Specialist contract

The Director delegates one ready task declaring method `atomistic_strategy`. Its assignment binds the session UUID, task ID, v0.3 task fingerprint, source catalog, interpreted evidence cards and permitted geometry recipe. The operator pins the assignment bytes with an independently supplied SHA-256. Source paths resolve under the assignment directory. Each card identifies its source and polarity. A documented claim must reproduce an attested card value. The Director owns the accuracy of these interpretations. Hash checks establish byte identity.

The Specialist can read any subset of its cards and request the approved geometry batch without further Director turns. It compares the returned candidate IDs, submits a model specification and action plan, and critiques its assumptions, alternatives, missing evidence and failure patterns. The host returns rejected proposals for revision within the remaining budget. A geometry refusal can lead to a request for evidence or additional authorization. The Critic is a distinct turn in the same Specialist context. Deterministic validation owns the decision to return the result.

The versioned [CatalystModelSpec schema](../../src/sbq123/common/resources/research_agent/catalyst-model-spec-v1.json) uses `documented`, `hypothesis` and `unknown` for each field. Unknown values are null. Hypotheses require an evidence basis. Disputed fields remain unresolved, with both evidence lists retained. The host checks the registered slab identity, adsorbate, candidate inventory and structure hashes. Free-text plans, comparisons, critiques and discoveries remain attributed model interpretations.

The geometry worker accepts a Director-pinned reviewed single-species batch, up to eight motifs and 256 slab atoms. Direct calls to the existing site detector, candidate generator and validator run in a fixed child process. Coordinates, tool paths, shell commands, relaxation backends and new template paths cannot be supplied in a model message. Source snapshots and validation reports stay local. The configured live service receives session planning context, card summaries and candidate labels. It receives no raw coordinates or Registry receipts from these tools.

The host reserves the task with the v0.3 generation check. It only closes it through the existing receipt reconciliation and lifecycle transitions, atomically binding the result hash to the task. An evidence request or exhausted budget ends the bounded attempt with its reason and an unsuccessful task phase. A concurrent session update or an interrupted process leaves the running task for explicit reconciliation. The original scientific records and their qualification remain with the existing owners.

## Running the example

Use an isolated Python 3.13 environment with the candidate common wheel, ASE and the matching baseline MKM wheel for the legacy import inventory. The CLI can inspect sessions and run the contract tests in the common-only environment. Use the Research Agent CLI from the installed package:

```shell
python -I -B tests/v32/research_agent/atomistic_example.py WORKSPACE NEW_INPUT_DIRECTORY
python -I -B -m sbq123.common.research_agent delegate-atomistic --db NEW_INPUT_DIRECTORY/session.db --task precursor_models --assignment NEW_INPUT_DIRECTORY/assignment.json --sha256 PRINTED_DIGEST --script NEW_INPUT_DIRECTORY/script.json --out NEW_RESULT_DIRECTORY
```

For an independently generated live result, prepare a fresh session and replace `--script ...` with the operator's `--model-config FILE`. The account and model can be checked with the existing `doctor` command. Set `--max-turns`, `--max-actions` and `--timeout-seconds` at delegation. Defaults are 10, 5 and 360 respectively.

Inspect `director.json` for the handoff, `result.json` for the specification, critique, missing prerequisites and hashes, `turns.json` for the requests and transport bindings, and `geometry/validation.json` for owner checks. Exit 0 means the bounded assignment returned a checked result. An incomplete result uses exit 2. In every case, scientific qualification requires a separate owning-module review.

## Fe(110) demonstration and open scientific question

The local example binds the relaxed 45-atom slab from job 9557161 (SHA-256 `3337ad4e89a2719551035fadbd5082a60c12cafcadc14748d8b48a198379109d`), the existing reviewed CO plan and the three step-12A Registry receipts. It reproduces the historical C-bound top, short-bridge and long-bridge starting hypotheses. The example reuses that reviewed local selection. It performs no new literature search or minimum-energy ranking. Geometry alone leaves the operating active phase, coverage, surface termination, relaxed site identity and dissociation pathway open.

For independent scientific review, given this clean-slab reference and the three registered precursor motifs, which condition-matched evidence would distinguish a reacting precursor from a starting geometry that migrates during relaxation? The current return package supplies the geometry comparisons and lacks the matched endpoint, connectivity and transition-state evidence needed to answer that question.

## Qualifying an existing adsorption geometry

Run `python -I -m sbq123.common.research_agent qualify-atomistic` in the installed common + MKM/ASE environment. Supply `--db SESSION --parent-run RUN --assignment ASSIGNMENT --registry REGISTRY --files RAW_ROOT --purpose relaxed_adsorption_geometry` and either `--script FILE` or `--model-config FILE`. The local operator selects the Registry and the purpose. RAW_ROOT contains one directory per planned site with INCAR, KPOINTS, OSZICAR, OUTCAR and CONTCAR from the same historical job. The command prints one JSON result.

The decision links to a completed v0.4 result, its Director assignment, the generated POSCAR, the reviewed starting motif, the historical POSCAR digest, the exact calculation and job, and registered OUTCAR and CONTCAR hashes. The host rechecks ordered coordinates, the cell and the fixed substrate against the first and last ionic frames. OUTCAR prints Cartesian positions to five decimals. The representation check allows 0.0000051 Å per component. The existing VASP convergence and adsorption geometry rules supply the physical acceptance criteria.

| Stage or outcome | Required evidence |
| --- | --- |
| generated | Session-bound candidate and intact input bytes |
| geometry_validated | Recorded AdsMind initial-geometry validation |
| calculation_completed | Bound, normally terminated VASP output |
| numerically_converged | Completed output, final SCF and ionic convergence, force on movable atoms within the recorded EDIFFG |
| scientifically_qualified | All preceding stages, mapped final geometry, applicable owner validation and a purpose covered by that review |
| rejected | Affirmative mapped geometry failure, or a verified migration for a purpose requiring the original site |
| unresolved | Missing identity, authority or evidence for the purpose. A failure to authenticate the parent batch blocks the command before persistence. |

`relaxed_adsorption_geometry` permits a verified site transformation. `original_site_geometry` requires the same final site. The current provider leaves `stable_minimum` unresolved because the inputs lack vibrational validation. The Provider consumes the existing reviewed adsorption tuple and the historical Step 12A classifier. Other methods and reference conventions require their own applicable provider evidence. A geometry qualification grants no calculation or publication authority.

Pairs carry a signed right-minus-left electronic adsorption-energy difference only when the conditions, Registry fingerprint, direct clean/gas references, definition and unit agree. Energy availability and geometry reuse are separate fields. An absent Registry record or verified failed result may produce an input- and parameter-bound calculation proposal. Reconciliation, duplicate checking and execution authorization remain prerequisites. Missing local files for known work lead to evidence recovery.

The Specialist proposes an outcome and recommendation for each candidate. A separate critique turn considers assumptions, alternatives, missing observations and historical failures. Structured host checks constrain the decisions. Both messages are recorded with the backend identity. Only a successful gate appends a content-addressed decision in `atomistic_qualifications` on the original research session. Retrying an identical decision is idempotent. A stale session generation requires another inspection.

### Architecture decisions

Keep the decision contract in the research Agent and reuse the existing session transaction, AdsMind geometry assessment, VASP parsers and read-only Registry. A review needs neither its own calculation engine nor a second task graph. The VASP reader converts textual integer tokens at its parsing boundary so that strict JSON integer validation remains available to structured inputs. The local review package records the case evidence, pairwise comparison, historical limitations and the question for independent review.
