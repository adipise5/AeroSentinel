import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandera
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion.dataset import SOURCE
from aerosentinel.ingestion.store import Record, open_store, process
from aerosentinel.lake.storage import (
    LakeError,
    Manifest,
    publish_manifest,
    verify_snapshot,
    write_dataset,
)
from aerosentinel.lake.transform import SILVER_CONTRACT, clean, gold, read_bronze

ORIGIN = datetime(2014, 1, 2, tzinfo=UTC)


def event(identity: str, offset: int, value: float | None, available: int) -> bytes:
    return (
        ObservationEvent(
            source=SOURCE,
            event_id=identity,
            entity_id="Station_A",
            event_time=ORIGIN + timedelta(hours=offset),
            ingested_at=ORIGIN + timedelta(hours=available),
            measurements={"pm25": value, "temperature": 5},
        )
        .model_dump_json()
        .encode()
    )


def journal(path: Path, values: list[bytes]) -> pl.DataFrame:
    with open_store(path) as db:
        for offset, value in enumerate(values):
            record = Record("raw", 0, offset, b"Station_A", value)
            process(db, record)
            process(db, record)
        # Model durable receipt relative to test fixture's event and ingestion clocks.
        db.execute(
            "UPDATE raw_receipts SET received_at = ?", ((ORIGIN - timedelta(days=1)).isoformat(),)
        )
        db.commit()
    return read_bronze(path)


def make_gold(frame: pl.DataFrame, *, as_of: datetime | None = None, simulated: bool = False):
    return gold(
        frame,
        stations=("station-a",),
        start=ORIGIN,
        end=ORIGIN + timedelta(hours=2),
        as_of=as_of or ORIGIN + timedelta(hours=4),
        simulated=simulated,
    )


def test_bronze_silver_quality_and_contract(tmp_path: Path) -> None:
    data = [
        event("a", 0, None, 0),
        event("a", 0, None, 1),
        b"malformed",
        event("negative", 1, -1, 1),
        event("conflict", 0, 7, 2),
    ]
    bronze = journal(tmp_path / "inbox.sqlite", data)
    assert bronze["value"].to_list() == data
    silver, rejects, quality = clean(bronze)
    assert silver["station"].to_list() == ["station-a"]
    assert silver["pm25"].to_list() == [None]
    assert quality["duplicate_deliveries"] == 1
    assert quality["missing"]["pm25"] == 1
    assert rejects["reason"].to_list() == [
        "invalid_event",
        "negative_measurement",
        "conflicting_station_hour",
    ]
    with pytest.raises(pandera.errors.SchemaError):
        SILVER_CONTRACT.validate(silver.drop("pm25"))


def test_late_arrival_and_future_change_cannot_leak(tmp_path: Path) -> None:
    base = [event("known", -2, 6, -2), event("late", -1, 12, 1), event("target", 1, 8, 1)]
    original, _, _ = clean(journal(tmp_path / "base.sqlite", base))
    modified, _, _ = clean(
        journal(tmp_path / "future.sqlite", [*base[:-1], event("target", 1, 900, 1)])
    )
    features, labels = make_gold(original)
    changed, changed_labels = make_gold(modified)
    assert_frame_equal(features.head(1), changed.head(1))
    assert features["pm25_lag_1h"][0] is None
    assert features["pm25_lag_2h"][1] == 12
    assert features["pm25_mean_3h"][0] == 6
    assert features["pm25_count_3h"][0] == 1
    assert features["temperature_lag_0h"][0] is None
    assert "target_pm25" not in features.columns
    assert labels["target_pm25"].to_list() == [8, None]
    assert changed_labels["target_pm25"].to_list() == [900, None]


def test_target_cutoff_and_explicit_simulated_availability(tmp_path: Path) -> None:
    raw = [event("late", -1, 12, 1), event("target", 1, 8, 3)]
    silver, _, _ = clean(journal(tmp_path / "cutoff.sqlite", raw))
    when = ORIGIN + timedelta(hours=2)
    actual, labels = make_gold(silver, as_of=when)
    assert actual["pm25_lag_1h"][0] is None
    assert labels["target_pm25"][0] is None
    simulated, labels = make_gold(silver, as_of=when, simulated=True)
    assert simulated["pm25_lag_1h"][0] == 12
    assert labels["target_pm25"][0] == 8


def test_legacy_inbox_migrates_without_losing_available_evidence(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite"
    data = event("legacy", 0, 3, 0)
    with open_store(path) as db:
        process(db, Record("raw", 0, 0, b"Station_A", data))
        db.execute("DROP TABLE raw_receipts")
        db.commit()
    before = read_bronze(path)
    assert before["record_kind"].to_list() == ["legacy_observation"]
    with open_store(path):
        pass
    assert_frame_equal(before, read_bronze(path))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone() == (1,)


class MemoryStore:
    bucket = "memory-test"

    def __init__(self):
        self.data: dict[str, bytes] = {}

    def put_immutable(self, key: str, data: bytes):
        assert self.data.setdefault(key, data) == data

    def read(self, key: str) -> bytes:
        return self.data[key]


def test_partitioned_parquet_manifest_stability_and_checksum() -> None:
    store = MemoryStore()
    frame = pl.DataFrame({"origin": [ORIGIN, ORIGIN + timedelta(days=31)]})
    artifacts = write_dataset(store, "gold/features", frame, "origin")
    assert len(artifacts) == 2
    manifest = Manifest(schemas={"gold": 1}, selection={}, quality={}, artifacts=artifacts)
    snapshot = publish_manifest(store, manifest)
    assert snapshot == publish_manifest(store, manifest)
    assert verify_snapshot(store, snapshot)["rows"] == {"gold/features": 2}
    store.data[artifacts[0].key] = b"corrupt"
    with pytest.raises(LakeError, match="checksum mismatch"):
        verify_snapshot(store, snapshot)


@pytest.mark.lake_integration
def test_real_s3_conditional_writes():
    import os
    from uuid import uuid4

    from aerosentinel.lake.storage import ObjectStore

    endpoint = os.getenv("AEROSENTINEL_TEST_S3_ENDPOINT")
    if not endpoint:
        pytest.skip("Set AEROSENTINEL_TEST_S3_ENDPOINT to test the local object store.")
    store = ObjectStore(endpoint, f"test-lake-{uuid4().hex}")
    store.initialize()
    try:
        store.put_immutable("immutable", b"first")
        store.put_immutable("immutable", b"first")
        with pytest.raises(LakeError, match="checksum"):
            store.put_immutable("immutable", b"different")
        assert store.read("immutable") == b"first"
    finally:
        store.client.delete_object(Bucket=store.bucket, Key="immutable")
        store.client.delete_bucket(Bucket=store.bucket)


def test_receipt_coordinates_cannot_be_reused(tmp_path: Path) -> None:
    from aerosentinel.ingestion import IngestionError

    path = tmp_path / "reused.sqlite"
    original = event("a", 0, 1, 0)
    with open_store(path) as db:
        process(db, Record("raw", 0, 0, b"Station_A", original))
        with pytest.raises(IngestionError, match="changed bytes"):
            process(db, Record("raw", 0, 0, b"Station_A", event("b", 0, 2, 0)))
    assert read_bronze(path)["value"].to_list() == [original]


def test_failed_artifact_write_leaves_previous_manifest_available(tmp_path: Path, monkeypatch):
    from aerosentinel.config import Settings
    from aerosentinel.lake import commands

    database = tmp_path / "interruption.sqlite"
    journal(database, [event("old", 0, 10, 0)])
    store = MemoryStore()
    monkeypatch.setattr(commands, "ObjectStore", lambda *args: store)
    monkeypatch.setattr(store, "initialize", lambda: None, raising=False)

    from argparse import Namespace

    args = Namespace(
        lake_command="build",
        database=database,
        station=["station-a"],
        start=ORIGIN,
        end=ORIGIN + timedelta(hours=1),
        as_of=ORIGIN + timedelta(hours=2),
        availability="actual",
    )
    original = commands.run_command(args, Settings())["snapshot"]
    args.end += timedelta(hours=1)
    publish = store.put_immutable

    def interrupt(key: str, data: bytes) -> None:
        if key.startswith("gold/labels/"):
            raise OSError("injected artifact failure")
        publish(key, data)

    monkeypatch.setattr(store, "put_immutable", interrupt)
    with pytest.raises(OSError, match="injected artifact failure"):
        commands.run_command(args, Settings())
    assert [key for key in store.data if key.startswith("manifests/")] == [
        f"manifests/{original}.json"
    ]
    assert verify_snapshot(store, original)["rows"]["gold/features"] == 1
