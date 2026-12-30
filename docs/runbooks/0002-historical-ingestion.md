# Runbook · Historical ingestion

## Dataset and schema

Song Chen (2017), *Beijing Multi-Site Air Quality*, UCI Machine Learning Repository, DOI `10.24432/C5RK5G`, CC BY 4.0. The source contains hourly observations from 12 Beijing stations. AeroSentinel converts Asia/Shanghai time to UTC, maps `NA` to null, and carries 11 numeric measurements in source units. The categorical wind direction column is outside the numeric v1 contract. This is historical replay with simulated arrival timing. [UCI source and license](https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data)

Run from the repository root.

```sh
uv sync --locked
uv run --locked aerosentinel ingestion fetch
uv run --locked aerosentinel ingestion schema observation
uv run --locked aerosentinel ingestion schema dead-letter
```

Fetch uses the official 8,192,212-byte outer archive. It verifies the pinned SHA-256 and records attribution and verification in `.aerosentinel/datasets/uci-beijing-501/provenance.json`. Replay and batch ingestion recheck the archive before opening it. A checksum failure stops processing. Preserve the suspect file for investigation, then move it aside and fetch again. An upstream archive change requires verifying the new artifact before updating the expected digest.

## Run streaming or batch ingestion

```sh
docker compose -f infra/compose.yaml --profile streaming up -d --wait
uv run --locked aerosentinel ingestion topics
```

In terminal one, run the consumer. It exits after 24 committed records, after 60 idle seconds, or on SIGINT/SIGTERM.

```sh
uv run --locked aerosentinel ingestion consume --max-records 24 --idle-timeout 60 --metrics-port 9102
```

In terminal two, replay one station for one UTC day and optionally scrape while the consumer is running.

```sh
uv run --locked aerosentinel ingestion replay --station Aotizhongxin \
    --start 2014-01-01 --end 2014-01-02 --speed 0
curl --fail http://127.0.0.1:9102/metrics
```

The metrics server stops with the consumer. Drop `--max-records` and `--idle-timeout` for a continuously running consumer. Use `--speed 3600` to schedule one historical hour per second, `--speed 1` for historical wall-clock spacing, or `--speed 0` to run unpaced. Pass `--station` repeatedly for a selection. With no station or dates, replay selects the full archive. Dates delimit a half-open UTC interval.

For the same selection through the local batch entry point, run

```sh
uv run --locked aerosentinel ingestion batch --station Aotizhongxin \
    --start 2014-01-01 --end 2014-01-02
```

By default, `stream.sqlite` and `batch.sqlite` are separate under `.aerosentinel/ingestion/`. Use `--database` to choose a path. The interval and entity identifier define the selected records. The publisher orders the stream by event time, then station. Kafka guarantees ordering within a partition.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `AEROSENTINEL_KAFKA_BROKERS` | `127.0.0.1:19092` | Comma-separated Kafka bootstrap addresses. |
| `AEROSENTINEL_TOPIC_PREFIX` | `aerosentinel` | Namespace for topic creation, publishing and consumption. |
| `AEROSENTINEL_KAFKA_PORT` | `19092` | Compose host port, also advertised to host clients. Update the bootstrap address if this changes. |

## Inspect and recover

```sh
sqlite3 .aerosentinel/ingestion/stream.sqlite \
    'SELECT entity_id, COUNT(*) FROM observations GROUP BY entity_id;'
sqlite3 .aerosentinel/ingestion/stream.sqlite \
    'SELECT reason, COUNT(*) FROM quarantine GROUP BY reason;'
docker compose -f infra/compose.yaml --profile streaming exec redpanda \
    rpk group describe aerosentinel-ingestion-v1
```

- Use the same consumer group, topic namespace and durable database when resuming. Kafka offsets point to the next record after the last acknowledged record. For a full rebuild, pair a fresh group with a fresh database. Reusing a committed group with an empty database skips its already acknowledged offsets.
- After a producer acknowledgement failure, verify the broker and rerun the same selection. Some sends may already have reached Kafka. The canonical inbox deduplicates by source plus event ID and retains the first ingest time. A record with changed content under the same identity is quarantined.
- A rejected record is written locally, sent to the DLQ, and then acknowledged to the consumer group. If a crash occurs between the DLQ publish and the group commit, multiple DLQ messages can carry the same key. A DLQ record contains the input coordinates and checksum plus bounded Base64 previews. Inspect local quarantine through SQLite.
- Kafka and SQLite identities assume a stable topic lifetime. Use a fresh namespace and database together if rebuilding the broker volume. This layer supports one local durable inbox, with no cross-host database coordination.
- Prometheus counters report offset-committed outcomes and retry/error activity. The processing histogram covers poll return through offset acknowledgement. The arrival-lag histogram covers simulated publish ingest time through poll return. Monitor lag across periods with comparable replay rates.

For fault tests and benchmarks, use the isolated broker commands in [TESTING.md](../../TESTING.md#layer-1-integration-tests) and [BENCHMARKS.md](../../BENCHMARKS.md).
