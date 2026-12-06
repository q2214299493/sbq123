# Director local Specialist execution

Phase 1 Work Item 2 extends the existing scoped Research Session. The Director
owns the objective and DAG. The session scheduler claims independent ready
work under its SQLite write transaction and starts local read-only Specialist
processes. Results return to the same task and checkpoint. Each worker receives
a single task contract with selected, hash-checked evidence and direct
prerequisite result digests. Its process receives a bounded request through
standard input. Its stdout carries the structured response. There is no
arbitrary command, live model, external submission or solver in the worker
catalog.

## Product commands

Create a Director case with the existing `session create`, admit evidence with
`session add-evidence`, and record a plan with `session step`. The new commands
use the same `python -m sbq123.common.research_agent` entry point.

~~~text
session run --db SESSION --timeout-seconds 120
session cancel --db SESSION --task TASK
session resume --db SESSION
session inspect --db SESSION
~~~

The planning result exposes priority, readiness, missing inputs and the
projected budget. `session run` claims the current wave and fills released slots
until it has drained its eligible work. Other processes can append evidence or
update independent work. An invocation with no claimable work can return while
a separate invocation still owns an active lease. Command exit code zero
indicates a completed orchestration request. Per-task failures and readiness are
in the JSON response and session history. A paused session stops new dispatch.
An already dispatched read-only operation can finish or be cancelled.
A state-changing cancellation records a checkpoint with the task and plan
version. For an active attempt the terminal result records its final phase.

## Task inputs

Existing plan messages remain valid. New task rows can include an optional
`inputs` object. A source selector has an admitted evidence ID and the one-based
index from that observation's source catalog. The host resolves the index and
copies only the required bytes. A selected source is limited to 256 KiB. The
serialized worker packet, including base64 and JSON overhead, is limited to
1 MiB. The host rechecks the sources and inherited outputs
before accepting a result. A mechanism review can also use `focus`, a list of
case requirement IDs to assess even when they are unresolved. A task's
`requirements` remain hard prerequisites. Mechanism task data contains
filtered findings and references. The Director receives typed Specialist
feedback with its uncertainty, failure category and recovery action.

| Method | Role | Local handoff |
| --- | --- | --- |
| `review_geometry` | Atomistic Strategy | A source-selected `structure-assessment/1` packet with one `row` for the existing geometry reviewer and a `sources` mapping to files in the same admitted evidence record. Geometry dispositions and uncertainty come from the owning module. |
| `prepare_atomistic` | Atomistic Strategy | A planning checklist built from a direct validated geometry review. Operations are `adsorption`, `activation`, `transition_state` and `charge_transfer`. |
| `review_evidence`, `compare_mechanisms` | Mechanism and Literature | The existing scoped assessment of findings, with optional admitted `{"records": [...]}` literature validated against the retrieval whitelist. |
| `review_kinetics` | Kinetics and Discovery | The existing reaction-intake report for `kinetic_handoff`. Missing data can produce a valid, explicitly limited readiness report. |
| `analyze_evidence` | Mechanism and Literature | A source-selected `sbq123-comparison/1` packet of compatible reported measurements or estimates. |
| `analyze_kinetics` | Kinetics and Discovery | A source-selected `sbq123-comparison/1` packet containing like-unit, like-basis rate comparisons. |
| `calculate_atomistic`, `calculate_kinetics` | Owning Specialist | Production intentions remain `awaiting_approval`. Owning modules and their gates retain execution authority. |

The two analysis methods claim only the arithmetic comparisons declared in the
admitted packet. Each packet gives the expected Specialist result kind, study
context, exact referenced source files and SHA-256 values, locators, operations,
and scientific limitations. Each operand gives its value, unit, reported basis,
one-based reference index and standard uncertainty or null. Ratios require a
nonzero divisor. Rate comparisons require compatible rate units, a nonnegative
numerator and a positive reference rate. Uncertainty remains unavailable when
the operands or their correlation are missing. The host recomputes the result
before accepting the handoff. An absent packet blocks dispatch, and incompatible
inputs fail without validated outputs.

The typed packet, source identity and calculated findings delimit the result.
Task objectives and named outputs can describe broader future work. The method
does not perform isotope signal calibration, model fitting, open-ended literature
synthesis or scientific qualification. Existing `review_evidence` checks
admitted registered findings and can report an empty assessment. It cannot
substitute for a numerical comparison or a qualified scientific result.

## Persistence and recovery

Claims use the current Director budget and task lifecycle. Each attempt has an
execution UUID, task input SHA-256, Specialist, revision, deadline, evidence and
prerequisite hashes. Workers have separate process deadlines. The coordinator
terminates and reaps timed-out or cancelled workers under its ownership. A
worker-side watchdog bounds orphan execution in ordinary Python execution.
The lease and execution UUID govern recovery and fence late commits.
`session resume` and `session run` recover expired attempts. The engine can
retry one transient or interrupted attempt when its fingerprint is unchanged.
Other failures record an action for the Director and block dependent work.
Invalid or scientifically rejected outputs remain in history. Revised work uses
a separate task identity where the existing graph requires it.

A managed result keeps separate process, output-validation and scientific
statuses. A valid structured failure envelope records the failure category
with output validation `NOT_EVALUATED`. A malformed or unbound result records
`OUTPUT_VALIDATION_FAILED`. A verified scientific rejection retains its
validated diagnostic report and blocks dependent work. Scientific acceptance
needs the owning module. The read-only methods currently produce no
`SCIENTIFIC_VALIDATION_SUCCESS` outcome. Hashes of the typed inline output and
its declared artifact IDs bind the accepted result. Current prerequisites are
rechecked on dependent dispatch and at successful finalization. Inspection shows
reassessment after evidence admission. Resume also checks already admitted files
for changes on disk.
Legacy owner receipts keep their existing CLI lifecycle. An autonomous
dependency requires a validated Specialist result handoff.

## Architecture decision

A bounded process per attempt gives the current local workload independent
timeout and resource control. The caller uses the existing SQLite transaction
for admission and finalization. Worker execution takes place outside that
transaction. The Director shares no task state with the Specialist process.
The Calc Registry, State Manager, Evidence trust store and production gates
continue to own their respective records. A distributed scheduler would add
a second scheduling authority to a single-host workload. Threads alone could
leave the only coordinator blocked inside a scientific library call.

The installed Benchmark B2 replay uses two frozen molecular configurations on
one existing Ru4 contact substrate, the real geometry and intake readers, a
controlled malformed mapping and a case extension. The script is
`tools/v32/phase1_w2_b2.py`.
