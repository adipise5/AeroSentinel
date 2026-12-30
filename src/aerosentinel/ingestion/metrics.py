from prometheus_client import CollectorRegistry, Counter, Histogram


class IngestionMetrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.records = Counter(
            "aerosentinel_ingestion_records",
            "Records with a successfully committed Kafka offset, by outcome",
            ["outcome"],
            registry=self.registry,
        )
        self.commit_retries = Counter(
            "aerosentinel_ingestion_commit_retries",
            "Retries of a failed synchronous offset commit",
            registry=self.registry,
        )
        self.poll_errors = Counter(
            "aerosentinel_ingestion_poll_errors",
            "Nonfatal errors reported during Kafka polling",
            registry=self.registry,
        )
        self.processing = Histogram(
            "aerosentinel_ingestion_processing_seconds",
            "Time from Kafka poll return through durable processing and offset acknowledgement",
            registry=self.registry,
        )
        self.arrival_lag = Histogram(
            "aerosentinel_ingestion_arrival_lag_seconds",
            "Time from replay-assigned ingest timestamp to consumer poll return",
            registry=self.registry,
        )
        for outcome in ("accepted", "duplicate", "rejected"):
            self.records.labels(outcome)
