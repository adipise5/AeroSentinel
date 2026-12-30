import io
from datetime import datetime, timedelta

import polars as pl

from aerosentinel.lake.storage import LakeError, Manifest, ObjectStore, sha256
from aerosentinel.lake.transform import FEATURE_VERSION, WEATHER

KEY = ["station", "origin"]
BASELINES = ("persistence", "seasonal_naive")
ML_FEATURES = (
    "hour_utc",
    "weekday_utc",
    "month_utc",
    *(f"pm25_lag_{lag}h" for lag in (0, 1, 2, 3, 6, 12, 24)),
    *(f"pm25_{metric}_{window}h" for window in (3, 24) for metric in ("mean", "max", "count")),
    *(f"{name}_lag_0h" for name in WEATHER),
    "pm25_seasonal_naive",
)


def read_manifest(store: ObjectStore, snapshot: str) -> Manifest:
    payload = store.read(f"manifests/{snapshot}.json")
    if sha256(payload) != snapshot:
        raise LakeError("Snapshot manifest checksum mismatch.")
    manifest = Manifest.model_validate_json(payload)
    if manifest.schemas.get("gold") != FEATURE_VERSION:
        raise LakeError("Rebuild the Gold snapshot with the current forecasting feature schema.")
    return manifest


def read_gold_partition(
    store: ObjectStore,
    manifest: Manifest,
    dataset: str,
    columns: list[str],
    start: datetime,
    end: datetime,
) -> pl.DataFrame:
    partitions = []
    for artifact in manifest.artifacts:
        if artifact.dataset != dataset:
            continue
        month = artifact.key.split("/month=")[-1].split("/")[0]
        if month != "unknown" and (
            month < start.strftime("%Y-%m")
            or month > (end - timedelta(microseconds=1)).strftime("%Y-%m")
        ):
            continue
        payload = store.read(artifact.key)
        if len(payload) != artifact.bytes or sha256(payload) != artifact.sha256:
            raise LakeError(f"Gold Parquet checksum mismatch: {artifact.key}")
        frame = pl.read_parquet(io.BytesIO(payload), columns=columns)
        if frame.height != artifact.rows:
            raise LakeError(f"Gold Parquet row count mismatch: {artifact.key}")
        partitions.append(frame.filter(pl.col("origin").is_between(start, end, closed="left")))
    if not partitions:
        raise LakeError(f"No {dataset} partitions overlap the requested range.")
    return pl.concat(partitions)


def load_rows(
    store: ObjectStore,
    manifest: Manifest,
    start: datetime,
    end: datetime,
) -> pl.DataFrame:
    features = read_gold_partition(
        store, manifest, "gold/features", [*KEY, *ML_FEATURES], start, end
    )
    labels = read_gold_partition(
        store,
        manifest,
        "gold/labels",
        [*KEY, "target_time", "target_pm25", "target_available_at"],
        start,
        end,
    )
    if features.height != labels.height:
        raise LakeError("Gold feature and label key counts differ.")
    try:
        joined = features.join(labels, on=KEY, how="inner", validate="1:1").sort(KEY[::-1])
    except pl.exceptions.PolarsError as exc:
        raise LakeError("Gold feature and label keys must each be unique.") from exc
    if joined.height != features.height:
        raise LakeError("Gold feature and label keys differ.")
    match = pl.col("target_time") == pl.col("origin") + pl.duration(
        hours=int(manifest.selection["horizon_hours"])
    )
    if not joined.select(match.fill_null(False).all()).item():
        raise LakeError("Gold target timestamps do not match the manifest horizon.")
    return joined


def eligible(
    rows: pl.DataFrame,
    start: datetime,
    end: datetime,
    label_cutoff: datetime,
) -> pl.DataFrame:
    """Restrict labels to the period and the information available by its cutoff."""
    return rows.filter(
        pl.col("origin").is_between(start, end, closed="left"),
        pl.col("target_time") < end,
        pl.col("target_available_at") < label_cutoff,
        pl.col("target_pm25").is_not_null(),
        pl.col("target_pm25").is_finite(),
    )
