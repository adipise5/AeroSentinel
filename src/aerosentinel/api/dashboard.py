from collections import defaultdict
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from math import isfinite, sqrt
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Path, Query
from prometheus_client.parser import text_string_to_metric_families
from pydantic import BaseModel
from sqlalchemy.orm import Session

from aerosentinel.api.contracts import ForecastRecord, Limit, Offset, Page, Slug
from aerosentinel.api.errors import APIError
from aerosentinel.api.services import Services
from aerosentinel.api.storage import Forecast
from aerosentinel.contracts import UtcTimestamp
from aerosentinel.forecast.data import KEY, read_gold_partition
from aerosentinel.governance.contracts import Action, State
from aerosentinel.lifecycle.contracts import Digest, RegisteredForecast, TrainingConfig

OUTCOMES = {"accepted", "duplicate", "rejected"}


class PredictionVolume(BaseModel):
    predictions_24h: int
    prediction_buckets: list[int]
    start: UtcTimestamp
    generated_at: UtcTimestamp
    open_incidents: int
    critical_incidents: int
    monitor_configured: bool


class IngestionStatus(BaseModel):
    status: Literal["unconfigured", "unavailable", "observed"]
    counters: dict[str, float] | None = None
    rate_per_second: float | None = None
    sample_at: UtcTimestamp | None = None


class Pair(BaseModel):
    station: str
    target_at: UtcTimestamp
    forecast: float
    actual: float | None


class Scores(BaseModel):
    sample_count: int
    matched: int
    mae: float | None
    rmse: float | None


class Evaluation(BaseModel):
    snapshot: Digest | None
    version: int | None
    availability: str | None
    rows: list[Pair]
    total: Scores
    stations: dict[str, Scores]


class Experiment(BaseModel):
    model: RegisteredForecast
    config: TrainingConfig
    status: str


class Release(BaseModel):
    id: str
    incident: str
    action: Action
    state: State
    created_at: UtcTimestamp
    payload: dict
    result: dict | None


class Rejection(BaseModel):
    version: int
    request_id: str


class LocalIngestion:
    def __init__(self, port: int | None, host: str = "127.0.0.1"):
        self.port = port
        self.host = host
        self.lock = Lock()
        self.previous = None

    def read(self) -> IngestionStatus:
        if self.port is None:
            return IngestionStatus(status="unconfigured")
        with self.lock:
            connection = HTTPConnection(self.host, self.port, timeout=1)
            try:
                connection.request("GET", "/metrics")
                response = connection.getresponse()
                raw = response.read(131_073)
                if response.status != 200 or len(raw) > 131_072:
                    return self._unavailable()
                counters = {
                    sample.labels["outcome"]: sample.value
                    for family in text_string_to_metric_families(raw.decode())
                    for sample in family.samples
                    if sample.name == "aerosentinel_ingestion_records_total"
                    and sample.labels.get("outcome") in OUTCOMES
                    and isfinite(sample.value)
                    and sample.value >= 0
                }
            except (OSError, ValueError):
                return self._unavailable()
            finally:
                connection.close()
            if counters.keys() != OUTCOMES:
                return self._unavailable()
            now = monotonic()
            rate = None
            total = sum(counters.values())
            if self.previous:
                prior_at, prior_total = self.previous
                if now - prior_at < 1 and total >= prior_total:
                    return IngestionStatus(
                        status="observed", counters=counters, sample_at=datetime.now(UTC)
                    )
                if total >= prior_total and now - prior_at <= 60:
                    rate = (total - prior_total) / (now - prior_at)
            self.previous = (now, total)
            return IngestionStatus(
                status="observed",
                counters=counters,
                rate_per_second=rate,
                sample_at=datetime.now(UTC),
            )

    def _unavailable(self) -> IngestionStatus:
        self.previous = None
        return IngestionStatus(status="unavailable")


def scores(points: list[Pair]) -> Scores:
    errors = [p.forecast - p.actual for p in points if p.actual is not None]
    return Scores(
        sample_count=len(points),
        matched=len(errors),
        mae=sum(abs(x) for x in errors) / len(errors) if errors else None,
        rmse=sqrt(sum(x * x for x in errors) / len(errors)) if errors else None,
    )


def evaluate(data: Services, entries: list[ForecastRecord]) -> Evaluation:
    if not entries:
        return Evaluation(
            snapshot=None, version=None, availability=None, rows=[], total=scores([]), stations={}
        )
    snapshot = entries[0].snapshot
    manifest = data.feature_manifest(snapshot)
    cutoff = min(datetime.now(UTC), datetime.fromisoformat(manifest.selection["as_of"]))
    earliest = min(x.prediction.issued_at for x in entries)
    end = max(x.prediction.issued_at for x in entries) + timedelta(hours=1)
    labels = read_gold_partition(
        data.registry.lifecycle.store,
        manifest,
        "gold/labels",
        [*KEY, "target_time", "target_pm25", "target_available_at"],
        earliest,
        end,
    )
    truths = {}
    for station, origin, target, actual, available in labels.iter_rows():
        if (
            actual is not None
            and isfinite(actual)
            and available is not None
            and available <= cutoff
        ):
            key = station, origin, target
            if key in truths:
                raise APIError(503, "invalid_labels", "Evaluation label keys are not unique.")
            truths[key] = actual
    stations = defaultdict(list)
    seen = set()
    for entry in entries:
        row = entry.prediction
        key = row.entity_id, row.issued_at, row.target_at
        if key in seen:
            continue
        seen.add(key)
        stations[row.entity_id].append(
            Pair(
                station=row.entity_id,
                target_at=row.target_at,
                forecast=row.value,
                actual=truths.get(key),
            )
        )
    rows = sorted(
        (row for series in stations.values() for row in series),
        key=lambda row: (row.target_at, row.station),
    )
    return Evaluation(
        snapshot=snapshot,
        version=entries[0].prediction.model.version,
        availability=entries[0].availability,
        rows=rows,
        total=scores(rows),
        stations={station: scores(series) for station, series in sorted(stations.items())},
    )


def attach(
    router: APIRouter,
    data: Services,
    engine: sa.Engine,
    ingestion_port: int | None,
    *,
    container_network: bool = False,
) -> None:
    ingestion = LocalIngestion(ingestion_port, "consumer" if container_network else "127.0.0.1")

    @router.get("/dashboard/overview")
    def overview() -> PredictionVolume:
        now = datetime.now(UTC)
        start = now - timedelta(hours=24)
        with Session(engine) as db:
            hours = sa.cast(sa.extract("epoch", Forecast.generated_at - start) / 3600, sa.Float)
            bucket = sa.func.floor(hours)
            counts = db.execute(
                sa.select(bucket, sa.func.count())
                .where(
                    Forecast.model == data.model,
                    Forecast.generated_at >= start,
                    Forecast.generated_at < now,
                )
                .group_by(bucket)
            ).all()
        values = [0] * 24
        for hour, count in counts:
            values[int(hour)] = count
        with data.monitoring() as source:
            active, critical = (
                (0, 0)
                if source is None
                else source.execute(
                    """SELECT COUNT(*), SUM(CASE WHEN severity='critical' THEN 1 ELSE 0 END)
                   FROM incidents WHERE state IN ('open','acknowledged')"""
                ).fetchone()
            )
        return PredictionVolume(
            predictions_24h=sum(values),
            prediction_buckets=values,
            start=start,
            generated_at=now,
            open_incidents=active,
            critical_incidents=critical or 0,
            monitor_configured=source is not None,
        )

    @router.get("/dashboard/ingestion")
    def ingestion_status() -> IngestionStatus:
        return ingestion.read()

    @router.get("/dashboard/model-health")
    def health(
        station: Slug | None = None,
        version: Annotated[int | None, Query(gt=0)] = None,
        limit: Limit = 100,
    ) -> Evaluation:
        query = sa.select(Forecast.record).where(Forecast.model == data.model)
        if station:
            query = query.where(Forecast.station == station)
        if version:
            query = query.where(Forecast.version == version)
        query = query.order_by(Forecast.generated_at.desc(), Forecast.id.desc())
        with Session(engine) as db:
            first = db.scalar(query.limit(1))
            entries = (
                []
                if first is None
                else db.scalars(
                    query.where(
                        Forecast.version == first["prediction"]["model"]["version"],
                        Forecast.record["snapshot"].astext == first["snapshot"],
                    ).limit(limit)
                ).all()
            )
        return evaluate(data, [ForecastRecord.model_validate(entry) for entry in entries])

    @router.get("/models/{version}/experiment")
    def experiment(version: Annotated[int, Path(gt=0)]) -> Experiment:
        from mlflow.exceptions import MlflowException

        service = data.registry.lifecycle
        try:
            entry = service.client.get_model_version(data.model, str(version))
        except MlflowException as exc:
            if exc.error_code == "RESOURCE_DOES_NOT_EXIST":
                raise APIError(404, "version_missing", "Model version does not exist.") from exc
            raise
        if entry.tags.get("verification") != "passed":
            raise APIError(404, "experiment_unavailable", "Verified experiment metadata is absent.")
        return Experiment(
            model=RegisteredForecast.model_validate(
                service.read_json(entry.run_id, "registry.json")
            ),
            config=TrainingConfig.model_validate(
                service.read_json(entry.run_id, "configuration.json")
            ),
            status=service.client.get_run(entry.run_id).info.status,
        )

    @router.get("/dashboard/releases")
    def releases(
        action: Action | None = None,
        incident: Slug | None = None,
        limit: Limit = 25,
        offset: Offset = 0,
    ) -> Page[Release]:
        entries = data.recovery().read_requests(action, incident, limit + 1, offset)
        return Page(
            items=[Release.model_validate(x) for x in entries[:limit]],
            limit=limit,
            offset=offset,
            next_offset=offset + limit if len(entries) > limit else None,
        )

    @router.get("/dashboard/rejected-versions")
    def rejected(limit: Limit = 25) -> list[Rejection]:
        return [Rejection.model_validate(row) for row in data.recovery().rejected_versions(limit)]
