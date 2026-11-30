# Research Agent v0.1

The common wheel supplies a bounded Supervisor for synthetic research planning. It sends the research goal, open tasks, evidence IDs and previous observations to a model. The host accepts two read operations, `list` and `read`. Each read resolves a registered file within the case directory and checks the bytes against its declared SHA-256. The final plan accounts for every task and cites retrieved evidence.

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
