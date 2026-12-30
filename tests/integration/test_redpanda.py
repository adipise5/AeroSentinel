import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

import pytest
from confluent_kafka import TopicPartition
from confluent_kafka.admin import AdminClient

from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion import IngestionError
from aerosentinel.ingestion import kafka as kafka_adapter
from aerosentinel.ingestion.kafka import (
    Publisher,
    Topics,
    consume,
    create_topics,
    open_consumer,
    to_record,
)
from aerosentinel.ingestion.metrics import IngestionMetrics
from aerosentinel.ingestion.store import DeadLetter, Record, open_store, process

pytestmark = pytest.mark.integration
BASE = datetime(2014, 1, 1, 2, tzinfo=UTC)


@dataclass(frozen=True)
class Broker:
    address: str
    topics: Topics


@pytest.fixture
def broker() -> Iterator[Broker]:
    address = os.getenv("AEROSENTINEL_TEST_KAFKA_BROKERS")
    if not address:
        pytest.skip("Set AEROSENTINEL_TEST_KAFKA_BROKERS for broker integration tests.")
    topics = Topics(f"test-{uuid4().hex}")
    create_topics(address, topics)
    create_topics(address, topics)
    try:
        yield Broker(address, topics)
    finally:
        admin = AdminClient({"bootstrap.servers": address})
        for future in admin.delete_topics([topics.observations, topics.dead_letters]).values():
            future.result(timeout=10)


def event(event_id: str, station: str = "station-a", hours: int = 0, value: float = 5) -> bytes:
    return (
        ObservationEvent(
            source="synthetic",
            event_id=event_id,
            entity_id=station,
            event_time=BASE + timedelta(hours=hours),
            ingested_at=datetime.now(UTC),
            measurements={"pm25": value},
        )
        .model_dump_json()
        .encode()
    )


def poll(consumer):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if message := consumer.poll(0.25):
            assert message.error() is None
            return message
    pytest.fail("Timed out waiting for a Kafka message.")


def read_records(broker: Broker, topic: str, count: int) -> list[Record]:
    consumer = open_consumer(broker.address, f"inspect-{uuid4().hex}", topic)
    try:
        return [to_record(poll(consumer)) for _ in range(count)]
    finally:
        consumer.close()


def counts(broker: Broker, database: Path, limit: int, group: str = "test"):
    return consume(
        broker.address,
        group,
        broker.topics,
        database,
        metrics=IngestionMetrics(),
        stop=Event(),
        limit=limit,
        idle_timeout=15,
    )


def test_stream_matches_batch_for_malformed_duplicate_and_delayed_records(
    broker: Broker, tmp_path: Path
) -> None:
    key = b"station-a"
    messages = [
        (key, event("on-time")),
        (key, event("on-time")),
        (key, b"{invalid"),
        (key, event("on-time", value=99)),
        (key, event("delayed", hours=-1)),
        (b"station-b", event("other-station", station="station-b")),
    ]
    Publisher(broker.address).send(broker.topics.observations, messages)
    raw = read_records(broker, broker.topics.observations, len(messages))
    station = [record for record in raw if record.key == key]
    assert len({record.partition for record in station}) == 1
    assert [record.value for record in station] == [
        value for msg_key, value in messages if msg_key == key
    ]

    path = tmp_path / "stream.sqlite"
    assert counts(broker, path, len(messages)) == {"accepted": 3, "duplicate": 1, "rejected": 2}
    with open_store(tmp_path / "batch.sqlite") as batch, open_store(path) as stream:
        for offset, (msg_key, value) in enumerate(messages):
            process(batch, Record("fixture", 0, offset, msg_key, value))
        observations = "SELECT source, event_id, fingerprint FROM observations ORDER BY event_id"
        rejects = "SELECT reason FROM quarantine ORDER BY reason"
        for query in (observations, rejects):
            assert batch.execute(query).fetchall() == stream.execute(query).fetchall()
    dead_letters = read_records(broker, broker.topics.dead_letters, 2)
    decoded = [DeadLetter.model_validate_json(record.value) for record in dead_letters]
    assert {entry.reason for entry in decoded} == {"invalid_event", "conflicting_duplicate"}
    assert {record.key.decode() for record in dead_letters} == {
        entry.dead_letter_id for entry in decoded
    }


def test_consumer_restart_redelivers_after_inbox_commit(broker: Broker, tmp_path: Path) -> None:
    group = "restart-test"
    publisher = Publisher(broker.address)
    publisher.send(broker.topics.observations, [(b"station-a", event("durable"))])
    path = tmp_path / "restart.sqlite"
    consumer = open_consumer(broker.address, group, broker.topics.observations)
    try:
        pending = poll(consumer)
        with open_store(path) as db:
            assert process(db, to_record(pending)).outcome == "accepted"
        # Close without committing the pending Kafka offset to simulate the crash gap.
    finally:
        consumer.close()

    assert counts(broker, path, 1, group) == {"duplicate": 1}
    consumer = open_consumer(broker.address, group, broker.topics.observations)
    try:
        offset = consumer.committed(
            [TopicPartition(pending.topic(), pending.partition())], timeout=6
        )[0]
        assert offset.offset == pending.offset() + 1
    finally:
        consumer.close()
    publisher.send(broker.topics.observations, [(b"station-a", event("next-hour", hours=1))])
    assert counts(broker, path, 1, group) == {"accepted": 1}


def test_broker_interruption_is_bounded_and_replay_recovers(broker: Broker, tmp_path: Path) -> None:
    project = os.getenv("AEROSENTINEL_TEST_COMPOSE_PROJECT")
    if not project or not project.startswith("aerosentinel-layer1-"):
        pytest.skip("Use an isolated aerosentinel-layer1-* Compose project for the outage test.")
    compose = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        "infra/compose.yaml",
        "--profile",
        "streaming",
    ]
    payload = [(b"station-a", event("interrupted"))]
    publisher = Publisher(broker.address, delivery_timeout=2)
    assert publisher.send(broker.topics.observations, [(b"station-a", event("before-outage"))]) == 1
    subprocess.run([*compose, "pause", "redpanda"], check=True, timeout=20)
    try:
        started = time.monotonic()
        with pytest.raises(IngestionError, match="acknowledgement failed"):
            publisher.send(broker.topics.observations, payload)
        assert time.monotonic() - started < 6
    finally:
        subprocess.run([*compose, "unpause", "redpanda"], check=True, timeout=20)

    publisher = Publisher(broker.address)
    assert publisher.send(broker.topics.observations, payload) == 1
    assert publisher.send(broker.topics.observations, payload) == 1
    assert counts(broker, tmp_path / "recovery.sqlite", 3) == {"accepted": 2, "duplicate": 1}


def test_failed_dead_letter_publish_retries_before_committing_offset(
    broker: Broker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    Publisher(broker.address).send(broker.topics.observations, [(b"station-a", b"invalid")])
    path = tmp_path / "dlq-retry.sqlite"

    def fail_publish(*args, **kwargs):
        raise IngestionError("injected DLQ delivery failure")

    with monkeypatch.context() as isolation:
        isolation.setattr(kafka_adapter.Publisher, "send", fail_publish)
        with pytest.raises(IngestionError, match="injected DLQ delivery failure"):
            counts(broker, path, 1, group="dlq-restart")

    assert counts(broker, path, 1, group="dlq-restart") == {"rejected": 1}
    with open_store(path) as db:
        assert db.execute("SELECT COUNT(*) FROM quarantine").fetchone() == (1,)
    (record,) = read_records(broker, broker.topics.dead_letters, 1)
    assert DeadLetter.model_validate_json(record.value).reason == "invalid_event"


def test_consumer_cli_exports_metrics_and_stops_on_sigterm(broker: Broker, tmp_path: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    cli = Path(sys.executable).with_name("aerosentinel")
    consumer = subprocess.Popen(
        [str(cli), "ingestion", "consume", "--metrics-port", str(port)],
        env={
            **os.environ,
            "AEROSENTINEL_KAFKA_BROKERS": broker.address,
            "AEROSENTINEL_TOPIC_PREFIX": broker.topics.prefix,
            "AEROSENTINEL_WORKSPACE_DIR": str(tmp_path),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        Publisher(broker.address).send(
            broker.topics.observations, [(b"station-a", event("metrics"))]
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and consumer.poll() is None:
            try:
                with urlopen(f"http://127.0.0.1:{port}/metrics", timeout=1) as response:
                    metrics = response.read().decode()
                if 'aerosentinel_ingestion_records_total{outcome="accepted"} 1.0' in metrics:
                    break
            except (URLError, TimeoutError):
                pass
            time.sleep(0.1)
        else:
            pytest.fail("Consumer did not export the committed record metric.")

        consumer.send_signal(signal.SIGTERM)
        output, errors = consumer.communicate(timeout=8)
        assert consumer.returncode == 0, errors
        assert json.loads(output)["interrupted"] is True
        assert json.loads(output)["records"] == {"accepted": 1}
    finally:
        if consumer.poll() is None:
            consumer.kill()
            consumer.communicate(timeout=5)


def test_broker_receipts_reach_gold_with_missing_late_and_incompatible_events(broker, tmp_path):
    from aerosentinel.ingestion.dataset import SOURCE
    from aerosentinel.lake.transform import clean, gold, read_bronze

    origin = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)

    def payload(name, event_hour, available_hour, value):
        return ObservationEvent(
            source=SOURCE,
            event_id=name,
            entity_id="station-a",
            event_time=origin + timedelta(hours=event_hour),
            ingested_at=origin + timedelta(hours=available_hour),
            measurements={"pm25": value},
        ).model_dump(mode="json")

    known = payload("known", -2, -1, 10)
    missing = payload("missing", 0, 0, None)
    late = payload("late", -1, 1, 30)
    target = payload("target", 1, 1, 40)
    incompatible = payload("future-contract", 2, 2, 50) | {"schema_version": 2}
    records = [
        (b"station-a", json.dumps(item).encode())
        for item in (known, known, missing, target, late, incompatible)
    ]
    Publisher(broker.address).send(broker.topics.observations, records)
    inbox = tmp_path / "release-stream.sqlite"
    assert counts(broker, inbox, len(records)) == {"accepted": 4, "duplicate": 1, "rejected": 1}

    bronze = read_bronze(inbox)
    assert bronze.height == len(records)
    silver, rejects, quality = clean(bronze)
    assert quality["missing"]["pm25"] == 1
    assert rejects["reason"].to_list() == ["invalid_event"]
    (dead_letter,) = read_records(broker, broker.topics.dead_letters, 1)
    assert DeadLetter.model_validate_json(dead_letter.value).reason == "invalid_event"

    features, labels = gold(
        silver,
        stations=("station-a",),
        start=origin,
        end=origin + timedelta(hours=2),
        as_of=origin + timedelta(hours=3),
        simulated=False,
    )
    assert features["pm25_lag_0h"].to_list() == [None, 40]
    assert features["pm25_lag_1h"].to_list() == [None, None]
    assert features["pm25_lag_2h"].to_list() == [10, 30]
    assert "target_pm25" not in features.columns
    assert labels["target_pm25"].to_list() == [40, None]
