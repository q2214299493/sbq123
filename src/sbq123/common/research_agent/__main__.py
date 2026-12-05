"""Run from the installed sbq123-common wheel."""
import argparse
import json
from pathlib import Path

from . import atomistic, atomistic_qualification, characterization, session_commands, structure_assessment
from .contracts import Blocked
from . import structure_recovery
from .loop import run
from .model_adapter import doctor
from .recording import replay, verified


def main():
    parser = argparse.ArgumentParser(description="Bounded read-only synthetic research planner")
    commands = parser.add_subparsers(dest="command", required=True)
    session_commands.arguments(commands)
    atomistic.arguments(commands)
    atomistic.arguments(commands, "construct-atomistic")
    exploration = commands.add_parser("explore-adsorption", help="Build unapproved starting geometries from a bound AdsMind plan")
    exploration.add_argument("--manifest", required=True, type=Path)
    exploration.add_argument("--out", required=True, type=Path)
    structure_assessment.arguments(commands)
    atomistic_qualification.arguments(commands)
    characterization.arguments(commands)
    structure_recovery.arguments(commands)
    diag = commands.add_parser("doctor")
    diag.add_argument("--model-config", required=True, type=Path)
    launch = commands.add_parser("run")
    launch.add_argument("--case", required=True, type=Path)
    launch.add_argument("--backend", choices=("scripted", "live"), required=True)
    launch.add_argument("--out", required=True, type=Path)
    launch.add_argument("--model-config", type=Path)
    launch.add_argument("--script", type=Path, help="External model messages for adaptive scripted tests")
    launch.add_argument("--max-turns", type=int, default=4)
    launch.add_argument("--max-actions", type=int, default=8)
    launch.add_argument("--timeout-seconds", type=int, default=360)
    for name in ("replay", "verify"):
        action = commands.add_parser(name)
        action.add_argument("--run-dir", required=True, type=Path)
        if name == "verify":
            action.add_argument("--expect-backend", choices=("scripted", "live", "replay"), required=True)
        else:
            action.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "explore-adsorption":
            from .exploratory_adsorption import explore
            explore(args.manifest, args.out)
            return 0
        if args.command == "recover-structure":
            return structure_recovery.cli(args)
        if args.command == "characterize":
            return characterization.cli(args)
        if args.command == "assess-structures":
            return structure_assessment.cli(args)
        if args.command == "qualify-atomistic":
            return atomistic_qualification.cli(args)
        if args.command in ("delegate-atomistic", "construct-atomistic"):
            result = atomistic.run(args)
            print(json.dumps(result))
            return 0 if result["status"] == "completed" else 2
        if args.command == "session":
            return session_commands.cli(args)
        if args.command == "doctor":
            result = doctor(args.model_config)
        elif args.command == "run":
            result = run(args.case, args.backend, args.out, args.max_turns, args.max_actions,
                         args.timeout_seconds, args.model_config, args.script)
        elif args.command == "replay":
            result = replay(args.run_dir, args.out)
        else:
            result, _, _ = verified(args.run_dir, args.expect_backend)
        print(json.dumps({k: result[k] for k in ("status", "reason", "backend", "model_round_trips",
                         "host_tool_executions", "model", "scope") if k in result}, ensure_ascii=True))
        return {"BLOCKED": 2, "FAILED": 1}.get(result["status"], 0)
    except (Blocked, FileNotFoundError, PermissionError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 2
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
