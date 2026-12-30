import argparse
import json
import platform
import sqlite3
import sys
from importlib.metadata import version
from typing import TextIO

from botocore.exceptions import BotoCoreError, ClientError
from confluent_kafka import KafkaException
from pydantic import ValidationError

from aerosentinel.config import Settings
from aerosentinel.delhi.commands import add_commands as add_delhi_commands
from aerosentinel.delhi.commands import run_command as run_delhi_command
from aerosentinel.delhi.data import DelhiError
from aerosentinel.forecast.commands import add_commands as add_forecast_commands
from aerosentinel.forecast.commands import run_command as run_forecast_command
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.commands import add_commands as add_recovery_commands
from aerosentinel.governance.commands import run_command as run_recovery_command
from aerosentinel.ingestion import IngestionError
from aerosentinel.ingestion.commands import add_commands, run_command
from aerosentinel.investigation import InvestigationError
from aerosentinel.investigation.commands import add_commands as add_investigate_commands
from aerosentinel.investigation.commands import run_command as run_investigate_command
from aerosentinel.lake.commands import add_commands as add_lake_commands
from aerosentinel.lake.commands import run_command as run_lake_command
from aerosentinel.lake.storage import LakeError
from aerosentinel.lifecycle.commands import add_commands as add_lifecycle_commands
from aerosentinel.lifecycle.commands import run_command as run_lifecycle_command
from aerosentinel.logging import configure_logging
from aerosentinel.monitoring.commands import add_commands as add_monitor_commands
from aerosentinel.monitoring.commands import run_command as run_monitor_command
from aerosentinel.observability import initialize


def main(
    argv: list[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the requested command and return its exit status."""
    parser = argparse.ArgumentParser(prog="aerosentinel", description="AeroSentinel local tooling.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Report the runtime and configured workspace.")
    add_commands(
        commands.add_parser("ingestion", help="Download or replay historical observations.")
    )
    add_delhi_commands(commands.add_parser("delhi", help="Run Delhi PM2.5 workflows."))
    add_lake_commands(commands.add_parser("lake", help="Build and verify Medallion snapshots."))
    add_forecast_commands(commands.add_parser("forecast", help="Select and evaluate PM2.5 models."))
    add_lifecycle_commands(
        commands.add_parser("lifecycle", help="Run and inspect local ML workflows.")
    )
    add_monitor_commands(
        commands.add_parser("monitor", help="Evaluate and inspect monitoring windows.")
    )
    add_investigate_commands(
        commands.add_parser("investigate", help="Run read-only incident diagnosis.")
    )
    add_recovery_commands(commands.add_parser("recover", help="Run governed model recovery."))
    args = parser.parse_args(argv)

    try:
        settings = Settings()
    except ValidationError as exc:
        logger = configure_logging(level="INFO", stream=stderr or sys.stderr)
        logger.error(
            "Invalid AeroSentinel configuration:\n%s",
            exc,
            extra={"event": f"{args.command}.invalid_config"},
        )
        return 2

    initialize(
        f"aerosentinel-ingestion-{args.ingestion_command}"
        if args.command == "ingestion"
        else f"aerosentinel-{args.command}",
        settings.log_level,
    )
    logger = configure_logging(level=settings.log_level, stream=stderr or sys.stderr)
    if args.command == "ingestion":
        try:
            report = run_command(args, settings)
        except (IngestionError, KafkaException, OSError, sqlite3.Error) as exc:
            logger.error("%s", exc, extra={"event": "ingestion.failed"})
            return 1
        print(json.dumps(report, sort_keys=True), file=stdout or sys.stdout)
        return 0

    workflows = {
        "delhi": run_delhi_command,
        "lake": run_lake_command,
        "forecast": run_forecast_command,
        "lifecycle": run_lifecycle_command,
        "monitor": run_monitor_command,
        "investigate": run_investigate_command,
        "recover": run_recovery_command,
    }
    if args.command in workflows:
        workflow_errors = (
            DelhiError,
            LakeError,
            BotoCoreError,
            ClientError,
            OSError,
            sqlite3.Error,
            ValidationError,
            InvestigationError,
            RecoveryError,
        )
        if args.command in {"lifecycle", "recover"}:
            from dagster import DagsterError
            from mlflow.exceptions import MlflowException
            from psycopg2 import Error as PostgresError
            from sqlalchemy.exc import SQLAlchemyError

            workflow_errors += (DagsterError, MlflowException, PostgresError, SQLAlchemyError)
        if args.command == "recover":
            workflow_errors += (ValueError,)
        try:
            report = workflows[args.command](args, settings)
        except workflow_errors as exc:
            logger.error("%s", exc, extra={"event": f"{args.command}.failed"})
            return 1
        print(json.dumps(report, sort_keys=True), file=stdout or sys.stdout)
        return int(args.command == "delhi" and bool(report.get("failed_stations")))

    print(
        json.dumps(
            {
                "aerosentinel": version("aerosentinel"),
                "architecture": platform.machine(),
                "platform": platform.system(),
                "python": platform.python_version(),
                "workspace_dir": str(settings.workspace_dir),
            },
            sort_keys=True,
        ),
        file=stdout or sys.stdout,
    )
    logger.debug("Doctor completed", extra={"event": "doctor.completed"})
    return 0
