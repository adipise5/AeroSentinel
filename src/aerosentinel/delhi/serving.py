import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from math import isfinite
from pathlib import Path
from typing import Literal, NamedTuple

import polars as pl

from aerosentinel.delhi.baseline import (
    ARCHIVE_DELAY_MINUTES,
    MAX_INPUT_AGE_HOURS,
    MODEL,
    hourly,
    live_inputs,
    recent_station_hours,
)
from aerosentinel.delhi.data import STATIONS, DelhiError
from aerosentinel.delhi.release import BOOSTED_MODEL, current, read_estimator
from aerosentinel.delhi.training import FEATURES, LAGS, feature_rows

LOG = logging.getLogger(__name__)
Fallback = Literal["release_unavailable", "missing_model_inputs", "model_unavailable"]


@dataclass(frozen=True)
class Forecast:
    feature_hour_end: datetime
    pm25: float
    model: str = MODEL
    artifact_sha256: str | None = None
    fallback_reason: Fallback | None = None


class ForecastBatch(NamedTuple):
    configured_model: str
    stations: dict[int, Forecast]


def live_forecasts(directory: Path, origin: datetime) -> ForecastBatch:
    lookback = timedelta(hours=MAX_INPUT_AGE_HOURS + max(LAGS) + 1)
    hours = hourly(live_inputs(directory, origin, lookback))
    latest = recent_station_hours(hours, origin)
    baseline = {
        station: Forecast(feature_hour_end=row["hour_end"], pm25=row["pm25"])
        for station, row in latest.items()
    }
    try:
        release = current(directory)
    except Exception as exc:
        LOG.warning("Delhi release ledger unreadable: %s", type(exc).__name__)
        return ForecastBatch(
            MODEL,
            {
                station: replace(row, fallback_reason="release_unavailable")
                for station, row in baseline.items()
            },
        )
    if release.model == MODEL or not baseline:
        return ForecastBatch(release.model, baseline)

    assumed_delay = timedelta(minutes=ARCHIVE_DELAY_MINUTES)
    eligible = recent_station_hours(hours, origin, assumed_delay)
    estimates = {
        station: replace(row, fallback_reason="missing_model_inputs")
        for station, row in baseline.items()
    }
    if not eligible:
        return ForecastBatch(release.model, estimates)

    try:
        rows = pl.DataFrame(
            [
                {
                    "station": station,
                    "origin": origin,
                    "target_hour_end": origin + timedelta(hours=1),
                    "feature_hour_end": row["hour_end"],
                    "prediction": row["pm25"],
                }
                for station, row in eligible.items()
            ]
        ).with_columns(
            pl.col("origin", "target_hour_end", "feature_hour_end").dt.convert_time_zone("UTC")
        )
        features = feature_rows(hours, rows)
        estimator = read_estimator(directory, release)
        predictions = estimator.predict(features.select(FEATURES).to_numpy())
        if len(predictions) != features.height:
            raise DelhiError("Unexpected number of model forecasts.")
    except Exception as exc:
        LOG.warning("Delhi gradient boosting unavailable: %s", type(exc).__name__)
        return ForecastBatch(
            release.model,
            {
                station: replace(row, fallback_reason="model_unavailable")
                for station, row in baseline.items()
            },
        )
    for (station, hour_end, persistence), residual in zip(
        features.select("station", "feature_hour_end", "prediction").iter_rows(),
        predictions,
        strict=True,
    ):
        predicted = persistence + float(residual)
        estimates[station] = (
            Forecast(hour_end, max(predicted, 0), BOOSTED_MODEL, release.artifact_sha256)
            if isfinite(predicted)
            else replace(baseline[station], fallback_reason="model_unavailable")
        )
    return ForecastBatch(release.model, estimates)


def predict(directory: Path, origin: datetime) -> dict:
    if not (directory / "live.sqlite").is_file():
        raise DelhiError("Run Delhi polling before issuing a live forecast.")
    batch = live_forecasts(directory, origin)
    stations = []
    for station in STATIONS:
        row = batch.stations.get(station.location)
        data = {"station": station.location, "name": station.name}
        if row is None:
            data.update(forecast=None, status="insufficient_recent_observations")
        else:
            data.update(
                forecast=row.pm25,
                feature_hour_end_utc=row.feature_hour_end.isoformat(),
                model=row.model,
                artifact_sha256=row.artifact_sha256,
                fallback_reason=row.fallback_reason,
            )
        stations.append(data)
    return {
        "model": batch.configured_model,
        "origin_utc": origin.isoformat(),
        "target_hour_end_utc": (origin + timedelta(hours=1)).isoformat(),
        "unit": "µg/m³",
        "stations": stations,
    }
