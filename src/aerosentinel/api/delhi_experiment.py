from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Literal

import polars as pl
from pydantic import BaseModel

from aerosentinel.api.errors import APIError
from aerosentinel.delhi.data import STATIONS

ModelName = Literal[
    "persistence",
    "seasonal_naive",
    "autoregressive_ridge",
    "hist_gradient_boosting",
    "spark_autoregressive_ridge",
]


class ErrorScore(BaseModel):
    n: int
    mae: float | None
    rmse: float | None


class Evaluation(BaseModel):
    overall: ErrorScore
    stations: dict[str, ErrorScore]
    at_least_150: ErrorScore


class TrainingReport(BaseModel):
    selected_on_validation: ModelName
    validation: dict[ModelName, Evaluation]
    test: dict[ModelName, Evaluation]
    test_start_utc: datetime
    test_end_utc_exclusive: datetime
    reporting_delay_minutes: int
    predictions: str
    predictions_sha256: str


class ComparisonPoint(BaseModel):
    target_at: datetime
    actual: float
    forecast: float
    reference: float


class StationOption(BaseModel):
    location: int
    name: str


class TrainingView(BaseModel):
    selected: ModelName
    station: int
    stations: list[StationOption]
    test_start: datetime
    test_end: datetime
    reporting_delay_minutes: int
    validation: dict[ModelName, ErrorScore]
    test: dict[ModelName, ErrorScore]
    station_test: dict[ModelName, ErrorScore]
    series: list[ComparisonPoint]


def comparison(directory: Path, station: int) -> TrainingView | None:
    name = next((item.name for item in STATIONS if item.location == station), None)
    if name is None:
        raise APIError(404, "station_missing", "This station is not in the Delhi network.")
    manifest = directory / "training.json"
    if not manifest.is_file():
        return None
    try:
        report = TrainingReport.model_validate_json(manifest.read_bytes())
        digest = report.predictions_sha256
        if (
            report.predictions != f"training-test-{digest}.parquet"
            or len(bytes.fromhex(digest)) != 32
        ):
            raise ValueError("Invalid predictions digest.")
        payload = (directory / report.predictions).read_bytes()
        if sha256(payload).hexdigest() != digest:
            raise ValueError("Invalid predictions checksum.")
        frame = pl.read_parquet(BytesIO(payload)).filter(pl.col("station") == station)
        points = (
            frame.filter(
                pl.col("target_hour_end") >= pl.col("target_hour_end").max() - pl.duration(hours=48)
            )
            .sort("target_hour_end")
            .select(
                pl.col("target_hour_end").alias("target_at"),
                "actual",
                pl.col(report.selected_on_validation).alias("forecast"),
                pl.col("persistence").alias("reference"),
            )
            .to_dicts()
        )
        return TrainingView(
            selected=report.selected_on_validation,
            station=station,
            stations=[StationOption(location=item.location, name=item.name) for item in STATIONS],
            test_start=report.test_start_utc,
            test_end=report.test_end_utc_exclusive,
            reporting_delay_minutes=report.reporting_delay_minutes,
            validation={model: scores.overall for model, scores in report.validation.items()},
            test={model: scores.overall for model, scores in report.test.items()},
            station_test={model: scores.stations[name] for model, scores in report.test.items()},
            series=[ComparisonPoint.model_validate(row) for row in points],
        )
    except (OSError, KeyError, ValueError, pl.exceptions.PolarsError):
        raise APIError(
            503, "delhi_experiment_unavailable", "Delhi training data could not be verified."
        ) from None
