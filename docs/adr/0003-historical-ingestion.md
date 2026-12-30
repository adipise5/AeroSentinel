# ADR 0003 · Historical replay and durable Kafka consumption

Accepted 29 December 2026

| Decision | Rationale and tradeoff |
| --- | --- |
| Pin the exact UCI dataset archive by SHA-256 | Detect a changed upstream artifact or a corrupted cache before replay. Keep the public URL, digest, byte size, verification time, DOI, creator and license in a local manifest. Source updates require a deliberate digest change. |
| Stream a heap merge of the station CSVs from the pinned ZIP | Each station contributes one buffered row to the merge. Replay is chronologically ordered by UTC event time and then station, without loading every observation. A positive fractional speed factor can slow the clock, and zero disables pacing. |
| Use confluent-kafka against Redpanda | The Python package supplies CPython 3.12 wheels for the development architecture. The client supports acknowledgements, idempotent producer retries, and explicit consumer commits. Three topic partitions use station IDs as keys to preserve ordering within a partition. Replication factor one fits the local single-broker setup. |
| Reuse the Layer 0 observation contract and expose generated schemas | A schema per versioned topic keeps validation and schema export tied to the same Pydantic model. The portfolio slice can run with local contracts before a schema registry is useful. |
| Persist the inbox in SQLite with WAL and synchronous FULL | A single local writer can atomically store a canonical payload or rejection. The unique source/event ID and content fingerprint detect duplicates while keeping the first accepted ingest timestamp. Later lake materialization can read the inbox without changing this contract. |
| Commit Kafka offsets after storage and any required DLQ acknowledgement | Storage and Kafka do not share a transaction. Redelivery after a crash or ambiguous ack is possible. The canonical inbox stays idempotent, and DLQ retries carry the same topic/partition/offset identity. The DLQ is at-least-once and downstream readers can deduplicate by its key. |
| Accept out-of-order observations and preserve both clocks | Event time comes from the source, and ingest time is assigned immediately before the historical replay publishes. Delayed records remain available for Layer 2 validation and rematerialization. Per-partition Kafka order reflects arrival, so consumers must use event time explicitly. |
| Bound producer delivery, consumer commit retries and shutdown | librdkafka retries within its message timeout. The consumer retries selected transient commit errors twice and stops on other commit failures without progressing to the next record. SIGINT and SIGTERM stop new work and let the in-flight bounded operation finish. |
| Export Prometheus counters and histograms from the consumer when requested | Loopback metrics make the ingestion path observable without starting a monitoring stack. Labels are limited to fixed outcomes. Processing time, replay-arrival lag and historical event time have separate meanings. |

The Redpanda broker remains local and Community-only. The Kafka Python client uses Apache-2.0 and bundles BSD-2-Clause librdkafka. Prometheus Python Client 0.24.1 declares Apache-2.0 and BSD-2-Clause.

Sources include [UCI dataset 501](https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data), [Kafka Python wheels](https://pypi.org/project/confluent-kafka/2.12.2/), [librdkafka configuration](https://github.com/confluentinc/librdkafka/blob/master/CONFIGURATION.md), and [Prometheus Python Client metadata](https://pypi.org/project/prometheus-client/0.24.1/).
