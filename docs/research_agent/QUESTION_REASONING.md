# Question-scoped scientific reasoning

A scoped Director case opts in with a `reasoning` object containing
`question_id` and `observables`. Each observable uses an existing case
requirement ID and declares its scientific scope, description and either
a null measurement or a geometry criterion. A geometry criterion pins the
exact structure SHA-256, metric, threshold and inclusive comparison.
Available metrics are minimum adsorbate-lattice distance in angstroms and
one explicitly declared angle in degrees. A configuration with a different
digest cannot support that measurement.

`session step` accepts a `hypothesis_review` message containing immutable
hypothesis and investigation definitions. Each hypothesis declares assumptions,
predictions, necessary falsification conditions, uncertainty, and an optional
predecessor. The Director accepts only registered observable IDs and predicted
`met` or `unmet` outcomes. Case observations, owner-pinned independent project
observations, and verified Specialist results supply actual outcomes. A
proposal cannot supply a value, an acceptance status or a new trust record.

When a case declares `propose_observables: true`, it may start with no
pre-registered observable. The Director can add prospective designs in the
`observables` array of `hypothesis_review`. Each design gives a scoped
variable, comparison conditions, method, required controls, and a numerical
criterion with units and direction. Use a new ID for a changed design.
Proposed IDs cannot override case requirements or host observations. They
define how future evidence could discriminate. Their presence supplies no
measurement or validation credit.

The opted-in inspection reports each active pair with shared, opposed and
one-sided predictions. It names studies assigned to the opposed predictions
and separates current proposals, locally ready studies and matched observations.
A ready analytical packet may support a research task without directly testing
the proposed observable. Authority to interpret an outcome remains with the
case-defined scope and its validated evidence.

`session inspect` exposes the current question, ranked investigations,
counterevidence, supporting references, task and result identities and the
next decision. Existing session checkpoints retain prior question snapshots.
`recorded_version` identifies the last persisted reassessment. If read-only
inspection detects a change, `current_is_recorded` reports whether a checkpoint
already contains it. `session resume` rechecks sources and records updated
evidence. A state-changing `session cancel` records the updated question in
the cancellation transaction. For a separate source file that changed incompatibly, the old
checkpoint remains available for audit.

For a test, the rank first considers local availability and then compares the
number of live hypothesis pairs predicting opposite outcomes, the number of
hypotheses covered, the declared ordinal cost and resource units. The rank
does not calculate entropy or assign numerical probabilities. A named
production investigation can create an approval-pending intention. A
literature or experimental suggestion remains a recommendation. The decision
counts discriminating pairs only from available, unexecuted proposals.
Approval and acquisition stay explicit conditions for external routes.

Send `{"type":"investigate","id":null}` to materialize the highest-ranked local
test or give an admitted study ID. The host compiles the existing Director
task contract, binds the question and prediction versions, creates prerequisite
edges and records the resulting task. The existing `session run` route schedules
it. A queued test with all targets superseded is no longer eligible to start.
Running work retains its bindings. A completed test keeps its original target
versions and can supply a validated observation to a later hypothesis on the
same observable. The input, dependency and artifact checks still apply.

The Critic distinguishes a proposed or executed test from an observation
sufficient to evaluate a hypothesis. A geometry review can provide limited
numeric observations only when the output is current, validated, bound to
the test and matches the pinned configuration. Falsification requires a
necessary in-scope contradiction from a verified geometry or an independently
pinned owner record, with opposing evidence preserved. Geometric evidence
remains contextual for chemistry. Observed mismatches outside the declared
scope retain provenance in `out_of_scope_mismatches`. Failed or cancelled
attempts leave the hypothesis evidence unchanged. Prior conclusions are
reassessed when checked sources change.

The installed B2 replay is `tools/v32/phase1_w3_b2.py`. It compares four
chemical hypotheses plus two narrowly defined properties of a frozen seed.
The only falsification concerns an angle on that seed.
