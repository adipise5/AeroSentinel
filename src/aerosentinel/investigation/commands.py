import argparse
import os
from pathlib import Path

from aerosentinel.config import Settings
from aerosentinel.investigation.ollama import MODEL


def add_commands(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", type=Path)
    parser.add_argument(
        "--endpoint", default=os.getenv("AEROSENTINEL_OLLAMA_URL", "http://127.0.0.1:11434")
    )
    parser.add_argument("--model", default=MODEL)
    commands = parser.add_subparsers(dest="investigate_command", required=True)
    run = commands.add_parser("run", help="Produce an advisory investigation of an incident.")
    run.add_argument("incident")
    run.add_argument("--strategy", choices=("rules", "single", "multi"), default="rules")
    run.add_argument("--metadata", type=Path, help="Local lifecycle model metadata export.")
    run.add_argument("--history", type=Path, help="Local matching forecasting selection report.")
    commands.add_parser("probe").add_argument("incident")
    fixture = commands.add_parser("fixture")
    fixture.add_argument("scenario")
    commands.add_parser("benchmark")


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    from aerosentinel.investigation.benchmark import CASES, benchmark, fixture
    from aerosentinel.investigation.service import investigate, probe
    from aerosentinel.lake.storage import LakeError

    database = args.database or settings.workspace_dir / "monitoring" / "history.sqlite"
    if args.investigate_command == "benchmark":
        return benchmark(args.endpoint, args.model)
    if args.investigate_command == "fixture":
        if args.scenario not in CASES:
            raise LakeError(f"Choose a fixture from {', '.join(CASES)}.")
        return {"incident_id": fixture(database, args.scenario), "database": str(database)}
    if args.investigate_command == "probe":
        return probe(database, args.incident, args.endpoint, args.model)
    return investigate(
        database,
        args.incident,
        args.strategy,
        args.endpoint,
        model=args.model,
        metadata=args.metadata,
        history=args.history,
    )
