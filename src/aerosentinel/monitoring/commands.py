import argparse
from datetime import UTC, datetime
from pathlib import Path

from aerosentinel.config import Settings
from aerosentinel.lake.storage import LakeError
from aerosentinel.monitoring.contracts import Bundle, MonitorConfig
from aerosentinel.monitoring.store import acknowledge, database, history, read_evidence, run


def timestamp(text: str) -> datetime:
    try:
        value = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Expected an ISO 8601 timestamp.") from exc
    if value.utcoffset() is None:
        raise argparse.ArgumentTypeError("Include a timezone in the timestamp.")
    return value.astimezone(UTC)


def add_commands(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", type=Path)
    commands = parser.add_subparsers(dest="monitor_command", required=True)
    monitor = commands.add_parser(
        "run", help="Evaluate one monitoring window and persist evidence."
    )
    for name in ("config", "reference", "current"):
        monitor.add_argument(name, type=Path)
    monitor.add_argument("--reference-end", type=timestamp, required=True)
    monitor.add_argument("--as-of", type=timestamp, required=True)
    monitor.add_argument("--no-evidently", action="store_true")
    commands.add_parser("history").add_argument("stream")
    commands.add_parser("evidence").add_argument("evidence_id")
    commands.add_parser("acknowledge").add_argument("incident_id")
    bench = commands.add_parser("benchmark", help="Score controlled faults and negative controls.")
    bench.add_argument("--seeds", type=int, default=3)
    fixture = commands.add_parser(
        "fixture", help="Write labeled demo inputs for a controlled fault."
    )
    fixture.add_argument("scenario")
    fixture.add_argument("out", type=Path)


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    command = args.monitor_command
    if command == "benchmark":
        from aerosentinel.monitoring.scenarios import benchmark

        if not 1 <= args.seeds <= 10:
            raise LakeError("Benchmark supports 1–10 seeds.")
        return benchmark(args.seeds)
    if command == "fixture":
        from aerosentinel.monitoring.scenarios import (
            CASES,
            ONSET,
            REFERENCE_END,
            configuration,
            make_bundle,
        )

        if args.scenario not in CASES:
            raise LakeError(f"Choose a scenario from {', '.join(CASES)}.")
        args.out.mkdir(parents=True, exist_ok=False)
        inputs = {
            "config": configuration(f"fixture-{args.scenario}"),
            "reference": make_bundle("stable", 300, reference=True),
            "current": make_bundle(args.scenario, 100),
        }
        for name, model in inputs.items():
            (args.out / f"{name}.json").write_text(model.model_dump_json(indent=2) + "\n")
        return {
            "reference_end": REFERENCE_END.isoformat(),
            "fault_onset": ONSET.isoformat(),
            "expected": sorted(CASES[args.scenario]),
        }
    with database(args.database or settings.workspace_dir / "monitoring" / "history.sqlite") as db:
        if command == "history":
            return history(db, args.stream)
        if command == "evidence":
            return read_evidence(db, args.evidence_id)
        if command == "acknowledge":
            return acknowledge(db, args.incident_id, datetime.now(UTC))
        return run(
            db,
            MonitorConfig.model_validate_json(args.config.read_bytes()),
            Bundle.model_validate_json(args.reference.read_bytes()),
            Bundle.model_validate_json(args.current.read_bytes()),
            args.reference_end,
            args.as_of,
            include_evidently=not args.no_evidently,
        )
