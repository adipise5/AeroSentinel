"""Measure the local Redpanda and SQLite path using a fixed UCI replay selection."""

import argparse
import json
import math
import platform
import resource
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from confluent_kafka import libversion
from confluent_kafka.admin import AdminClient

from aerosentinel.config import Settings
from aerosentinel.ingestion.dataset import ARCHIVE_SHA256, dataset_path, observations
from aerosentinel.ingestion.kafka import Publisher, Topics, consume, create_topics, publish_replay
from aerosentinel.ingestion.metrics import IngestionMetrics

STATIONS = ("Aotizhongxin", "Changping", "Dingling")
START = datetime(2014, 1, 1, tzinfo=UTC)
END = datetime(2014, 4, 1, tzinfo=UTC)
EXPECTED = (END - START).days * 24 * len(STATIONS)


def trial(settings: Settings, database: Path) -> dict:
    topics = Topics(f"benchmark-{uuid4().hex}")
    create_topics(settings.kafka_brokers, topics)
    metrics = IngestionMetrics()
    latencies: list[float] = []
    stop = Event()

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            started = time.perf_counter()
            consumer = executor.submit(
                consume,
                settings.kafka_brokers,
                topics.prefix,
                topics,
                database,
                metrics=metrics,
                stop=stop,
                limit=EXPECTED,
                idle_timeout=30,
                observe_latency=latencies.append,
            )
            try:
                sent = publish_replay(
                    Publisher(settings.kafka_brokers),
                    topics.observations,
                    observations(dataset_path(settings.workspace_dir), STATIONS, START, END),
                    speed=0,
                    stop=stop,
                )
                counts = consumer.result(timeout=180)
                elapsed = time.perf_counter() - started
            finally:
                stop.set()

        if sent != EXPECTED or dict(counts) != {"accepted": EXPECTED}:
            raise RuntimeError(f"Benchmark input/count mismatch: sent={sent}, counts={counts}")
        ordered = sorted(latencies)
        percentiles = {
            f"p{percentile}": round(
                ordered[math.ceil(len(ordered) * percentile / 100) - 1] * 1000, 3
            )
            for percentile in (50, 95, 99)
        }
        return {
            "events": sent,
            "elapsed_seconds": round(elapsed, 3),
            "end_to_end_events_per_second": round(sent / elapsed, 2),
            "processing_latency_ms": percentiles,
            "sqlite_bytes": database.stat().st_size,
        }
    finally:
        admin = AdminClient({"bootstrap.servers": settings.kafka_brokers})
        for future in admin.delete_topics([topics.observations, topics.dead_letters]).values():
            future.result(timeout=15)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    settings = Settings()
    with TemporaryDirectory(prefix="aerosentinel-benchmark-") as directory:
        workspace = Path(directory)
        warmup = trial(settings, workspace / "warmup.sqlite")
        print(f"Warm-up processed {warmup['events']} events.", file=sys.stderr, flush=True)
        runs = []
        for index in range(1, args.runs + 1):
            runs.append(trial(settings, workspace / f"run-{index}.sqlite"))
            print(f"Completed trial {index}.", file=sys.stderr, flush=True)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(
        json.dumps(
            {
                "host": platform.platform(),
                "python": platform.python_version(),
                "librdkafka": libversion()[0],
                "archive_sha256": ARCHIVE_SHA256,
                "stations": STATIONS,
                "start_utc": START.isoformat(),
                "end_utc_exclusive": END.isoformat(),
                "peak_python_process_rss_bytes": peak if sys.platform == "darwin" else peak * 1024,
                "warmup": warmup,
                "runs": runs,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
