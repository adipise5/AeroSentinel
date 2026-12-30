import argparse
import json
import logging
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from time import sleep

from aerosentinel.config import Settings
from aerosentinel.delhi.baseline import MODEL, evaluate
from aerosentinel.delhi.data import DelhiError, backfill, timestamp, write_json
from aerosentinel.delhi.live import poll

logger = logging.getLogger("aerosentinel.delhi")


def hour(value: str) -> datetime:
    try:
        parsed = timestamp(value)
        if parsed != parsed.replace(minute=0, second=0, microsecond=0):
            raise ValueError("Not a UTC hour.")
    except ValueError:
        raise argparse.ArgumentTypeError("Use a timezone-aware timestamp on a UTC hour.") from None
    return parsed


def add_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="delhi_command", required=True)
    archive = commands.add_parser("backfill", help="Download a dated OpenAQ archive snapshot.")
    archive.add_argument("--start", type=date.fromisoformat, required=True)
    archive.add_argument(
        "--end", type=date.fromisoformat, required=True, help="Exclusive UTC date."
    )
    baseline = commands.add_parser("evaluate", help="Score a frozen one-hour persistence baseline.")
    baseline.add_argument("--start", type=hour, required=True)
    baseline.add_argument("--end", type=hour, required=True, help="Exclusive target hour end.")
    training = commands.add_parser("train", help="Fit and compare Delhi forecasting candidates.")
    training.add_argument("--validation-start", type=hour, required=True)
    training.add_argument("--test-start", type=hour, required=True)
    training.add_argument("--end", type=hour, required=True, help="Exclusive test target hour.")
    training.add_argument("--output", type=Path, help="Directory for training evidence.")
    training.add_argument("--spark", action="store_true", help="Compare optional PySpark ML ridge.")
    activation = commands.add_parser(
        "activate", help="Approve a verified Delhi model for live use."
    )
    activation.add_argument(
        "--sha256", required=True, help="Digest from the local training report."
    )
    activation.add_argument("--operator", required=True)
    rollback = commands.add_parser(
        "use-persistence", help="Restore the Delhi persistence baseline."
    )
    rollback.add_argument("--operator", required=True)
    collector = commands.add_parser("poll", help="Collect a recent window from OpenAQ API v3.")
    collector.add_argument("--lookback-hours", type=int, choices=range(1, 73), default=24)
    collector.add_argument(
        "--watch", action="store_true", help="Keep polling every fifteen minutes."
    )
    forecast = commands.add_parser("predict", help="Predict from observations available by origin.")
    forecast.add_argument("--origin", type=hour)


def collect(directory: Path, args: argparse.Namespace, key: str) -> dict:
    last_report = None
    try:
        while True:
            last_report = poll(
                directory, key, datetime.now(UTC), timedelta(hours=args.lookback_hours)
            )
            write_json(directory / "last-poll.json", last_report)
            if not args.watch:
                return last_report
            level = logging.WARNING if last_report["failed_stations"] else logging.INFO
            logger.log(
                level,
                "%s",
                json.dumps(last_report, sort_keys=True),
                extra={"event": "delhi.poll_cycle"},
            )
            sleep(900)
    except KeyboardInterrupt:
        return last_report or {"status": "interrupted", "failed_stations": 0}


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    directory = settings.workspace_dir / "delhi"
    match args.delhi_command:
        case "backfill":
            return backfill(directory, args.start, args.end)
        case "evaluate":
            return evaluate(directory, args.start, args.end)
        case "train":
            from aerosentinel.delhi.training import train

            return train(
                directory, args.validation_start, args.test_start, args.end, args.spark, args.output
            )
        case "activate":
            from aerosentinel.delhi.release import activate

            return activate(directory, args.sha256, args.operator)
        case "use-persistence":
            from aerosentinel.delhi.release import Release, record

            return record(directory, Release(model=MODEL), args.operator, {})
        case "poll":
            key = settings.openaq_api_key
            if key is None or not key.get_secret_value().strip():
                raise DelhiError("Set AEROSENTINEL_OPENAQ_API_KEY before polling OpenAQ.")
            return collect(directory, args, key.get_secret_value().strip())
        case "predict":
            from aerosentinel.delhi.serving import predict

            origin = args.origin or datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
            return predict(directory, origin)
    raise AssertionError("unknown Delhi command")
