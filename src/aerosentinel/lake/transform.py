import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pandera.polars as pa
import polars as pl
from pydantic import ValidationError

from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion.dataset import SOURCE
from aerosentinel.ingestion.store import LEGACY_RECEIPTS, MAX_PAYLOAD

UTC_TIME = pl.Datetime("us", "UTC")
SILVER_VERSION = 1
FEATURE_VERSION = "pm25-hourly-v2"
MAX_FEATURE_LOOKBACK_HOURS = 24
WEATHER = ("temperature", "pressure", "dew_point", "rain", "wind_speed")
MEASUREMENTS = ("pm25", "pm10", "so2", "no2", "co", "o3", *WEATHER)
STATION = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
BRONZE = {
    "topic": pl.String,
    "partition_id": pl.Int64,
    "offset_id": pl.Int64,
    "key": pl.Binary,
    "value": pl.Binary,
    "received_at": UTC_TIME,
    "record_kind": pl.String,
}
SILVER = {
    "source": pl.String,
    "event_id": pl.String,
    "station": pl.String,
    "event_time": UTC_TIME,
    "ingested_at": UTC_TIME,
    "available_at": UTC_TIME,
    **dict.fromkeys(MEASUREMENTS, pl.Float64),
}
NONNEGATIVE = {"pm25", "pm10", "so2", "no2", "co", "o3", "rain", "wind_speed"}
SILVER_CONTRACT = pa.DataFrameSchema(
    {
        name: pa.Column(
            dtype,
            nullable=name in MEASUREMENTS,
            checks=pa.Check.ge(0) if name in NONNEGATIVE else None,
        )
        for name, dtype in SILVER.items()
    },
    strict=True,
    unique=["source", "station", "event_time"],
)
COORDINATES = ["topic", "partition_id", "offset_id"]


def normalize_station(name: str) -> str:
    return re.sub(r"[\s_]+", "-", name.strip().lower())


def read_bronze(database: Path) -> pl.DataFrame:
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        journal = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'raw_receipts'").fetchone()
        query = "SELECT * FROM raw_receipts" if journal else LEGACY_RECEIPTS
        rows = [
            (
                topic,
                partition,
                offset,
                key,
                raw,
                datetime.fromisoformat(received) if received else None,
                kind,
            )
            for topic, partition, offset, key, raw, received, kind in db.execute(query)
        ]
    return pl.DataFrame(rows, schema=BRONZE, orient="row").sort(COORDINATES)


def clean(bronze: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame, dict]:
    candidates = []
    rejected = []
    for receipt in bronze.iter_rows(named=True):
        coordinates = {name: receipt[name] for name in COORDINATES}
        raw = receipt["value"] or b""
        reason = None
        if receipt["record_kind"] == "legacy_rejection":
            reason = "legacy_rejection"
        elif len(raw) > MAX_PAYLOAD:
            reason = "oversized"
        else:
            try:
                event = ObservationEvent.model_validate_json(raw)
            except ValidationError:
                reason = "invalid_event"
        if reason:
            rejected.append({**coordinates, "reason": reason})
            continue

        station = normalize_station(event.entity_id)
        values = {name: event.measurements.get(name) for name in MEASUREMENTS}
        if receipt["key"] != event.entity_id.encode():
            reason = "key_mismatch"
        elif not STATION.fullmatch(station):
            reason = "invalid_station"
        elif event.event_time != event.event_time.replace(minute=0, second=0, microsecond=0):
            reason = "off_hour"
        elif any(values[name] is not None and values[name] < 0 for name in NONNEGATIVE):
            reason = "negative_measurement"
        if reason:
            rejected.append({**coordinates, "reason": reason})
            continue
        candidates.append(
            {
                **coordinates,
                "source": event.source,
                "event_id": event.event_id,
                "station": station,
                "event_time": event.event_time,
                "ingested_at": event.ingested_at,
                "available_at": max(event.ingested_at, receipt["received_at"] or event.ingested_at),
                **values,
            }
        )

    # Choose the first available valid observation, with source coordinates as stable tie breakers.
    candidates.sort(key=lambda row: (row["available_at"], *(row[key] for key in COORDINATES)))
    identities = {}
    hours = {}
    accepted = []
    duplicates = 0
    for row in candidates:
        identity = (row["source"], row["event_id"])
        hour = (row["source"], row["station"], row["event_time"])
        signature = (hour, *(row[name] for name in MEASUREMENTS))
        previous = identities.setdefault(identity, signature)
        if previous != signature:
            reason = "conflicting_event_id"
        elif hour in hours:
            if hours[hour] == signature:
                duplicates += 1
                continue
            reason = "conflicting_station_hour"
        else:
            hours[hour] = signature
            accepted.append({name: row[name] for name in SILVER})
            continue
        rejected.append({**{key: row[key] for key in COORDINATES}, "reason": reason})

    silver = pl.DataFrame(accepted, schema=SILVER).sort("source", "station", "event_time")
    SILVER_CONTRACT.validate(silver)
    quarantine = pl.DataFrame(
        rejected, schema={**{key: BRONZE[key] for key in COORDINATES}, "reason": pl.String}
    ).sort(COORDINATES)
    report = {
        "bronze_rows": bronze.height,
        "silver_rows": silver.height,
        "duplicate_deliveries": duplicates,
        "quarantine_rows": quarantine.height,
        "rejections": dict(Counter(quarantine["reason"])),
        "missing": {name: silver[name].null_count() for name in MEASUREMENTS},
        "arrival_over_one_hour_rows": silver.filter(
            pl.col("available_at") > pl.col("event_time") + pl.duration(hours=1)
        ).height,
    }
    return silver, quarantine, report


def gold(
    silver: pl.DataFrame,
    *,
    stations: tuple[str, ...],
    start: datetime,
    end: datetime,
    as_of: datetime,
    simulated: bool,
    horizon_hours: int = 1,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Join each grid hour only to exact lag hours available at issue time."""
    inputs = silver.filter(pl.col("source") == SOURCE)
    if simulated:
        inputs = inputs.with_columns(pl.col("event_time").alias("available_at"))
    inputs = inputs.filter(pl.col("available_at") <= as_of)
    origins = pl.DataFrame({"station": sorted(set(stations))}).join(
        pl.DataFrame({"origin": pl.datetime_range(start, end, "1h", closed="left", eager=True)}),
        how="cross",
    )
    keys = ["station", "origin"]
    features = origins.with_columns(
        pl.col("origin").dt.hour().alias("hour_utc"),
        pl.col("origin").dt.weekday().alias("weekday_utc"),
        pl.col("origin").dt.month().alias("month_utc"),
    )
    for lag in range(MAX_FEATURE_LOOKBACK_HOURS):
        columns = ["pm25", *WEATHER] if lag == 0 else ["pm25"]
        aligned = inputs.select(
            "station",
            (pl.col("event_time") + timedelta(hours=lag)).alias("origin"),
            *[
                pl.when(pl.col("available_at") <= pl.col("event_time") + timedelta(hours=lag))
                .then(pl.col(name))
                .alias(f"{name}_lag_{lag}h")
                for name in columns
            ],
        )
        features = features.join(aligned, on=keys, how="left")
    daily = inputs.select(
        "station",
        (pl.col("event_time") + timedelta(hours=MAX_FEATURE_LOOKBACK_HOURS)).alias("origin"),
        pl.when(
            pl.col("available_at")
            <= pl.col("event_time") + timedelta(hours=MAX_FEATURE_LOOKBACK_HOURS)
        )
        .then(pl.col("pm25"))
        .alias("pm25_lag_24h"),
    )
    features = features.join(daily, on=keys, how="left")
    for window in (3, 24):
        values = [pl.col(f"pm25_lag_{lag}h") for lag in range(window)]
        features = features.with_columns(
            pl.mean_horizontal(*values).alias(f"pm25_mean_{window}h"),
            pl.max_horizontal(*values).alias(f"pm25_max_{window}h"),
            pl.sum_horizontal(*(value.is_not_null().cast(pl.UInt8) for value in values)).alias(
                f"pm25_count_{window}h"
            ),
        )
    seasonal_lag = (-horizon_hours) % 24
    features = features.with_columns(
        pl.col(f"pm25_lag_{seasonal_lag}h").alias("pm25_seasonal_naive")
    )
    features = features.drop(
        *[
            f"pm25_lag_{lag}h"
            for lag in range(MAX_FEATURE_LOOKBACK_HOURS)
            if lag not in {0, 1, 2, 3, 6, 12}
        ],
    ).sort(keys)
    labels = (
        origins.with_columns(
            (pl.col("origin") + timedelta(hours=horizon_hours)).alias("target_time")
        )
        .join(
            inputs.select(
                "station",
                pl.col("event_time").alias("target_time"),
                pl.col("pm25").alias("target_pm25"),
                pl.col("available_at").alias("target_available_at"),
            ),
            on=["station", "target_time"],
            how="left",
        )
        .sort(keys)
    )
    return features, labels
