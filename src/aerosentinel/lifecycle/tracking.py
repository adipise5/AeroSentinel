import json
import os
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import mlflow
import psycopg2
from mlflow import MlflowClient
from mlflow.entities import Dataset, DatasetInput, InputTag
from mlflow.exceptions import MlflowException

from aerosentinel.config import Settings
from aerosentinel.contracts import ModelMetadata, ModelRef
from aerosentinel.forecast.data import read_manifest
from aerosentinel.governance.artifacts import verify_package
from aerosentinel.lake.storage import LakeError, ObjectStore, sha256
from aerosentinel.lifecycle import training
from aerosentinel.lifecycle.contracts import RegisteredForecast, TrainingConfig
from aerosentinel.observability import operation


class Lifecycle:
    def __init__(self, settings: Settings):
        if settings.mlflow_tracking_uri is None:
            raise LakeError("Set AEROSENTINEL_MLFLOW_TRACKING_URI to the local PostgreSQL URI.")
        self.uri = settings.mlflow_tracking_uri.get_secret_value()
        if urlsplit(self.uri).scheme != "postgresql":
            raise LakeError("The lifecycle requires a postgresql:// tracking URI.")
        self.store = ObjectStore(settings.lake_endpoint, settings.lake_bucket)
        self.artifacts = ObjectStore(settings.lake_endpoint, settings.mlflow_artifact_bucket)
        self.experiment = settings.mlflow_experiment
        self.model = settings.mlflow_model
        os.environ["MLFLOW_S3_ENDPOINT_URL"] = settings.lake_endpoint
        os.environ["MLFLOW_EXPERIMENTAL_S3_SIGNATURE_VERSION"] = "unsigned"
        os.environ["MLFLOW_BOTO_CLIENT_ADDRESSING_STYLE"] = "path"
        mlflow.set_tracking_uri(self.uri)
        mlflow.set_registry_uri(self.uri)
        self.client = MlflowClient(tracking_uri=self.uri, registry_uri=self.uri)

    @contextmanager
    def transaction_lock(self, key: str):
        with (
            closing(psycopg2.connect(self.uri, connect_timeout=5)) as db,
            db,
            db.cursor() as cursor,
        ):
            cursor.execute("SET LOCAL lock_timeout = '10s'")
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"aerosentinel:{key}",)
            )
            yield

    def alias(self, alias: str):
        try:
            registered = self.client.get_registered_model(self.model)
        except MlflowException as exc:
            if exc.error_code != "RESOURCE_DOES_NOT_EXIST":
                raise
            return None
        version = registered.aliases.get(alias)
        return self.client.get_model_version(self.model, version) if version else None

    def _experiment_id(self) -> str:
        self.artifacts.initialize()
        with self.transaction_lock(f"experiment:{self.experiment}"):
            existing = self.client.get_experiment_by_name(self.experiment)
            location = f"s3://{self.artifacts.bucket}/mlflow"
            if existing:
                if existing.artifact_location.rstrip("/") != location:
                    raise LakeError("MLflow experiment points at a different artifact location.")
                return existing.experiment_id
            return self.client.create_experiment(self.experiment, artifact_location=location)

    @operation("training")
    def train(self, config: TrainingConfig, dagster_run_id: str) -> str:
        run = self.client.create_run(
            self._experiment_id(),
            tags={
                "dagster_run_id": dagster_run_id,
                "snapshot": config.snapshot,
                "lifecycle_stage": "training",
            },
        )
        run_id = run.info.run_id
        try:
            uri = f"s3://{self.store.bucket}/manifests/{config.snapshot}.json"
            dataset = Dataset("pm25-gold", config.snapshot[:32], "s3", json.dumps({"uri": uri}))
            self.client.log_inputs(
                run_id, [DatasetInput(dataset, [InputTag("mlflow.data.context", "development")])]
            )
            for key, value in config.model_dump(mode="json").items():
                self.client.log_param(run_id, key, value)
            self.client.log_param(
                run_id, "configuration_sha256", sha256(config.model_dump_json().encode())
            )
            self.client.log_dict(run_id, config.model_dump(mode="json"), "configuration.json")
            manifest = read_manifest(self.store, config.snapshot)
            self.client.log_dict(run_id, manifest.model_dump(mode="json"), "manifest.json")
            with TemporaryDirectory(prefix="aerosentinel-training-") as directory:
                output = Path(directory) / "selection"
                plan = training.train(self.store, config, output)
                for key in ("seed", "horizon_hours"):
                    self.client.log_param(run_id, key, plan[key])
                self.client.set_tag(run_id, "selected_algorithm", plan["selected"])
                self.client.log_artifacts(run_id, str(output), artifact_path="selection")
            self.client.set_tag(run_id, "lifecycle_stage", "trained")
            self.client.set_terminated(run_id, "FINISHED")
        except Exception as exc:
            self.client.set_tag(run_id, "failure_type", type(exc).__name__)
            self.client.set_tag(run_id, "lifecycle_stage", "training_failed")
            self.client.set_terminated(run_id, "FAILED")
            raise
        return run_id

    def evaluate(self, run_id: str) -> dict:
        with self.transaction_lock(f"evaluation:{run_id}"):
            return self._evaluate(run_id)

    def _evaluate(self, run_id: str) -> dict:
        run = self.client.get_run(run_id)
        if run.info.status != "FINISHED":
            raise LakeError("Development evaluation requires a successfully finished training run.")
        if run.data.tags.get("evaluation_status") == "passed":
            return self.read_json(run_id, "development-evaluation.json")
        self.client.set_tag(run_id, "evaluation_status", "running")
        try:
            with TemporaryDirectory(prefix="aerosentinel-evaluation-") as directory:
                config = TrainingConfig.model_validate(self.read_json(run_id, "configuration.json"))
                output = Path(self.client.download_artifacts(run_id, "selection", directory))
                plan = json.loads((output / "selection.json").read_text())
                evaluation = training.package_candidate(self.store, config, output, plan)
                self.client.log_artifacts(run_id, str(output / "model"), artifact_path="model")
                self.client.log_dict(run_id, evaluation, "development-evaluation.json")
                for metric in ("mae", "rmse"):
                    self.client.log_metric(
                        run_id, f"validation_{metric}", evaluation["validation"][metric]
                    )
                self.client.set_tag(run_id, "evaluation_status", "passed")
                return evaluation
        except Exception:
            self.client.set_tag(run_id, "evaluation_status", "failed")
            raise

    def read_json(self, run_id: str, path: str) -> dict:
        with TemporaryDirectory(prefix="aerosentinel-tracking-") as directory:
            file = self.client.download_artifacts(run_id, path, directory)
            return json.loads(Path(file).read_text())

    def _load_and_verify(self, run_id: str, evaluation: dict, source: str | None = None) -> None:
        with TemporaryDirectory(prefix="aerosentinel-model-") as directory:
            if source:
                package = Path(
                    mlflow.artifacts.download_artifacts(artifact_uri=source, dst_path=directory)
                )
            else:
                package = Path(self.client.download_artifacts(run_id, "model", directory))
            if expected := evaluation.get("package_sha256"):
                verify_package(package, expected)
            estimator = package / "artifacts" / f"{evaluation['algorithm']}.joblib"
            if sha256(estimator.read_bytes()) != evaluation["artifact_sha256"]:
                raise LakeError("Registered estimator checksum mismatch.")
            loaded = mlflow.pyfunc.load_model(str(package))
            training.verify_predictions(loaded, **evaluation["smoke"])

    def register(self, run_id: str) -> RegisteredForecast:
        run = self.client.get_run(run_id)
        if run.info.status != "FINISHED" or run.data.tags.get("evaluation_status") != "passed":
            raise LakeError(
                "Registration requires finished training and passed development evaluation."
            )
        evaluation = self.read_json(run_id, "development-evaluation.json")
        self._load_and_verify(run_id, evaluation)
        config_sha = run.data.params["configuration_sha256"]
        identity_key = f"{config_sha}:{evaluation['algorithm']}:{evaluation['artifact_sha256']}"
        if evaluation.get("package_sha256"):
            # Keep retries stable while giving legacy packages a new, fully pinned version.
            identity_key = f"full-package-v1:{identity_key}"
        identity = sha256(identity_key.encode())
        with self.transaction_lock(f"registry:{self.model}"):
            try:
                self.client.create_registered_model(self.model)
            except MlflowException as exc:
                if exc.error_code != "RESOURCE_ALREADY_EXISTS":
                    raise
            candidate = self._find_candidate(identity)
            if candidate is None:
                candidate = self.client.create_model_version(
                    self.model,
                    f"{run.info.artifact_uri}/model",
                    run_id,
                    tags={"candidate_identity": identity},
                )
            original = self.client.get_run(candidate.run_id)
            original_evaluation = self.read_json(candidate.run_id, "development-evaluation.json")
            if package_sha := original_evaluation.get("package_sha256"):
                self.client.set_model_version_tag(
                    self.model, candidate.version, "package_sha256", package_sha
                )
            contract = RegisteredForecast(
                metadata=ModelMetadata(
                    model=ModelRef(name=self.model, version=int(candidate.version)),
                    run_id=candidate.run_id,
                    dataset_version=original.data.params["snapshot"],
                    feature_version=self.read_json(candidate.run_id, "manifest.json")["schemas"][
                        "gold"
                    ],
                    trained_at=datetime.fromtimestamp(original.info.end_time / 1000, tz=UTC),
                    artifact_digest=f"sha256:{evaluation['artifact_sha256']}",
                    metrics={
                        name: original.data.metrics[f"validation_{name}"]
                        for name in ("mae", "rmse")
                    },
                ),
                configuration_sha256=config_sha,
                algorithm=evaluation["algorithm"],
                horizon_hours=evaluation["horizon_hours"],
                dagster_run_id=original.data.tags["dagster_run_id"],
            )
            self.client.log_dict(
                candidate.run_id, contract.model_dump(mode="json"), "registry.json"
            )
            self.client.set_model_version_tag(
                self.model, candidate.version, "verification", "passed"
            )
            current = self.alias("challenger")
            if current is None or int(current.version) < int(candidate.version):
                self.client.set_registered_model_alias(self.model, "challenger", candidate.version)
            self.client.set_tag(run_id, "registered_version", str(candidate.version))
            return contract

    def _find_candidate(self, identity: str):
        token = None
        while True:
            versions = self.client.search_model_versions(f"name = '{self.model}'", page_token=token)
            for version in versions:
                if version.tags.get("candidate_identity") == identity:
                    return version
            token = versions.token
            if not token:
                return None

    def governed_active(self) -> tuple[int, str] | None:
        with closing(psycopg2.connect(self.uri, connect_timeout=5)) as db, db.cursor() as cursor:
            cursor.execute("SELECT to_regclass('aerosentinel_recovery.deployments')")
            if cursor.fetchone()[0] is None:
                return None
            cursor.execute(
                "SELECT active FROM aerosentinel_recovery.deployments WHERE model=%s",
                (self.model,),
            )
            row = cursor.fetchone()
            if row:
                return row[0]["version"], row[0]["package_sha256"]
        return None

    def bootstrap(self, version: int) -> dict:
        with self.transaction_lock(f"registry:{self.model}"):
            if self.governed_active() is not None:
                raise LakeError("This model is governed. Use the recovery workflow.")
            current = self.alias("champion")
            if current is not None:
                if int(current.version) == version:
                    return {"champion": version}
                raise LakeError(
                    "The champion already exists. Bootstrap only initializes an empty alias."
                )
            candidate = self.client.get_model_version(self.model, str(version))
            if candidate.tags.get("verification") != "passed":
                raise LakeError("Champion bootstrap requires a verified model version.")
            evaluation = self.read_json(candidate.run_id, "development-evaluation.json")
            self._load_and_verify(candidate.run_id, evaluation, candidate.source)
            self.client.set_registered_model_alias(self.model, "champion", str(version))
        return {"champion": version}

    def inspect_alias(self, alias: str) -> dict:
        active = self.governed_active() if alias == "champion" else None
        if active:
            from aerosentinel.governance.backend import RegistryBackend
            from aerosentinel.governance.contracts import Target

            version, digest = active
            RegistryBackend(self).verify(Target(version=version, package_sha256=digest))
            entry = self.client.get_model_version(self.model, str(version))
            return {alias: self.read_json(entry.run_id, "registry.json"), "smoke": "passed"}
        version = self.alias(alias)
        if version is None:
            return {alias: None}
        evaluation = self.read_json(version.run_id, "development-evaluation.json")
        self._load_and_verify(version.run_id, evaluation, version.source)
        return {alias: self.read_json(version.run_id, "registry.json"), "smoke": "passed"}
