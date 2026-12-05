# Research Director task-plan session

For local Specialist dispatch, see [Director execution](DIRECTOR_EXECUTION.md).

A scoped research case opts in with "director_budget": {"parallel_slots": 2, "resource_units": 4},
empty tasks, and the existing planning requirements and evidence batches. The case owns the
goal, scope, input IDs and budget. Task graphs and their revisions use the existing SQLite session.

Use session create, read registered evidence with session add-evidence --id ID, then run
session step --model-config FILE with an approved model transport. session step --message FILE
admits a recorded Director proposal through the same host checks. The recorded route is not a
live model run. session inspect shows the current queue, plan history and task evidence hashes.
The model sees scoped observations and the existing task graph. Its contract accepts task and
evidence IDs. Execution commands, file paths, budget changes and authorization are host-owned.

A proposal contains type: task_plan, reason, and tasks. Each task supplies id, objective,
method, role, depends_on, evidence, requirements, outputs, priority,
resource_units, reason, and replaces. Priority 1 is highest. Units are owner-defined
relative planning units. Dependencies use task IDs. Requirements use observation IDs declared
by the case. Evidence uses previously read and revalidated source IDs. An unchanged proposal is
idempotent. The recorded proposal digest recognizes an exact replay after dependency rewiring.
A revision replaces open or failed work with a distinct objective, method or evidence binding.
The scope is session-wide. Changing only dependencies, requirements or output names does not
create a distinct scientific fingerprint. Failed work and its reason remain in history. Running
and completed task identities remain protected by the session.

The host may use session apply with op dependencies to correct the DAG of an unstarted task.
The revision records the host's reason and the new edges. This explicit owner command is separate
from model proposals. Exact replay leaves an owner override in place.

The method catalog maps to the existing Mechanism & Literature, Atomistic Strategy, and
Kinetics & Discovery roles. Local work that satisfies dependencies and evidence has effective
status ready. The planner projects what fits the current resource wave. Recorded running work
consumes that capacity. A planned production method remains awaiting_approval in this session.
Missing requirements use the existing unknown, unmet and conflict assessments.

Local progress uses session apply with the existing transition and reconcile operations.
An owner-reported finished observation for a planned task additionally requires an outputs
reference with the path and SHA-256 of an sbq123-director-outputs/1 manifest. That manifest
binds the session ID, task ID, fingerprint and exact expected output keys. Every entry names a
distinct contained file and its SHA-256. Each local planning artifact has kind
sbq123-planning-result/1, its task and output IDs, and a nonempty summary. Artifacts are
rechecked before completion and before starting dependent work. This validates delivery
of a planning artifact. Readiness, running, finished reconciliation and completion use the same
prerequisite checks for current requirements, evidence and every inherited output. Resume requires
reconciliation of in-flight work and reports the affected task and artifact when a prior output
is invalid. The completed history remains intact. The current readiness view excludes its dependent
tasks. Scientific acceptance and execution remain with the owning gates.
