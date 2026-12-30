import argparse
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from aerosentinel.config import Settings
from aerosentinel.ingestion.dataset import ARCHIVE_SHA256, SOURCE
from aerosentinel.lake.storage import (
    LakeError,
    Manifest,
    ObjectStore,
    publish_manifest,
    verify_snapshot,
    write_dataset,
)
from aerosentinel.lake.transform import (
    FEATURE_VERSION,
    SILVER_VERSION,
    STATION,
    clean,
    gold,
    normalize_station,
    read_bronze,
)


def _utc_hour(value: str) -> datetime:
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected an ISO timestamp with a timezone") from exc
    if stamp.utcoffset() is None:
        raise argparse.ArgumentTypeError("expected an ISO timestamp with a timezone")
    stamp = stamp.astimezone(UTC)
    if stamp != stamp.replace(minute=0, second=0, microsecond=0):
        raise argparse.ArgumentTypeError("expected an exact UTC hour")
    return stamp


def add_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="lake_command", required=True)
    build = commands.add_parser("build", help="Publish a Medallion snapshot to S3.")
    build.add_argument("--database", type=Path)
    build.add_argument("--station", action="append", required=True)
    build.add_argument("--start", required=True, type=_utc_hour)
    build.add_argument("--end", required=True, type=_utc_hour)
    build.add_argument("--as-of", required=True, type=_utc_hour)
    build.add_argument("--horizon-hours", type=int, default=1)
    build.add_argument("--availability", choices=("actual", "historical-replay"), default="actual")
    verify = commands.add_parser("verify", help="Check a published manifest and its Parquet files.")
    verify.add_argument("snapshot")


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    store = ObjectStore(settings.lake_endpoint, settings.lake_bucket)
    if args.lake_command == "verify":
        if not re.fullmatch(r"[0-9a-f]{64}", args.snapshot):
            raise LakeError("Expected a 64-character snapshot checksum.")
        return verify_snapshot(store, args.snapshot)

    stations = tuple(sorted({normalize_station(name) for name in args.station}))
    if any(not STATION.fullmatch(name) for name in stations):
        raise LakeError("Invalid station identifier.")
    if not args.start < args.end <= args.as_of:
        raise LakeError("Require start < end <= as-of.")

    horizon_hours = getattr(args, "horizon_hours", 1)
    if horizon_hours < 1:
        raise LakeError("Forecast horizon must be at least one hour.")

    started = time.perf_counter()
    bronze = read_bronze(args.database or settings.workspace_dir / "ingestion" / "stream.sqlite")
    silver, quarantine, quality = clean(bronze)
    features, labels = gold(
        silver,
        stations=stations,
        start=args.start,
        end=args.end,
        as_of=args.as_of,
        simulated=args.availability == "historical-replay",
        horizon_hours=horizon_hours,
    )
    quality["feature_rows"] = features.height
    quality["missing_targets"] = labels["target_pm25"].null_count()
    transformed = time.perf_counter()
    store.initialize()
    artifacts = [
        artifact
        for dataset, frame, date_column in (
            ("bronze/events", bronze, "received_at"),
            ("silver/observations", silver, "event_time"),
            ("silver/quarantine", quarantine, None),
            ("gold/features", features, "origin"),
            ("gold/labels", labels, "origin"),
        )
        for artifact in write_dataset(store, dataset, frame, date_column)
    ]
    manifest = Manifest(
        schemas={"bronze": 1, "silver": SILVER_VERSION, "gold": FEATURE_VERSION},
        selection={
            "source": SOURCE,
            "uci_archive_sha256": ARCHIVE_SHA256,
            "stations": stations,
            "start": args.start.isoformat(),
            "end_exclusive": args.end.isoformat(),
            "as_of": args.as_of.isoformat(),
            "availability": args.availability,
            "horizon_hours": horizon_hours,
        },
        quality=quality,
        artifacts=artifacts,
    )
    snapshot = publish_manifest(store, manifest)
    return {
        "snapshot": snapshot,
        "bucket": store.bucket,
        "quality": quality,
        "parquet_bytes": sum(artifact.bytes for artifact in artifacts),
        "files": len(artifacts),
        "transform_seconds": round(transformed - started, 4),
        "build_seconds": round(time.perf_counter() - started, 4),
    }
