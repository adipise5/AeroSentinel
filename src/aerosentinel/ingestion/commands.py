import argparse
import math
import os
import signal
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

from prometheus_client import start_http_server

from aerosentinel.config import Settings
from aerosentinel.contracts import ObservationEvent
from aerosentinel.ingestion.dataset import dataset_path, fetch_dataset, observations
from aerosentinel.ingestion.kafka import (
    Publisher,
    Topics,
    consume,
    create_topics,
    ingest_batch,
    publish_replay,
)
from aerosentinel.ingestion.metrics import IngestionMetrics
from aerosentinel.ingestion.store import DeadLetter
from aerosentinel.observability import ProcessStats


def _utc_date(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a UTC date in YYYY-MM-DD format") from exc


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def _port(value: str) -> int:
    number = _positive_int(value)
    if number > 65535:
        raise argparse.ArgumentTypeError("port must be at most 65535")
    return number


def _speed(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or (number != 0 and number < 0.001):
        raise argparse.ArgumentTypeError("speed must be 0 or a finite factor of at least 0.001")
    return number


def add_commands(parser: argparse.ArgumentParser) -> None:
    commands = parser.add_subparsers(dest="ingestion_command", required=True)
    commands.add_parser("fetch", help="Download and verify the pinned UCI archive.")
    commands.add_parser("topics", help="Create or verify the versioned Kafka topics.")
    schema = commands.add_parser("schema", help="Print the JSON Schema used on the wire.")
    schema.add_argument("kind", choices=("observation", "dead-letter"))
    for name in ("replay", "batch"):
        selection = commands.add_parser(name, help=f"Run historical {name} ingestion.")
        selection.add_argument(
            "--station", action="append", default=[], help="Repeat to add stations."
        )
        selection.add_argument("--start", type=_utc_date, help="Inclusive UTC date.")
        selection.add_argument("--end", type=_utc_date, help="Exclusive UTC date.")
        if name == "replay":
            selection.add_argument(
                "--speed", type=_speed, default=0, help="0 = unpaced, 1 = real time."
            )
        else:
            selection.add_argument("--database", type=Path)
    consumer = commands.add_parser("consume", help="Consume into the local durable inbox.")
    consumer.add_argument("--database", type=Path)
    consumer.add_argument("--group", default="aerosentinel-ingestion-v1")
    consumer.add_argument("--max-records", type=_positive_int)
    consumer.add_argument(
        "--idle-timeout", type=_positive_int, help="Exit after this many idle seconds."
    )
    consumer.add_argument("--metrics-port", type=_port, help="Serve metrics on 127.0.0.1.")


@contextmanager
def shutdown_event() -> Iterator[Event]:
    stop = Event()

    def request_shutdown(signum: int, frame: object) -> None:
        stop.set()

    signals = (signal.SIGINT, signal.SIGTERM)
    previous = {sig: signal.signal(sig, request_shutdown) for sig in signals}
    try:
        yield stop
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    command = args.ingestion_command
    archive = dataset_path(settings.workspace_dir)
    topics = Topics(settings.topic_prefix)
    if command == "fetch":
        return {"archive": str(archive), **fetch_dataset(archive)}
    if command == "schema":
        contract = ObservationEvent if args.kind == "observation" else DeadLetter
        return contract.model_json_schema()
    if command == "topics":
        create_topics(settings.kafka_brokers, topics)
        return {"observations": topics.observations, "dead_letters": topics.dead_letters}

    with shutdown_event() as stop:
        if command in {"batch", "replay"}:
            with closing(
                observations(archive, tuple(args.station), args.start, args.end)
            ) as events:
                if command == "batch":
                    database = (
                        args.database or settings.workspace_dir / "ingestion" / "batch.sqlite"
                    )
                    return {
                        "database": str(database),
                        "records": ingest_batch(events, database, stop),
                    }
                publisher = Publisher(settings.kafka_brokers)
                sent = publish_replay(
                    publisher, topics.observations, events, speed=args.speed, stop=stop
                )
            return {
                "acknowledged": sent,
                "interrupted": stop.is_set(),
                "topic": topics.observations,
            }

        database = args.database or settings.workspace_dir / "ingestion" / "stream.sqlite"
        metrics = IngestionMetrics()
        server = None
        if args.metrics_port:
            metrics.registry.register(ProcessStats())
            addr = "0.0.0.0" if os.getenv("AEROSENTINEL_CONTAINER_NETWORK") == "1" else "127.0.0.1"
            server, _ = start_http_server(args.metrics_port, addr=addr, registry=metrics.registry)
        try:
            counts = consume(
                settings.kafka_brokers,
                args.group,
                topics,
                database,
                metrics=metrics,
                stop=stop,
                limit=args.max_records,
                idle_timeout=args.idle_timeout,
            )
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
        return {"database": str(database), "interrupted": stop.is_set(), "records": counts}
