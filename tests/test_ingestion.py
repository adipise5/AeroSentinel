import hashlib
import io
import signal
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from confluent_kafka import KafkaError, KafkaException

from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion import IngestionError, dataset, kafka
from aerosentinel.ingestion.commands import shutdown_event
from aerosentinel.ingestion.metrics import IngestionMetrics
from aerosentinel.ingestion.store import Record, open_store, process

BASE = datetime(2014, 1, 1, 2, tzinfo=UTC)


@pytest.fixture
def synthetic_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    stations = io.BytesIO()
    with ZipFile(stations, "w") as archive:
        for station in ("Beta", "Alpha"):
            header = (
                "No,year,month,day,hour,PM2.5,PM10,SO2,NO2,CO,O3,"
                "TEMP,PRES,DEWP,RAIN,wd,WSPM,station"
            )
            rows = [
                f"1,2014,1,1,0,NA,20,2,3,5,6,7,8,9,0,N,1,{station}",
                f"2,2014,1,1,1,11,20,2,3,5,6,7,8,9,0,N,1,{station}",
            ]
            archive.writestr(
                f"PRSA_Data_{station}_20130301-20170228.csv", "\n".join([header, *rows])
            )
    path = tmp_path / "fixture.zip"
    with ZipFile(path, "w") as outer:
        outer.writestr(dataset.STATIONS_ARCHIVE, stations.getvalue())
    monkeypatch.setattr(dataset, "ARCHIVE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    return path


def test_archive_selection_orders_stations_and_preserves_missing(synthetic_archive: Path) -> None:
    events = list(dataset.observations(synthetic_archive))
    assert [event.entity_id for event in events] == ["Alpha", "Beta", "Alpha", "Beta"]
    assert events[0].event_time == datetime(2013, 12, 31, 16, tzinfo=UTC)
    assert events[0].measurements["pm25"] is None
    selected = dataset.observations(
        synthetic_archive, ("Beta",), events[1].event_time, events[3].event_time
    )
    assert [event.event_id for event in selected] == [events[1].event_id]
    with pytest.raises(IngestionError, match="Unknown station"):
        list(dataset.observations(synthetic_archive, ("Missing",)))


def test_fetch_retries_and_reuses_verified_cache(
    synthetic_archive: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = Mock(side_effect=[TimeoutError(), io.BytesIO(synthetic_archive.read_bytes())])
    waits = Mock()
    monkeypatch.setattr(dataset, "urlopen", request)
    monkeypatch.setattr(dataset.time, "sleep", waits)
    target = tmp_path / "cache" / "source.zip"

    provenance = dataset.fetch_dataset(target)
    assert dataset.fetch_dataset(target)["sha256"] == provenance["sha256"]
    assert provenance["doi"] == "10.24432/C5RK5G"
    assert target.with_name("provenance.json").is_file()
    assert request.call_count == 2
    waits.assert_called_once_with(0.5)


def test_checksum_rejects_bad_download_and_local_corruption(
    synthetic_archive: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dataset, "urlopen", lambda *args, **kwargs: io.BytesIO(b"bad"))
    with pytest.raises(IngestionError, match="pinned checksum"):
        dataset.fetch_dataset(synthetic_archive.parent / "source.zip")
    assert not (synthetic_archive.parent / "source.zip").exists()
    synthetic_archive.write_bytes(b"bad")
    with pytest.raises(IngestionError, match="checksum mismatch"):
        list(dataset.observations(synthetic_archive))


def observation(event_id: str = "s1:1", hours: int = 0) -> ObservationEvent:
    return ObservationEvent(
        event_id=event_id,
        source="fixture",
        entity_id="s1",
        event_time=BASE + timedelta(hours=hours),
        ingested_at=datetime.now(UTC),
        measurements={"pm25": 20.0},
    )


def test_store_deduplicates_and_preserves_late_observations(tmp_path: Path) -> None:
    first = observation()
    repeat = first.model_copy(update={"ingested_at": first.ingested_at + timedelta(seconds=1)})
    conflict = first.model_copy(update={"measurements": {"pm25": 100.0}})
    delayed = observation("s1:0", hours=-1)
    rows = [
        (first, "accepted"),
        (repeat, "duplicate"),
        (conflict, "rejected"),
        (delayed, "accepted"),
    ]
    with open_store(tmp_path / "inbox.sqlite") as db:
        for offset, (event, expected) in enumerate(rows):
            record = Record("fixture", 0, offset, b"s1", event.model_dump_json().encode())
            assert process(db, record).outcome == expected
        saved = db.execute("SELECT ingested_at FROM observations WHERE event_id = 's1:1'")
        assert saved.fetchone() == (first.ingested_at.isoformat(),)
        assert db.execute("SELECT reason FROM quarantine").fetchall() == [
            ("conflicting_duplicate",)
        ]
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone() == (2,)


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        (b"s1", b"{", "invalid_event"),
        (b"s1", None, "invalid_event"),
        (b"s1", b"x" * 65537, "payload_too_large"),
        (b"wrong", observation().model_dump_json().encode(), "partition_key_mismatch"),
    ],
    ids=["malformed-json", "tombstone", "oversized", "mismatched-key"],
)
def test_rejection_is_bounded_and_idempotent(
    tmp_path: Path, key: bytes, value: bytes | None, reason: str
) -> None:
    record = Record("fixture", 2, 4, key, value)
    with open_store(tmp_path / "inbox.sqlite") as db:
        first = process(db, record).dead_letter
        assert first is not None and first.reason == reason
        assert first.dead_letter_id == "fixture:2:4"
        assert len(first.value_preview_b64 or "") < 5500
        assert process(db, record).dead_letter == first
        assert db.execute("SELECT COUNT(*) FROM quarantine").fetchone() == (1,)


def test_replay_waits_by_event_time_and_is_interruptible(monkeypatch: pytest.MonkeyPatch) -> None:
    stop = Event()
    wait = Mock(side_effect=lambda seconds: seconds >= 2)
    monkeypatch.setattr(kafka.time, "monotonic", lambda: 10)
    monkeypatch.setattr(stop, "wait", wait)
    events = [observation(str(hour), hours=hour) for hour in range(3)]
    batches = list(kafka._replay_batches(events, 3600, stop))
    assert [batch[0].event_id for batch in batches] == ["0", "1"]
    assert [call.args[0] for call in wait.call_args_list] == [0, 1, 2]


def test_commit_retry_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    waits = Mock()
    monkeypatch.setattr(kafka.time, "sleep", waits)
    metrics = IngestionMetrics()
    consumer = Mock()
    consumer.commit.side_effect = KafkaException(KafkaError(KafkaError._TIMED_OUT))
    with pytest.raises(KafkaException):
        kafka._commit(consumer, Mock(), metrics)
    assert [call.args[0] for call in waits.call_args_list] == [0.2, 0.4]
    assert metrics.registry.get_sample_value("aerosentinel_ingestion_commit_retries_total") == 2


def test_shutdown_signal_sets_stop_and_restores_handler() -> None:
    previous = signal.getsignal(signal.SIGTERM)
    with shutdown_event() as stop:
        signal.raise_signal(signal.SIGTERM)
        assert stop.is_set()
    assert signal.getsignal(signal.SIGTERM) == previous
