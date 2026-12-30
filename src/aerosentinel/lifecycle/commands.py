import argparse
from pathlib import Path

from aerosentinel.config import Settings
from aerosentinel.lake.storage import LakeError
from aerosentinel.lifecycle.contracts import TrainingConfig


def add_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="lifecycle_command", required=True)
    train = commands.add_parser(
        "train", help="Run the Dagster developmental training and registry job."
    )
    train.add_argument("configuration", type=Path)
    evaluate = commands.add_parser(
        "evaluate", help="Run development checks for an existing MLflow run."
    )
    evaluate.add_argument("run_id")
    bootstrap = commands.add_parser(
        "bootstrap-champion", help="Initialize an empty champion alias."
    )
    bootstrap.add_argument("version", type=int)
    load = commands.add_parser("load", help="Load and verify the model at an alias.")
    load.add_argument("alias", choices=("champion", "challenger"))
    status = commands.add_parser("status", help="Show the status of an MLflow training run.")
    status.add_argument("run_id")


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    from dagster import DagsterInstance

    from aerosentinel.lifecycle.definitions import defs, selection_config
    from aerosentinel.lifecycle.tracking import Lifecycle

    if args.lifecycle_command in {"train", "evaluate"}:
        if args.lifecycle_command == "train":
            name = "train_and_register_pm25"
            config = selection_config(
                TrainingConfig.model_validate_json(args.configuration.read_bytes())
            )
        else:
            name = "evaluate_pm25"
            config = {"ops": {"evaluate_tracked_run": {"config": {"run_id": args.run_id}}}}
        with DagsterInstance.get() as instance:
            result = defs.resolve_job_def(name).execute_in_process(
                run_config=config, instance=instance, raise_on_error=False
            )
            if not result.success:
                raise LakeError(f"Dagster job failed. Inspect run {result.run_id}.")
            node = (
                "registered_candidate"
                if args.lifecycle_command == "train"
                else "evaluate_tracked_run"
            )
            return {"dagster_run": result.run_id, "result": result.output_for_node(node)}

    service = Lifecycle(settings)
    if args.lifecycle_command == "bootstrap-champion":
        return service.bootstrap(args.version)
    if args.lifecycle_command == "load":
        return service.inspect_alias(args.alias)
    run = service.client.get_run(args.run_id)
    return {"run_id": run.info.run_id, "status": run.info.status, "tags": run.data.tags}
