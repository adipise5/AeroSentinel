from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import mlflow
import numpy as np
import pandas as pd
import polars as pl
from threadpoolctl import threadpool_limits

from aerosentinel.forecast.data import ML_FEATURES, eligible, load_rows, read_manifest
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.artifacts import package_digest, verify_package
from aerosentinel.governance.contracts import Challenge, Policy, Target
from aerosentinel.governance.policy import decision
from aerosentinel.lake.storage import Manifest, sha256
from aerosentinel.lake.transform import MAX_FEATURE_LOOKBACK_HOURS
from aerosentinel.lifecycle.contracts import RegisteredForecast, TrainingConfig
from aerosentinel.lifecycle.tracking import Lifecycle
from aerosentinel.lifecycle.training import verify_predictions


def bounds(manifest: Manifest):
    selection = manifest.selection
    return (
        datetime.fromisoformat(selection["start"]),
        datetime.fromisoformat(selection["end_exclusive"]),
        selection["stations"],
    )


def quarantine_rate(manifest: Manifest) -> float:
    total = manifest.quality["bronze_rows"]
    quarantined = manifest.quality["quarantine_rows"]
    if not 0 <= quarantined <= total or total == 0:
        raise RecoveryError("Snapshot has invalid quality counts.")
    return quarantined / total


def validate_window(manifest: Manifest, challenge: Challenge, training: list[Manifest]) -> None:
    window = challenge.window
    start, end, _ = bounds(manifest)
    if not start <= window.start < window.end <= end:
        raise RecoveryError("Shadow window must be contained in the evaluation manifest.")
    if any(window.start < bounds(earlier)[1] for earlier in training):
        raise RecoveryError("Shadow window overlaps a model's development or reserved test period.")
    if any(
        manifest.selection[field] != earlier.selection[field]
        for earlier in training
        for field in ("horizon_hours", "availability")
    ):
        raise RecoveryError(
            "Release and training snapshots must agree on horizon and availability."
        )
    if datetime.fromisoformat(manifest.selection["as_of"]) < window.end:
        raise RecoveryError("Release label cutoff must cover the release window.")


class RegistryBackend:
    def __init__(self, lifecycle: Lifecycle):
        self.lifecycle = lifecycle

    @contextmanager
    def _package(self, version):
        with TemporaryDirectory(prefix="aerosentinel-recovery-") as directory:
            yield Path(
                mlflow.artifacts.download_artifacts(artifact_uri=version.source, dst_path=directory)
            )

    def artifact_digest(self, version: int) -> str:
        entry = self.lifecycle.client.get_model_version(self.lifecycle.model, str(version))
        with self._package(entry) as package:
            return package_digest(package)

    def initial(self, trusted_legacy_digest: str | None) -> Target:
        entry = self.lifecycle.alias("champion")
        if entry is None:
            raise RecoveryError("Set the initial champion using lifecycle bootstrap-champion.")
        pinned = entry.tags.get("package_sha256")
        if pinned and trusted_legacy_digest and pinned != trusted_legacy_digest:
            raise RecoveryError("Supplied artifact digest disagrees with the registered digest.")
        if not (pinned or trusted_legacy_digest):
            raise RecoveryError("Legacy champion requires an operator-reviewed package digest.")
        target = Target(version=int(entry.version), package_sha256=pinned or trusted_legacy_digest)
        self.verify(target)
        return target

    @contextmanager
    def _verified(self, target: Target, *, require_pin: bool = False):
        service = self.lifecycle
        version = service.client.get_model_version(service.model, str(target.version))
        run = service.client.get_run(version.run_id)
        pinned = version.tags.get("package_sha256")
        if (
            version.tags.get("verification") != "passed"
            or run.info.status != "FINISHED"
            or run.data.tags.get("evaluation_status") != "passed"
            or (require_pin and not pinned)
            or (pinned and pinned != target.package_sha256)
        ):
            raise RecoveryError("Registry model lacks a verified run and matching package digest.")

        forecast = RegisteredForecast.model_validate(
            service.read_json(run.info.run_id, "registry.json")
        )
        config = TrainingConfig.model_validate(
            service.read_json(run.info.run_id, "configuration.json")
        )
        manifest = read_manifest(service.store, config.snapshot)
        training_manifest = service.read_json(run.info.run_id, "manifest.json")
        evaluation = service.read_json(run.info.run_id, "development-evaluation.json")
        if (
            forecast.metadata.model.name != service.model
            or forecast.metadata.model.version != target.version
            or forecast.metadata.run_id != run.info.run_id
            or forecast.metadata.dataset_version != config.snapshot
            or training_manifest != manifest.model_dump(mode="json")
            or forecast.configuration_sha256 != sha256(config.model_dump_json().encode())
            or forecast.metadata.artifact_digest != f"sha256:{evaluation['artifact_sha256']}"
            or forecast.algorithm != evaluation["algorithm"]
            or forecast.horizon_hours != manifest.selection["horizon_hours"]
            or forecast.metadata.feature_version != manifest.schemas["gold"]
            or (pinned and evaluation.get("package_sha256") != pinned)
        ):
            raise RecoveryError(
                "Model package provenance disagrees with its recorded training run."
            )
        with self._package(version) as package:
            verify_package(package, target.package_sha256)
            estimator = package / "artifacts" / f"{forecast.algorithm}.joblib"
            if sha256(estimator.read_bytes()) != evaluation["artifact_sha256"]:
                raise RecoveryError("Estimator checksum disagrees with the training run.")
            yield package, manifest, evaluation["smoke"]

    @staticmethod
    def _load(package: Path, smoke: dict):
        model = mlflow.pyfunc.load_model(str(package))
        verify_predictions(model, **smoke)
        return model

    def load_verified(self, target: Target):
        with self._verified(target) as (package, manifest, smoke):
            return self._load(package, smoke), manifest

    def verify(self, target: Target) -> None:
        self.load_verified(target)

    def quarantine_window(self, snapshot: str):
        manifest = read_manifest(self.lifecycle.store, snapshot)
        start, end, stations = bounds(manifest)
        return (
            start - timedelta(hours=MAX_FEATURE_LOOKBACK_HOURS),
            end + timedelta(hours=manifest.selection["horizon_hours"]),
            stations,
        )

    def shadow(self, active: Target, challenge: Challenge, policy: Policy) -> dict:
        service = self.lifecycle
        version = service.client.get_model_version(service.model, str(challenge.candidate))
        if not (pinned := version.tags.get("package_sha256")):
            raise RecoveryError("Challenger must have a training-time full-package digest.")
        candidate = Target(version=challenge.candidate, package_sha256=pinned)
        manifest = read_manifest(service.store, challenge.window.snapshot)
        if not set(policy.stations) <= set(bounds(manifest)[2]):
            raise RecoveryError("Shadow manifest does not cover the governed station set.")
        start, end = challenge.window.start, challenge.window.end
        cutoff = datetime.fromisoformat(manifest.selection["as_of"])
        with (
            self._verified(active) as (old, old_manifest, old_smoke),
            self._verified(candidate, require_pin=True) as (new, new_manifest, new_smoke),
            threadpool_limits(limits=1),
        ):
            validate_window(manifest, challenge, [old_manifest, new_manifest])
            source = load_rows(service.store, manifest, start, end).filter(
                pl.col("station").is_in(policy.stations), pl.col("target_time") < end
            )
            counts = dict(source.group_by("station").len().iter_rows())
            counts = {station: counts.get(station, 0) for station in policy.stations}
            evaluation = eligible(source, start, end, cutoff)
            if evaluation.is_empty():
                raise RecoveryError("Shadow window has no eligible observed labels.")
            inputs = pd.DataFrame(
                evaluation.select("station", *ML_FEATURES).to_dict(as_series=False)
            )
            inputs[list(ML_FEATURES)] = inputs[list(ML_FEATURES)].astype(float)
            champion = self._load(old, old_smoke).predict(inputs)
            model = self._load(new, new_smoke)
            predictions = model.predict(inputs)
            repeated = self._load(new, new_smoke).predict(inputs)
            reproducible = np.allclose(
                predictions, repeated, rtol=0, atol=policy.reproducibility_atol
            )
            latency = []
            for index in np.linspace(0, len(inputs) - 1, min(len(inputs), 32), dtype=int):
                row = inputs.iloc[index : index + 1]
                started = perf_counter_ns()
                model.predict(row)
                latency.append((perf_counter_ns() - started) / 1_000_000)
        return decision(
            policy,
            actual=evaluation["target_pm25"],
            champion=champion,
            challenger=predictions,
            station=evaluation["station"],
            eligible_counts=counts,
            quarantine_rate=quarantine_rate(manifest),
            latency_ms=float(np.percentile(latency, 95)),
            reproducible=reproducible,
        ) | {
            "window": challenge.window.model_dump(mode="json"),
            "label_cutoff": cutoff.isoformat(),
            "champion": active.model_dump(),
            "candidate": candidate.model_dump(),
            "latency_samples": len(latency),
        }

    def retrain(self, config: TrainingConfig, policy: Policy) -> dict:
        from dagster import DagsterInstance

        from aerosentinel.lifecycle.definitions import defs, selection_config

        manifest = read_manifest(self.lifecycle.store, config.snapshot)
        if quarantine_rate(manifest) > policy.max_quarantine_rate:
            raise RecoveryError("Retraining snapshot exceeds the quarantine-rate limit.")
        if not set(policy.stations) <= set(bounds(manifest)[2]):
            raise RecoveryError("Retraining snapshot lacks required stations.")
        job = defs.resolve_job_def("train_and_register_pm25")
        with DagsterInstance.get() as instance:
            result = job.execute_in_process(
                run_config=selection_config(config),
                resources={"lifecycle": self.lifecycle},
                instance=instance,
                raise_on_error=False,
            )
            if not result.success:
                raise RecoveryError(f"Dagster training failed. Run ID {result.run_id}.")
            return {
                "dagster_run_id": result.run_id,
                "mlflow_run_id": result.output_for_node("trained_forecast"),
                "registered": result.output_for_node("registered_candidate"),
            }

    def check_candidate(self, version: int) -> None:
        self.lifecycle.client.get_model_version(self.lifecycle.model, str(version))

    def mirror(self, target: Target) -> None:
        service = self.lifecycle
        with service.transaction_lock(f"registry:{service.model}"):
            service.client.set_registered_model_alias(
                service.model, "champion", str(target.version)
            )
