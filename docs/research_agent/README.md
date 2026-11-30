# Research Agent

The common wheel supplies a bounded Supervisor for synthetic research planning. It sends the research goal, open tasks, evidence IDs and previous observations to a model. The host accepts two read operations, `list` and `read`. Each read resolves a registered file within the case directory and checks the bytes against its declared SHA-256. The final plan accounts for every task and cites retrieved evidence.

## Delegated atomistic strategy (v0.4)

The Director can delegate a bounded structure comparison to the Atomistic Strategy Specialist. See [the capability audit, model contract and Fe(110) example](ATOMISTIC.md).

## Persistent research sessions (v0.3)

The session CLI checkpoints tasks, evidence references and hypotheses across process exits. For commands, storage guarantees and lifecycle transitions, see the [research session contract](SESSION.md).

## Adaptive research planning (v0.2)

A synthetic case can now include a `planning` object. The same installed CLI then runs one Supervisor with versioned plans. A case without this object uses the v0.1 request/final contract. For an example with evidence arriving after an initial decision, see [the contradictory dossier](../../tests/v32/research_agent/fixtures/adaptive/contradictory.json).

`requirements` describes observable prerequisites by ID. `dependencies` maps each task to the prerequisites relevant to it. `batches` specifies when registered documents become available in a controlled evaluation. A document ID appears once. An initial empty batch can represent a known evidence gap. Each adaptive document declares synthetic observations in `findings` using `met`, `unmet` or `unknown`. Optional `resource_notes` records a source-supplied estimate for an action category. The host verifies the whole document against the manifest before exposing any observation, including resource notes. Edited or superseding evidence is supplied as a new versioned document. This prototype retains disagreement when scoped sources conflict.

For example, from the repository root with the common wheel installed, choose fresh directories outside the case folder:

```text
python -I -B -m sbq123.common.research_agent run --case tests/v32/research_agent/fixtures/adaptive/valid.json --backend live --model-config model.local.json --out RUN --max-turns 10 --max-actions 6 --timeout-seconds 360
python -I -B -m sbq123.common.research_agent verify --run-dir RUN --expect-backend live
python -I -B -m sbq123.common.research_agent replay --run-dir RUN --out REPLAY
python -I -B -m sbq123.common.research_agent verify --run-dir REPLAY --expect-backend replay
```

For an offline mechanism check, generate an explicit test transcript with `python tests/v32/research_agent/adaptive_examples.py valid SCRIPT.json`. Use the same run command with `--backend scripted --script SCRIPT.json` and omit the model configuration. The live backend rejects scripts. Model-visible inputs exclude this transcript, reference actions, case filenames and future batches.

### Decision and state contract

The model reads the current update through registered tools and submits `{"type":"decision","changes":{...}}`. Each changed task supplies an interpretation, cited observations, missing prerequisites, testable hypotheses, two to six alternatives, selection (or null when none is feasible), rationale, a decision-changing observation and a six-part critique. The field-level protocol is defined in [planning.py](../../src/sbq123/common/research_agent/planning.py). [Host checks](../../src/sbq123/common/research_agent/planning_contract.py) enforce the action vocabulary, provenance, hypothesis identities, prerequisite statuses and planning-only permissions.

- **Observed facts.** The state preserves the original synthetic observations and SHA-256 identities. The host groups reports by prerequisite and records unknown or conflicting evidence explicitly.
- **Hypotheses.** A hypothesis has a task-local stable ID, description, scope, predicted observation and revision reason. The host derives the working status relative to the prediction: supporting reports alone yield `supported`, opposing reports alone yield `challenged`, both yield `contested`, and neither yields `unresolved`. Unknown findings count on neither side. A contested hypothesis retains both lists of document IDs and its outstanding prerequisite. Later document versions accumulate as observations. A domain reviewer decides whether a source supersedes another. Existing receipts remain bound to the source version that produced them. An observation can support multiple competing explanations. Falsification of one predicted condition can challenge an explanation without establishing a scientific verdict.
- **Alternatives.** Each proposal names its target, objective, category, required prerequisites, expected information, limitation, risk, authorization, relative trade-off and expected plan effect. The host supplies blockers and any source-backed resource notes. A selected computation proposal requires all declared task prerequisites and gives no permission to compute. An action marked as requiring external authorization is ineligible. Every non-selected candidate remains in the comparison.
- **Revisions.** Only tasks with changed scoped evidence can be patched. The host validates the complete patch before changing state. Each revision records the triggering hashes, affected tasks and hypotheses, invalidated prerequisites, preserved tasks and the patch. An irrelevant update appends an assessment event with the existing plan version. The journal records both actual tool reads and each model response. Replay rebuilds the versions with the same checks.

### Architecture decision and limits

The existing loop, read-only tool registry, artifact hashing, journal, verifier and model transport serve both protocols. New code owns the run-local planning contract. Production State Manager, Calculation Registry, scientific validators and execution gates retain their respective responsibilities. The planner has no write path to them. A future consumption of production evidence would need its owner's formal handoff. Case data specifies dependencies and the order of incoming evidence; the model chooses the research alternatives and their ordering. This keeps reproducible experiments possible without encoding a scientific workflow in the Supervisor.

The deterministic checks cover identifiers, explicit prerequisite assertions, authorization, evidence identity and revision scope. Reviewers must assess whether qualitative interpretations follow from the cited evidence, whether the declared prerequisites are sufficient and whether the proposed action is scientifically worthwhile. Hypotheses currently predict one observable prerequisite each. Time and cost estimates are unknown unless supplied by the evidence. Important real-world questions such as deciding which source supersedes another still require domain review. Replay requires the original case and the matching installed source version.

## Use the installed wheel

Build and install the V3.2 common wheel in a Python 3.13 environment. From an independent directory run the following, replacing the case, model configuration and output paths. Every output directory must be new.

```text
python -I -B -m sbq123.common.research_agent doctor --model-config model.local.json
python -I -B -m sbq123.common.research_agent run --case CASE.json --backend live --model-config model.local.json --out RUN --max-turns 4 --max-actions 8 --timeout-seconds 360
python -I -B -m sbq123.common.research_agent verify --run-dir RUN --expect-backend live
python -I -B -m sbq123.common.research_agent replay --run-dir RUN --out REPLAY
python -I -B -m sbq123.common.research_agent verify --run-dir REPLAY --expect-backend replay
```

For deterministic mechanism testing use `--backend scripted` and omit the model configuration. Public synthetic case manifests live under `tests/v32/research_agent/fixtures`. For an installed-wheel check run `python -I -B -m unittest discover -s ABSOLUTE_TEST_DIRECTORY -p "test_*.py" -v`. Test assertions hold the reference actions outside the model-visible case.

## Live configuration

Supply a trusted local JSON file using the following fields. Fill in the installed CLI executable, current model and user configuration path. The adapter uses the existing Codex account. Doctor checks the account and model catalog. Each live run uses one ephemeral thread for all its decisions with environment access disabled, an empty work directory, no dynamic tools, disabled MCP servers, and approval policy `never`. Inputs sent to the existing model service consist of the goal, tool schema, task descriptions and synthetic observations. This release supports the locally verified Codex app-server protocol.

```json
{"transport":"codex-app-server-stdio","model":"MODEL_FROM_PROFILE","executable":"ABSOLUTE_CODEX_EXECUTABLE","config_ref":"ABSOLUTE_CONFIG_TOML"}
```

## Interpreting a run

Exit 0 records a completed mechanism operation. Exit 2 records unavailable evidence, configuration or budget. Exit 1 reports malformed protocol, integrity or runtime errors. Each run writes a journal, research state, final plan and receipt. The journal binds the exact model answer and prompt digest to its completed transport turn and records the host observations. The receipt identifies module bytes, case, tool descriptions, round counts and output digests. Charges remain unknown when the provider supplies no price. Replay rechecks registered inputs and regenerates the accepted plan without calling a model.

Verification checks local consistency against the installed code and available inputs. Receipts are unsigned. Replaying a moved case requires its recorded path to be available. Planning status concerns the next proposed research step. Scientific qualification and execution authorization belong to the owning module. No scientific solver is invoked.

For evidence-grounded bulk and surface construction, see the [v0.5 construction contract and capability audit](MODEL_CONSTRUCTION.md).
