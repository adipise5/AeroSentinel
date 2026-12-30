import json
import os
from pathlib import Path

from dagster import (
    AssetExecutionContext,
    AssetSelection,
    AssetSpec,
    Backoff,
    Config,
    DefaultScheduleStatus,
    Definitions,
    RetryPolicy,
    RunRequest,
    ScheduleEvaluationContext,
    SkipReason,
    asset,
    define_asset_job,
    in_process_executor,
    job,
    op,
    resource,
    schedule,
)

from aerosentinel.config import Settings
from aerosentinel.forecast.data import read_manifest
from aerosentinel.lake.storage import sha256, verify_snapshot
from aerosentinel.lifecycle.contracts import TrainingConfig
from aerosentinel.lifecycle.tracking import Lifecycle


class SnapshotConfig(Config):
    snapshot: str
    train_until: str
    validation_until: str
    trials: int = 6


class EvaluationConfig(Config):
    run_id: str


@resource
def lifecycle():
    return Lifecycle(Settings())


bronze = AssetSpec("bronze_events")
silver = AssetSpec("silver_observations", deps=[bronze])
gold_features = AssetSpec("gold_features", deps=[silver])
gold_labels = AssetSpec("gold_labels", deps=[silver])


@asset(
    deps=[gold_features, gold_labels],
    required_resource_keys={"lifecycle"},
    retry_policy=RetryPolicy(max_retries=2, delay=1, backoff=Backoff.EXPONENTIAL),
)
def verified_gold_manifest(context: AssetExecutionContext, config: SnapshotConfig) -> dict:
    specification = TrainingConfig.model_validate(config.model_dump())
    service = context.resources.lifecycle
    manifest = read_manifest(service.store, specification.snapshot)
    verified = verify_snapshot(service.store, specification.snapshot)
    context.add_output_metadata(
        {
            "snapshot": specification.snapshot,
            "parquet_files": verified["files"],
            "feature_schema": manifest.schemas["gold"],
        }
    )
    return specification.model_dump(mode="json")


@asset(required_resource_keys={"lifecycle"})
def trained_forecast(context: AssetExecutionContext, verified_gold_manifest: dict) -> str:
    service = context.resources.lifecycle
    config = TrainingConfig.model_validate(verified_gold_manifest)
    run_id = service.train(config, context.run_id)
    context.add_output_metadata({"mlflow_run": run_id, "snapshot": config.snapshot})
    return run_id


@asset(required_resource_keys={"lifecycle"})
def development_evaluation(context: AssetExecutionContext, trained_forecast: str) -> str:
    evaluation = context.resources.lifecycle.evaluate(trained_forecast)
    context.add_output_metadata(
        {
            "mlflow_run": trained_forecast,
            "validation_mae": evaluation["validation"]["mae"],
            "validation_rmse": evaluation["validation"]["rmse"],
        }
    )
    return trained_forecast


@asset(
    required_resource_keys={"lifecycle"},
    retry_policy=RetryPolicy(max_retries=2, delay=1, backoff=Backoff.EXPONENTIAL),
)
def registered_candidate(context: AssetExecutionContext, development_evaluation: str) -> dict:
    result = context.resources.lifecycle.register(development_evaluation)
    context.add_output_metadata(
        {
            "model_version": result.metadata.model.version,
            "source_run": result.metadata.run_id,
        }
    )
    return result.model_dump(mode="json")


train_job = define_asset_job(
    "train_and_register_pm25",
    selection=AssetSelection.assets(
        verified_gold_manifest, trained_forecast, development_evaluation, registered_candidate
    ),
    executor_def=in_process_executor,
)


@op(required_resource_keys={"lifecycle"})
def evaluate_tracked_run(context, config: EvaluationConfig) -> dict:
    return context.resources.lifecycle.evaluate(config.run_id)


@job(executor_def=in_process_executor, resource_defs={"lifecycle": lifecycle})
def evaluate_pm25():
    evaluate_tracked_run()


def selection_config(config: TrainingConfig) -> dict:
    return {
        "ops": {
            "verified_gold_manifest": {
                "config": config.model_dump(mode="json", exclude={"schema_version"})
            }
        }
    }


@schedule(
    job=train_job,
    cron_schedule="0 3 * * 1",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.STOPPED,
)
def weekly_pm25(context: ScheduleEvaluationContext):
    path = os.environ.get("AEROSENTINEL_TRAINING_CONFIG")
    if not path:
        return SkipReason("Set AEROSENTINEL_TRAINING_CONFIG to a training JSON file.")
    config = TrainingConfig.model_validate(json.loads(Path(path).read_text()))
    digest = sha256(config.model_dump_json().encode())
    tick = context.scheduled_execution_time
    return RunRequest(
        run_key=f"{tick.isoformat() if tick else 'manual'}:{digest}",
        run_config=selection_config(config),
        tags={"configuration_sha256": digest},
    )


defs = Definitions(
    assets=[
        bronze,
        silver,
        gold_features,
        gold_labels,
        verified_gold_manifest,
        trained_forecast,
        development_evaluation,
        registered_candidate,
    ],
    jobs=[train_job, evaluate_pm25],
    schedules=[weekly_pm25],
    resources={"lifecycle": lifecycle},
)
