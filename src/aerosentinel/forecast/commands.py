import argparse
from pathlib import Path

from aerosentinel.config import Settings
from aerosentinel.lake.commands import _utc_hour
from aerosentinel.lake.storage import LakeError, ObjectStore


def add_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="forecast_command", required=True)
    selection = commands.add_parser(
        "select", help="Tune and choose a model using development data."
    )
    selection.add_argument("snapshot")
    selection.add_argument("--train-until", type=_utc_hour, required=True)
    selection.add_argument("--validation-until", type=_utc_hour, required=True)
    selection.add_argument("--trials", type=int, default=6)
    selection.add_argument("--out", type=Path, required=True)
    test = commands.add_parser("evaluate", help="Score frozen models on the held-out test period.")
    test.add_argument("run", type=Path)


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    from aerosentinel.forecast.experiment import evaluate, select

    store = ObjectStore(settings.lake_endpoint, settings.lake_bucket)
    if args.forecast_command == "evaluate":
        return evaluate(store, args.run)
    if not 1 <= args.trials <= 12:
        raise LakeError("Use 1–12 trials per tree model.")
    return select(
        store, args.snapshot, args.train_until, args.validation_until, args.trials, args.out
    )
