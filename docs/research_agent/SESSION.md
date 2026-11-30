# Persistent research sessions (v0.3)

A session keeps one research goal across commands and process exits. The operator opens a v0.2 adaptive case, supplies the research scope and chooses a local SQLite file. The host assigns a UUID once. Every successful mutation is a checkpoint. A read-only inspection works offline, including when the original evidence is temporarily unavailable.

## Start and resume

These examples run with Python from the installed common wheel environment. Run them from the release checkout to use the bundled fixture. `study.db` must be a new path in an existing local directory.

```shell
python -m sbq123.common.research_agent session create --db study.db --case tests/v32/research_agent/fixtures/adaptive/missing.json --scope "Surface study"
python -m sbq123.common.research_agent session add-evidence --db study.db --id intake
python -m sbq123.common.research_agent session pause --db study.db
python -m sbq123.common.research_agent session resume --db study.db
python -m sbq123.common.research_agent session inspect --db study.db
python -m sbq123.common.research_agent session inspect --db study.db --version 1
```

With an active session, `step --message reply.json` accepts one recorded Supervisor message. `step --model-config config.json --timeout-seconds 120` requests one bounded model turn using the existing adapter. The adapter receives the verified adaptive observations, prior decisions, task scope and lifecycle summary. The host validates its reply under the v0.2 contract and checks the generation before committing it. A simultaneous operator change makes the outstanding response stale. A model reply can request a visible evidence ID or propose a decision. Lifecycle commands and reviewer dispositions require the host entry point.

Use `add-evidence --case extended.json` to register appended batches. The host checks the original goal, tasks, evidence catalog entries, requirements and batch prefix. `add-evidence --id ID` verifies the visible document's bytes before recording its ID and hash. Use a new evidence ID and a new batch for a later finding. Keep earlier manifests and documents at their bound paths for reproducibility.

## Checkpoint contract

| Field | Meaning |
|---|---|
| `schema_version`, `session_id`, `generation`, `status` | Schema 1, stable UUID, optimistic concurrency token and active/paused state. |
| `goal`, `scope`, `case`, `case_history` | Original goal and scope, selected case path and byte digest, and ordered case bindings. |
| `evidence`, `read_order`, `project_sources`, `evidence_issues` | Verified reference digests, retrieval order for adaptive documents, external project identities, and issues from the last resume. Original observation documents stay with their owners. |
| `tasks` | Stable research IDs, identity fields and fingerprints, prerequisites, lifecycle phase, effective status, execution binding, and current decision including hypotheses. |
| `batch`, `assessed`, `open_questions`, `limitations` | Adaptive progress, scoped assessments, questions of open decided tasks and limits of the supported research claims. |
| `plan_version`, `history`, `checkpoints` | Current version, ordered task patches and command/decision receipts. Each plan patch includes previous/new version, reason, triggering hashes and changed, preserved and superseded IDs. Only changed rows are saved in each patch. |

The initial task set is version 1. Reading a document or processing irrelevant evidence can advance the checkpoint generation with the same plan version. Decisions use the host-derived states `supported`, `challenged`, `contested` and `unresolved`. Each hypothesis stores its supporting IDs, contradicting IDs and unresolved requirements separately. An explicit reviewer rejection adds `rejected` and retains the underlying `evidence_status`, rationale and references. Scientific acceptance belongs to the owning scientific module.

## Task lifecycle

| Recorded phase | Ordinary next phases |
|---|---|
| proposed | ready, blocked, awaiting_approval, cancelled |
| ready | running, blocked, awaiting_approval, cancelled |
| blocked | ready, awaiting_approval, cancelled |
| awaiting_approval | ready, blocked, cancelled |
| running | completed, failed, cancelled, after matching terminal observation and operator transition |
| completed, failed, cancelled, superseded | Closed to ordinary transitions |

The host can explicitly supersede proposed, ready, blocked, awaiting-approval, failed or cancelled work with an open replacement. Completed and running tasks reject supersession before any dependency is changed. Completed tasks retain their completion metadata and historical snapshots. It retains the old task, rewires eligible unfinished dependents and checks the whole graph for cycles in the same transaction. Running dependents prevent rewiring. Completed dependents keep their recorded prerequisite. Missing or unfinished prerequisites block the affected branch. A proposed or ready task can display an effective status of `blocked` while retaining its recorded phase. Separate fields show `blocked_by` and `stale_evidence`. Lifecycle readiness describes the research work item. Solver-specific prerequisites and approvals still belong to their existing owners.

An identity comprises objective, method, scope, physical conditions with explicit units, and sorted input IDs and hashes. Key order and numeric spellings such as 400 and 400.0 compare equally. Units and categorical values are compared literally. The same declaration returns the original ID. A duplicate with different prerequisites is rejected so an operator can review the existing task explicitly.

## Host commands

Use `session apply --db study.db --input command.json`. All mutations except creation accept `--expected-generation N`. Example command file:

```json
{
  "op": "add-task",
  "args": {
    "id": "temperature_review", "objective": "Review the operating temperature",
    "method": "inspect_record", "scope": "surface study",
    "conditions": {"temperature": {"value": 400, "unit": "K"}},
    "evidence": ["intake"], "depends_on": ["conditions"], "requirements": ["conditions_review"]
  },
  "reason": "Review the temperature once the conditions task completes",
  "trigger": ["intake"]
}
```

| Operation | Required `args` fields | Effect |
|---|---|---|
| add-task | id, objective, method, scope, conditions, evidence, depends_on, requirements | Register a task. Dependencies name research tasks. Requirements name adaptive evidence scopes. Empty requirements allow a lifecycle-only work item. |
| dependencies | task, depends_on | Replace the prerequisite list after validating references, phase and cycles. |
| transition | task, to, calculation_id | Record an ordinary transition. Supply null for local work or an existing calculation ID when recording running work. |
| reconcile | task, observation | Verify an owner-reported observation for a running task. Retain the execution reference and reported status. |
| supersede | task, replacement | Preserve the retired work and bind eligible dependents to the replacement. |
| reject-hypothesis | task, hypothesis, reviewer, reason, evidence | Record an operator disposition with scoped, verified evidence. |
| link-evidence | kind, id, sha256 | Resolve an approved record through the existing independently pinned project Evidence store. Use the returned `project/KIND/ID` key in task inputs or triggers. |
| restore-plan | version, tasks | Reapply the selected historical dependencies and decisions to open work as a new patch when they differ. The host checks source hashes, scoped evidence, pending observations, reviewer dispositions and graph validity. |
| pause, resume | empty object | Checkpoint the session or recheck observed source bindings and flag running tasks for reconciliation. |

The envelope also takes a nonempty `reason` and a list of verified evidence IDs in `trigger`. Session inspection materializes any historical task and hypothesis snapshot from its ordered patches. Restoring selected tasks leaves calculation identities and actual lifecycle phases intact. When new evidence conflicts with the earlier plan, the earlier version remains available for inspection.

## Reconciliation and authority

On restart use `resume`, even if the previous process ended while active. Every running task is flagged for reconciliation. Other eligible research branches can proceed. A missing or changed observed source is reported per ID. A changed case manifest blocks mutations until the original manifest is restored. The adaptive Supervisor needs the verified documents in its evidence window to issue a revision.

For a registered calculation, supply `{"registry":"PATH","job_record_id":"JOB","status_event_id":12}` in `observation`. The host opens the operator-selected Calculation Registry read-only, requires a nonempty calculation ID, binds the latest job observation to that exact ID and rechecks it before closure. Unrecognized scheduler statuses map to unknown. The resulting observation records `authority: calculation_registry`. Once bound, the same registry and job are required. Alternatively the operator can present a reviewed receipt `{"path":"PATH","sha256":"DIGEST"}`. Its JSON must contain `subject` (the calculation or local task ID), `source_id` and `status` (`unknown`, `running`, `finished`, `failed`, or `cancelled`). The resulting observation records `authority: operator_receipt`. Its hash binds its bytes. For a calculation-bound task without an existing Registry binding, the operator's explicit host `reconcile` command with the receipt and a reason selects this source. The host never falls back to a receipt automatically. A receipt cannot replace a Registry binding or independently establish scheduler state. The local operator is responsible for the authenticity and freshness of operator-supplied receipts and registry selection. An unknown status keeps reconciliation open. A terminal observation records external status. Closing the research task takes a separate command. Neither operation qualifies a scientific result.

On resume, the host checks each stored source discriminator and re-verifies the current sources of running tasks. The result reports rejected bindings in `execution_issues`. Every running task still requires explicit reconciliation. A schema-1 observation with no discriminator can be classified from the exact historical Registry or receipt field set. Resume reports the classification in `legacy_authorities` and preserves the original observation and plan history. A new successful reconciliation writes the tagged observation. Unknown, inconsistent or ambiguous observations cannot authorize a transition. Closed tasks retain their observations as historical records, without requiring that an old event still be the latest Registry event.

## Architecture decisions and limits

- The existing State Manager owns repository handoffs and events. A private research session has a different lifetime and multiple independent tasks. Its local checkpoint uses standard-library SQLite, an exclusive create, a single writer transaction and an optional generation check. No event is appended to the repository EventStore. An interruption rolls back the incomplete transaction.
- The session layer reuses the adaptive case reader, decision validator, evidence resolver, artifact hashes and workflow provenance checks. A new scoped task gets its first decision from the previously decided evidence window. Unaffected tasks keep their existing decisions. Linked project records supply verified task identities. Only explicitly scoped synthetic case findings participate in adaptive hypothesis assessment.
- Session files contain planning metadata and reference hashes. The checkpoint digest detects accidental corruption. Local filesystem permissions and the external evidence trust configuration govern access and authenticity. Protect the database and source files together. This design assumes a local filesystem with SQLite locking and hard-link support, small research sessions and one database per session. Full checkpoint rewrites scale with the retained history.
- The Agent can record an existing calculation identity. It has no submission or cancellation client. Human or owning-module validation remains necessary to use any scientific result. Historical plans are inspectable without filesystem access to the evidence, and a new active decision or restore requires live verification.
