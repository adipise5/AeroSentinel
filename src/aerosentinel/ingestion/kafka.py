import logging
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched, groupby
from pathlib import Path
from threading import Event
from uuid import uuid4

from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer
from confluent_kafka.admin import AdminClient, NewTopic
from opentelemetry.trace import SpanKind

from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion import IngestionError
from aerosentinel.ingestion.metrics import IngestionMetrics
from aerosentinel.ingestion.store import Record, open_store, process
from aerosentinel.observability import TRACE_HEADERS, capture, span

LOG = logging.getLogger(__name__)
BATCH_SIZE = 256
TRANSIENT_CODES = {
    KafkaError._ALL_BROKERS_DOWN,
    KafkaError._TIMED_OUT,
    KafkaError._TRANSPORT,
    KafkaError.REQUEST_TIMED_OUT,
    KafkaError.COORDINATOR_LOAD_IN_PROGRESS,
    KafkaError.COORDINATOR_NOT_AVAILABLE,
    KafkaError.NOT_COORDINATOR,
}


@dataclass(frozen=True)
class Topics:
    prefix: str

    @property
    def observations(self) -> str:
        return f"{self.prefix}.observations.v1"

    @property
    def dead_letters(self) -> str:
        return f"{self.prefix}.observations.dlq.v1"


def create_topics(brokers: str, topics: Topics) -> None:
    admin = AdminClient({"bootstrap.servers": brokers, "socket.timeout.ms": 3000})
    names = (topics.observations, topics.dead_letters)
    futures = admin.create_topics(
        [NewTopic(name, num_partitions=3, replication_factor=1) for name in names],
        operation_timeout=8,
        request_timeout=10,
    )
    for future in futures.values():
        try:
            future.result(timeout=12)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
    metadata = admin.list_topics(timeout=6)
    for name in names:
        topic = metadata.topics.get(name)
        if topic is None or topic.error or len(topic.partitions) != 3:
            raise IngestionError(f"Topic {name} must exist with three partitions.")


class Publisher:
    def __init__(self, brokers: str, *, delivery_timeout: float = 10) -> None:
        self.delivery_timeout = delivery_timeout
        self.producer = Producer(
            {
                "bootstrap.servers": brokers,
                "enable.idempotence": True,
                "acks": "all",
                "partitioner": "murmur2",
                "allow.auto.create.topics": False,
                "linger.ms": 5,
                "message.timeout.ms": int(delivery_timeout * 1000),
                "retry.backoff.ms": 100,
                "retry.backoff.max.ms": 1000,
                "reconnect.backoff.max.ms": 1000,
            }
        )

    def send(self, topic: str, records: Sequence[tuple[bytes | None, bytes | None]]) -> int:
        with span("kafka.publish", kind=SpanKind.PRODUCER) as active:
            active.set_attribute("messaging.system", "kafka")
            active.set_attribute("messaging.batch.message_count", len(records))
            errors: list[KafkaError] = []

            def on_delivery(error: KafkaError | None, message: Message) -> None:
                if error is not None:
                    errors.append(error)

            headers = capture()
            for key, value in records:
                self.producer.produce(
                    topic, value=value, key=key, on_delivery=on_delivery, headers=headers
                )
            outstanding = self.producer.flush(self.delivery_timeout + 1)
            if errors or outstanding:
                # Some sends may have reached Kafka. Stable event IDs make reruns safe at the sink.
                detail = str(errors[0]) if errors else f"{outstanding} delivery reports outstanding"
                raise IngestionError(f"Kafka acknowledgement failed on {topic}: {detail}")
            return len(records)


def _replay_batches(
    events: Iterable[ObservationEvent], speed: float, stop: Event
) -> Iterator[tuple[ObservationEvent, ...]]:
    if speed == 0:
        for batch in batched(events, BATCH_SIZE):
            if stop.is_set():
                return
            yield batch
        return

    started = time.monotonic()
    first_time = None
    for event_time, group in groupby(events, key=lambda event: event.event_time):
        if first_time is None:
            first_time = event_time
        delay = (event_time - first_time).total_seconds() / speed
        if stop.wait(max(0, started + delay - time.monotonic())):
            return
        yield from batched(group, BATCH_SIZE)


def publish_replay(
    publisher: Publisher,
    topic: str,
    events: Iterable[ObservationEvent],
    *,
    speed: float,
    stop: Event,
) -> int:
    sent = 0
    for batch in _replay_batches(events, speed, stop):
        if stop.is_set():
            break
        records = [
            (
                event.entity_id.encode(),
                event.model_copy(update={"ingested_at": datetime.now(UTC)})
                .model_dump_json()
                .encode(),
            )
            for event in batch
        ]
        sent += publisher.send(topic, records)
    return sent


def open_consumer(brokers: str, group: str, topic: str) -> Consumer:
    consumer = Consumer(
        {
            "bootstrap.servers": brokers,
            "group.id": group,
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "earliest",
            "allow.auto.create.topics": False,
            "socket.timeout.ms": 3000,
            "reconnect.backoff.max.ms": 1000,
        }
    )
    consumer.subscribe([topic])
    return consumer


def to_record(message: Message) -> Record:
    return Record(
        topic=message.topic(),
        partition=message.partition(),
        offset=message.offset(),
        key=message.key(),
        value=message.value(),
    )


def _commit(consumer: Consumer, message: Message, metrics: IngestionMetrics) -> None:
    for attempt in range(3):
        try:
            partitions = consumer.commit(message=message, asynchronous=False)
            for partition in partitions:
                if partition.error:
                    raise KafkaException(partition.error)
            return
        except KafkaException as exc:
            if attempt == 2 or exc.args[0].code() not in TRANSIENT_CODES:
                raise
            metrics.commit_retries.inc()
            time.sleep(0.2 * 2**attempt)


def consume(
    brokers: str,
    group: str,
    topics: Topics,
    database: Path,
    *,
    metrics: IngestionMetrics,
    stop: Event,
    limit: int | None = None,
    idle_timeout: float | None = None,
    observe_latency: Callable[[float], None] | None = None,
) -> Counter[str]:
    counts: Counter[str] = Counter()
    consumer = open_consumer(brokers, group, topics.observations)
    try:
        publisher = Publisher(brokers)
        with open_store(database) as db:
            last_record = time.monotonic()
            processed = 0
            while not stop.is_set() and (limit is None or processed < limit):
                message = consumer.poll(0.25)
                started = time.monotonic()
                arrived = datetime.now(UTC)
                if message is None:
                    if idle_timeout is not None and started - last_record >= idle_timeout:
                        break
                    continue
                if error := message.error():
                    if error.fatal() or (
                        error.code() not in TRANSIENT_CODES and not error.retriable()
                    ):
                        raise KafkaException(error)
                    metrics.poll_errors.inc()
                    if idle_timeout is not None and started - last_record >= idle_timeout:
                        break
                    continue

                headers = {
                    key: value.decode("ascii", errors="replace")
                    for key, value in (message.headers() or ())
                    if key in TRACE_HEADERS and value is not None and len(value) <= 512
                }
                with span("kafka.consume", headers=headers, kind=SpanKind.CONSUMER) as active:
                    active.set_attribute("messaging.system", "kafka")
                    active.set_attribute("messaging.kafka.offset", message.offset())
                    result = process(db, to_record(message))
                    if dead_letter := result.dead_letter:
                        LOG.warning("Kafka record rejected", extra={"event": "ingestion.rejected"})
                        publisher.send(
                            topics.dead_letters,
                            [
                                (
                                    dead_letter.dead_letter_id.encode(),
                                    dead_letter.model_dump_json().encode(),
                                )
                            ],
                        )
                    _commit(consumer, message, metrics)
                    finished = time.monotonic()
                    latency = finished - started
                    if result.event is not None:
                        metrics.arrival_lag.observe(
                            max(0, (arrived - result.event.ingested_at).total_seconds())
                        )
                    metrics.processing.observe(latency)
                    metrics.records.labels(result.outcome).inc()
                    active.set_attribute("aerosentinel.validation.outcome", result.outcome)
                if observe_latency is not None:
                    observe_latency(latency)
                counts[result.outcome] += 1
                processed += 1
                last_record = finished
    finally:
        consumer.close()
    return counts


def ingest_batch(events: Iterable[ObservationEvent], database: Path, stop: Event) -> Counter[str]:
    counts: Counter[str] = Counter()
    batch_id = f"batch.uci.v1.{uuid4().hex}"
    with open_store(database) as db:
        for offset, event in enumerate(events):
            if stop.is_set():
                break
            record = Record(
                batch_id,
                0,
                offset,
                event.entity_id.encode(),
                event.model_dump_json().encode(),
            )
            result = process(db, record)
            counts[result.outcome] += 1
    return counts
