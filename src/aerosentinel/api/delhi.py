import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from sqlite3 import Error as SQLiteError
from typing import Literal

import polars as pl
from fastapi import APIRouter
from pydantic import BaseModel

from aerosentinel.api.delhi_experiment import TrainingView, comparison
from aerosentinel.api.errors import APIError
from aerosentinel.delhi import scoring
from aerosentinel.delhi.baseline import (
    MODEL,
    archive_predictions,
    hourly,
    live_inputs,
    read_archive,
)
from aerosentinel.delhi.data import SCHEMA, STATIONS, DelhiError
from aerosentinel.delhi.release import current
from aerosentinel.delhi.serving import Fallback

WINDOW = timedelta(hours=24)


class Reading(BaseModel):
    measured_at: datetime
    pm25: float


class DelhiForecast(BaseModel):
    origin: datetime
    issued_at: datetime | None = None
    target_at: datetime
    feature_hour_end: datetime
    pm25: float
    model: str = MODEL
    artifact_sha256: str | None = None
    fallback_reason: Fallback | None = None


class StationView(BaseModel):
    location: int
    name: str
    latest: Reading | None
    forecast: DelhiForecast | None


class SeriesPoint(BaseModel):
    target_at: datetime
    actual: float | None
    forecast: float | None


class Score(BaseModel):
    scored: int
    usable_labels: int
    mae: float | None
    rmse: float | None


class StationScore(Score):
    station: int
    name: str


class Benchmark(BaseModel):
    model: str
    simulated_archive_delay_minutes: int
    target_start_utc: datetime
    target_end_utc_exclusive: datetime
    archive_sha256: str
    overall: Score
    stations: list[StationScore]


class PollStatus(BaseModel):
    end_utc_exclusive: datetime
    failed_stations: int


class LiveModelScore(BaseModel):
    model: str
    artifact_sha256: str | None
    issued: int
    scored: int
    mae: float | None
    rmse: float | None


class LiveAccuracy(BaseModel):
    window_days: int = scoring.WINDOW.days
    minimum_pairs: int = scoring.MIN_PAIRS
    label_delay_hours: int = int(scoring.LABEL_DELAY.total_seconds() / 3600)
    models: list[LiveModelScore]


class DelhiDashboard(BaseModel):
    mode: Literal["live", "archive"]
    model: str = MODEL
    station: int
    stations: list[StationView]
    series: list[SeriesPoint]
    readings: list[Reading]
    benchmark: Benchmark | None = None
    collection: PollStatus | None = None
    archive_observations: int | None = None
    live_accuracy: LiveAccuracy | None = None


def archive_view(directory: Path) -> tuple[pl.DataFrame, list[dict], Benchmark | None, int | None]:
    if not (directory / "backfill.json").is_file():
        return pl.DataFrame(schema=SCHEMA), [], None, None
    snapshot = read_archive(directory)
    start = snapshot.end - WINDOW
    frame = snapshot.data.filter(pl.col("measured_at") > start)
    points = archive_predictions(hourly(snapshot.data), start, snapshot.end).to_dicts()
    report = directory / "baseline.json"
    benchmark = None
    if report.is_file():
        document = json.loads(report.read_bytes())
        if document.get("manifest_sha256") == snapshot.manifest_digest:
            benchmark = Benchmark.model_validate(document)
    return frame, points, benchmark, snapshot.data.height


def view(
    directory: Path, station: int, source: Literal["auto", "live", "archive"], now: datetime
) -> DelhiDashboard:
    origin = now.replace(minute=0, second=0, microsecond=0)
    collection = directory / "last-poll.json"
    poll = (
        PollStatus.model_validate_json(collection.read_bytes())
        if collection.is_file() and source != "archive"
        else None
    )
    live = (
        live_inputs(directory, now, WINDOW) if source != "archive" else pl.DataFrame(schema=SCHEMA)
    )
    use_live = source == "live" or (
        source == "auto"
        and (poll is not None or not live.is_empty() or (directory / scoring.LEDGER).is_file())
    )
    benchmark = archive_count = None
    active = MODEL
    live_accuracy = None
    if use_live:
        frame = live
        points = [
            {"station": station_id, "target_hour_end": end, "actual": value, "prediction": None}
            for station_id, end, value in hourly(frame)
            .select("station", "hour_end", "pm25")
            .filter(pl.col("hour_end") <= origin)
            .iter_rows()
        ]
        try:
            active = current(directory).model
        except (SQLiteError, OSError, ValueError):
            active = MODEL
        records = scoring.recent(directory, now)
        live_accuracy = LiveAccuracy(models=scoring.metrics(records))
        target = origin + timedelta(hours=1)
        forecasts = {
            row["station"]: DelhiForecast(
                origin=scoring.as_utc(row["origin"]),
                issued_at=scoring.as_utc(row["issued_at"]),
                target_at=target,
                feature_hour_end=scoring.as_utc(row["feature_hour_end"]),
                pm25=row["pm25"],
                model=row["model"],
                artifact_sha256=row["artifact_sha256"],
                fallback_reason=row["fallback_reason"],
            )
            for row in records
            if row["target_at"] == scoring.epoch(target)
        }
        observed = {(row["station"], row["target_hour_end"]): row for row in points}
        for row in records:
            target_at = scoring.as_utc(row["target_at"])
            if target_at < now - WINDOW:
                continue
            key = (row["station"], target_at)
            prior = observed.get(key, {})
            observed[key] = {
                "station": row["station"],
                "target_hour_end": target_at,
                "prediction": row["pm25"],
                "actual": row["actual"] if row["actual"] is not None else prior.get("actual"),
            }
        points = list(observed.values())
    else:
        frame, points, benchmark, archive_count = archive_view(directory)
        forecasts = {}
        for row in points:
            if row["prediction"] is not None:
                forecasts[row["station"]] = DelhiForecast(
                    origin=row["origin"],
                    target_at=row["target_hour_end"],
                    feature_hour_end=row["feature_hour_end"],
                    pm25=row["prediction"],
                )

    latest = {
        row["station"]: Reading.model_validate(row)
        for row in frame.sort("measured_at").group_by("station").last().to_dicts()
    }
    series = [
        SeriesPoint(
            target_at=row["target_hour_end"], actual=row["actual"], forecast=row["prediction"]
        )
        for row in points
        if row["station"] == station
    ]
    readings = frame.filter(pl.col("station") == station).sort("measured_at", descending=True)
    return DelhiDashboard(
        mode="live" if use_live else "archive",
        model=active,
        station=station,
        stations=[
            StationView(
                location=item.location,
                name=item.name,
                latest=latest.get(item.location),
                forecast=forecasts.get(item.location),
            )
            for item in STATIONS
        ],
        series=sorted(series, key=lambda point: point.target_at),
        readings=[Reading.model_validate(row) for row in readings.head(24).to_dicts()],
        benchmark=benchmark,
        collection=poll if use_live else None,
        archive_observations=archive_count,
        live_accuracy=live_accuracy,
    )


def attach(router: APIRouter, directory: Path) -> None:
    @router.get("/delhi/training")
    def training(station: int = STATIONS[0].location) -> TrainingView | None:
        return comparison(directory / "training", station)

    @router.get("/delhi/dashboard")
    def dashboard(
        station: int = STATIONS[0].location,
        source: Literal["auto", "live", "archive"] = "auto",
    ) -> DelhiDashboard:
        if not any(item.location == station for item in STATIONS):
            raise APIError(404, "station_missing", "This station is not in the Delhi network.")
        try:
            return view(directory, station, source, datetime.now(UTC))
        except (DelhiError, ValueError, pl.exceptions.PolarsError):
            raise APIError(
                503, "delhi_data_unavailable", "Delhi data could not be verified."
            ) from None
