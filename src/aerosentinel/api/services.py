import math
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from uuid import uuid4

import pandas as pd
import polars as pl
from botocore.exceptions import ClientError

from aerosentinel.api.contracts import (
    Champion,
    DataQualityReport,
    Evidence,
    ForecastInput,
    ForecastRecord,
    RegistryPage,
    RegistryVersion,
)
from aerosentinel.api.errors import APIError
from aerosentinel.api.settings import APISettings
from aerosentinel.config import Settings
from aerosentinel.contracts import ModelRef, Prediction
from aerosentinel.forecast.data import KEY, ML_FEATURES, read_gold_partition, read_manifest
from aerosentinel.governance.backend import RegistryBackend, bounds
from aerosentinel.governance.engine import Engine
from aerosentinel.governance.policy import incident_at
from aerosentinel.lake.transform import MAX_FEATURE_LOOKBACK_HOURS
from aerosentinel.lifecycle.tracking import Lifecycle
from aerosentinel.monitoring.store import read_evidence
from aerosentinel.observability import operation

QUALITY_RULES = {"schema", "missing", "data_quality", "freshness", "label_coverage"}


class Services:
    def __init__(self, settings: Settings, api: APISettings):
        self.model = settings.mlflow_model
        self.monitor_path = api.monitor_database or (
            settings.workspace_dir / "monitoring" / "history.sqlite"
        )
        self.settings = settings
        self._service_lock = Lock()
        self._model_lock = Lock()
        self._registry = None
        self._cached = None

    @property
    def registry(self) -> RegistryBackend:
        with self._service_lock:
            if self._registry is None:
                self._registry = RegistryBackend(Lifecycle(self.settings))
            return self._registry

    def recovery(self) -> Engine:
        backend = self.registry
        return Engine(
            backend.lifecycle.uri,
            self.model,
            backend,
            lambda incident: incident_at(self.monitor_path, incident),
        )

    def champion(self) -> Champion:
        return Champion.model_validate(self.recovery().active())

    def _active(self):
        pointer = self.champion()
        # One verified model cached per process. Each request pins a committed version and digest.
        with self._model_lock:
            if self._cached is None or self._cached[0] != pointer.active:
                self._cached = (pointer.active, *self.registry.load_verified(pointer.active))
            _, predictor, training_manifest = self._cached
        return pointer, predictor, training_manifest

    def check_ready(self) -> None:
        self._active()
        store = self.registry.lifecycle.store
        store.client.head_bucket(Bucket=store.bucket)

    @operation("prediction")
    def forecast(self, body: ForecastInput) -> ForecastRecord:
        pointer, predictor, trained = self._active()
        _, training_end, stations = bounds(trained)
        if body.station not in stations or body.origin < training_end:
            raise APIError(
                422,
                "unsupported_origin",
                "Use a trained station and an origin after the development snapshot.",
            )
        if self.recovery().quarantined(
            body.origin - timedelta(hours=MAX_FEATURE_LOOKBACK_HOURS),
            body.origin + timedelta(microseconds=1),
            [body.station],
        ):
            raise APIError(409, "quarantined_features", "Forecast input overlaps a quarantine.")
        store = self.registry.lifecycle.store
        manifest = self.feature_manifest(body.snapshot)
        start, end, available = bounds(manifest)
        horizon = trained.selection["horizon_hours"]
        if (
            manifest.selection["horizon_hours"] != horizon
            or manifest.selection["availability"] != trained.selection["availability"]
        ):
            raise APIError(422, "incompatible_snapshot", "Feature horizon or availability differs.")
        if not start <= body.origin < end or body.station not in available:
            raise APIError(404, "feature_not_found", "Requested feature row does not exist.")
        frame = read_gold_partition(
            store,
            manifest,
            "gold/features",
            [*KEY, *ML_FEATURES],
            body.origin,
            body.origin + timedelta(hours=1),
        ).filter(pl.col("station") == body.station)
        if frame.height != 1:
            raise APIError(409, "invalid_feature_row", "Expected exactly one feature row.")
        inputs = pd.DataFrame(frame.select("station", *ML_FEATURES).to_dict(as_series=False))
        inputs[list(ML_FEATURES)] = inputs[list(ML_FEATURES)].astype(float)
        value = float(predictor.predict(inputs)[0])
        if not math.isfinite(value) or value < 0:
            raise APIError(503, "forecast_unavailable", "Model cannot forecast from this row.")
        return ForecastRecord(
            prediction=Prediction(
                prediction_id=str(uuid4()),
                entity_id=body.station,
                target="pm25",
                issued_at=body.origin,
                target_at=body.origin + timedelta(hours=horizon),
                value=value,
                model=ModelRef(name=self.model, version=pointer.active.version),
            ),
            generation=pointer.generation,
            snapshot=body.snapshot,
            model_package_sha256=pointer.active.package_sha256,
            generated_at=datetime.now(UTC),
            availability=manifest.selection["availability"],
        )

    def feature_manifest(self, snapshot: str):
        try:
            return read_manifest(self.registry.lifecycle.store, snapshot)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in {"NoSuchKey", "404", "NotFound"}:
                raise APIError(
                    404, "snapshot_not_found", "Feature snapshot does not exist."
                ) from exc
            raise

    def data_quality(self, snapshot: str) -> DataQualityReport:
        manifest = self.feature_manifest(snapshot)
        return DataQualityReport.model_validate(manifest.quality | {"snapshot": snapshot})

    def versions(self, limit: int, cursor: str | None, version: int | None) -> RegistryPage:
        client = self.registry.lifecycle.client
        condition = f"name = '{self.model}'"
        # Registry search supports name filters. A concrete version has a direct lookup.
        if version is not None:
            from mlflow.exceptions import MlflowException

            try:
                records = [client.get_model_version(self.model, str(version))]
            except MlflowException as exc:
                if exc.error_code != "RESOURCE_DOES_NOT_EXIST":
                    raise
                records = []
        else:
            records = client.search_model_versions(
                condition, max_results=limit, order_by=["version_number DESC"], page_token=cursor
            )
        return RegistryPage(
            items=[
                RegistryVersion(
                    model=ModelRef(name=self.model, version=int(item.version)),
                    status=item.status,
                    created_at=datetime.fromtimestamp(item.creation_timestamp / 1000, UTC),
                    verified=item.tags.get("verification") == "passed",
                    package_sha256=item.tags.get("package_sha256"),
                )
                for item in records
            ],
            next_cursor=getattr(records, "token", None),
        )

    @contextmanager
    def monitoring(self) -> Iterator[sqlite3.Connection | None]:
        if not Path(self.monitor_path).is_file():
            yield None
            return
        uri = self.monitor_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            yield db

    @staticmethod
    def evidence(db: sqlite3.Connection, evidence_id: str) -> Evidence:
        return Evidence.model_validate(
            read_evidence(db, evidence_id) | {"evidence_id": evidence_id}
        )
