import json
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from sqlite3 import connect
from typing import NamedTuple

import polars as pl

from aerosentinel.delhi.data import SCHEMA, STATIONS, DelhiError, timestamp, write_json

MIN_QUARTERS = 3
ARCHIVE_DELAY_MINUTES = 120
MAX_INPUT_AGE_HOURS = 6
MODEL = "delhi-openaq-persistence-v1"


class Archive(NamedTuple):
    data: pl.DataFrame
    start: datetime
    end: datetime
    digest: str
    manifest_digest: str


def hourly(frame: pl.DataFrame) -> pl.DataFrame:
    # A measurement labeled HH:00 belongs to the quarter ending at HH:00.
    quarters = (
        frame.with_columns(
            (
                (pl.col("measured_at") - pl.duration(microseconds=1)).dt.truncate("15m")
                + pl.duration(minutes=15)
            ).alias("quarter_end")
        )
        .group_by("station", "quarter_end")
        .agg(pl.col("pm25").mean())
        .sort("station", "quarter_end")
    )
    return (
        quarters.with_columns(
            (
                (pl.col("quarter_end") - pl.duration(microseconds=1)).dt.truncate("1h")
                + pl.duration(hours=1)
            ).alias("hour_end")
        )
        .group_by("station", "hour_end")
        .agg(pl.col("pm25").mean(), pl.len().alias("quarters"))
        .filter(pl.col("quarters") >= MIN_QUARTERS)
    )


def read_archive(directory: Path) -> Archive:
    path = directory / "backfill.json"
    manifest_data = path.read_bytes()
    try:
        manifest = json.loads(manifest_data)
        digest = manifest["parquet_sha256"]
        if manifest["parquet"] != f"archive-{digest}.parquet" or len(bytes.fromhex(digest)) != 32:
            raise ValueError("Invalid Parquet digest.")
        archive_start = timestamp(manifest["start_utc"] + "T00:00:00+00:00")
        archive_end = timestamp(manifest["end_utc_exclusive"] + "T00:00:00+00:00")
    except (TypeError, KeyError, ValueError):
        raise DelhiError("Invalid Delhi backfill manifest.") from None
    payload = (directory / f"archive-{digest}.parquet").read_bytes()
    if sha256(payload).hexdigest() != digest:
        raise DelhiError("Delhi archive Parquet checksum mismatch.")
    return Archive(
        pl.read_parquet(BytesIO(payload)),
        archive_start,
        archive_end,
        digest,
        sha256(manifest_data).hexdigest(),
    )


def archive_predictions(hours: pl.DataFrame, start: datetime, end: datetime) -> pl.DataFrame:
    observed = hours.filter(pl.col("hour_end").is_between(start, end, closed="left"))
    labels = observed.select(
        "station",
        pl.col("hour_end").alias("target_hour_end"),
        (pl.col("hour_end") - pl.duration(hours=1)).alias("origin"),
        pl.col("pm25").alias("actual"),
    )
    features = hours.select(
        "station",
        pl.col("hour_end").alias("feature_hour_end"),
        (pl.col("hour_end") + pl.duration(minutes=ARCHIVE_DELAY_MINUTES)).alias("available"),
        pl.col("pm25").alias("prediction"),
    )
    matched = labels.sort("origin").join_asof(
        features.sort("available"),
        left_on="origin",
        right_on="available",
        by="station",
        check_sortedness=False,
    )
    eligible = pl.col("origin") - pl.col("feature_hour_end") <= pl.duration(
        hours=MAX_INPUT_AGE_HOURS
    )
    return matched.with_columns(
        pl.when(eligible).then(pl.col("prediction")),
        pl.when(eligible).then(pl.col("feature_hour_end")),
    )


def evaluate(directory: Path, start: datetime, end: datetime) -> dict:
    archive = read_archive(directory)
    if not archive.start + timedelta(hours=MAX_INPUT_AGE_HOURS + 1) <= start < end <= archive.end:
        raise DelhiError(
            "Evaluation must fit inside the backfill with at least seven hours of history."
        )
    labels = archive_predictions(hourly(archive.data), start, end)
    predictions = labels.filter(pl.col("prediction").is_not_null()).with_columns(
        (pl.col("actual") - pl.col("prediction")).alias("error")
    )
    if not predictions.height:
        raise DelhiError("No eligible forecast and label pairs in this Delhi evaluation window.")
    metrics = [
        pl.len().alias("scored"),
        pl.col("error").abs().mean().alias("mae"),
        pl.col("error").pow(2).mean().sqrt().alias("rmse"),
    ]
    by_station = {
        row["station"]: row for row in predictions.group_by("station").agg(*metrics).to_dicts()
    }
    labels_by_station = dict(labels.group_by("station").len().iter_rows())
    report = {
        "model": MODEL,
        "schema_version": 1,
        "horizon_hours": 1,
        "simulated_archive_delay_minutes": ARCHIVE_DELAY_MINUTES,
        "maximum_input_age_hours": MAX_INPUT_AGE_HOURS,
        "minimum_quarters_per_hour": MIN_QUARTERS,
        "target_start_utc": start.isoformat(),
        "target_end_utc_exclusive": end.isoformat(),
        "manifest_sha256": archive.manifest_digest,
        "archive_sha256": archive.digest,
        "unit": "µg/m³",
        "overall": predictions.select(*metrics).row(0, named=True)
        | {
            "usable_labels": labels.height,
            "possible_hours": (end - start) // timedelta(hours=1) * len(STATIONS),
        },
        "stations": [
            {
                "station": station.location,
                "name": station.name,
                "usable_labels": labels_by_station.get(station.location, 0),
            }
            | by_station.get(station.location, {"scored": 0, "mae": None, "rmse": None})
            for station in STATIONS
        ],
    }
    write_json(directory / "baseline.json", report)
    return report


def live_inputs(directory: Path, origin: datetime, lookback: timedelta) -> pl.DataFrame:
    path = directory / "live.sqlite"
    if not path.is_file():
        return pl.DataFrame(schema=SCHEMA)
    with closing(connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=3)) as db:
        db.execute("PRAGMA query_only = ON")
        rows = []
        for station in STATIONS:
            data = db.execute(
                """SELECT station, measured_at, pm25 FROM observations
                   WHERE station = ? AND sensor = ? AND measured_at > ?
                     AND measured_at <= ? AND ingested_at <= ?""",
                (
                    station.location,
                    station.sensor,
                    (origin - lookback).isoformat(),
                    origin.isoformat(),
                    origin.isoformat(),
                ),
            )
            rows.extend((sid, timestamp(measured), value) for sid, measured, value in data)
    return pl.DataFrame(rows, schema=SCHEMA, orient="row")


def recent_station_hours(
    hours: pl.DataFrame, origin: datetime, minimum_age: timedelta = timedelta()
) -> dict[int, dict]:
    hours = hours.filter(
        pl.col("hour_end").is_between(
            origin - timedelta(hours=MAX_INPUT_AGE_HOURS), origin - minimum_age, closed="both"
        )
    )
    return {
        item["station"]: item
        for item in hours.sort("hour_end").group_by("station").last().to_dicts()
    }
