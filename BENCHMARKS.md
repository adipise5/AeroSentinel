# Benchmarks

## Layer 1 · Historical ingestion on Apple Silicon

Measured 29 December 2026. Apple MacBook Air M4 with 16 GB unified memory, macOS 26.5.1, native Python 3.12.16, confluent-kafka 2.12.2 with librdkafka 2.12.1, and pinned Redpanda 26.2.4 on a Linux aarch64 Docker VM. The broker used one core, three partitions, replication factor one, and the Layer 0 Compose memory settings. The client used a single consumer, synchronous commits and a fresh local SQLite inbox per run.

The replay selected Aotizhongxin, Changping and Dingling from 2014-01-01 through 2014-04-01 exclusive in UTC. Each run processed exactly 6,480 unique observations from the checksum-verified archive. The script ran one warm-up and three measured trials, using an unpaced producer and fresh topics and groups. No other ingestion workload or failure injection ran alongside these measurements.

| Trial | Elapsed (s) | Events/s | Processing p50 (ms) | p95 (ms) | p99 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Warm-up | 4.666 | 1,388.84 | 0.571 | 0.890 | 1.709 |
| 1 | 3.980 | 1,628.15 | 0.535 | 0.770 | 1.133 |
| 2 | 4.107 | 1,577.80 | 0.554 | 0.791 | 1.090 |
| 3 | 4.190 | 1,546.66 | 0.558 | 0.824 | 1.170 |

Measured median throughput was **1,577.80 events/s**. Peak benchmark-process RSS across all trials was 71,368,704 bytes (68.1 MiB) and excludes the Docker VM. Each measured SQLite database occupied 4,509,696 bytes after the consumer closed.

Throughput includes archive verification, parsing, publishing with broker acknowledgements, consumer polling and durable SQLite plus Kafka offset commits. It excludes broker startup, image pulls and topic creation. Processing latency is the nearest-rank percentile of each observation's elapsed time from consumer poll return through its durable write and synchronous offset acknowledgement. It excludes time waiting in Kafka and historical event age. This single-host, single-broker workload measures local behavior.

## Reproduce

With the verified dataset and a healthy broker from the [ingestion runbook](docs/runbooks/0002-historical-ingestion.md), run

```sh
uv run --locked aerosentinel ingestion fetch
uv run --locked python scripts/benchmark_ingestion.py --runs 3
```

Set `AEROSENTINEL_KAFKA_BROKERS` if your broker is on a nondefault port. The harness reports JSON with each trial, exact selection, archive digest and memory. It creates and removes only its own uniquely named topics, and uses temporary SQLite databases. Layer 11 will cover larger scenarios, resource pressure and restart recovery timing.

## Layer 2 · Local Medallion materialization

Measured on the Apple M4 with Python 3.12, Polars 1.35.2, DuckDB 1.5.6, Pandera 0.29.0 and SeaweedFS 4.27. The same 8,462,336-byte SQLite inbox supplied 6,624 observations from Aotizhongxin, Changping and Dingling, including warm-up and boundary coverage. Each run produced 6,480 hourly feature rows for 2014-01-01 through 2014-04-01 exclusive. The fixed input produced identical manifest IDs across all four builds. Separate empty buckets measured initial publication on every run.

| Trial | Read and transform (s) | Build and publish (s) | Parquet bytes | Parquet files |
| --- | ---: | ---: | ---: | ---: |
| Warm-up | 0.3181 | 0.6670 | 677,880 | 13 |
| 1 | 0.2138 | 0.5262 | 677,880 | 13 |
| 2 | 0.2119 | 0.5475 | 677,880 | 13 |
| 3 | 0.2089 | 0.5359 | 677,880 | 13 |

Build time starts before opening the SQLite inbox and ends after the manifest write. It includes validation, feature generation, Parquet compression and S3 uploads. It excludes dataset acquisition, ingestion, container startup and the separate DuckDB verification. Parquet bytes are the object payload sizes and exclude the JSON manifest, S3 engine overhead and SQLite.

To reproduce, prepare the inbox with the [Layer 2 runbook](docs/runbooks/0003-medallion-lake.md). Run the same documented build once as warm-up and three times for measurement, setting `AEROSENTINEL_LAKE_BUCKET` to a fresh bucket for each run. The CLI returns both elapsed times, file count and total Parquet bytes. Use the same inbox for every run.

## Layer 7 · Governed recovery

The controlled promotion matrix matched all five expected results. The local PostgreSQL pointer restored the prior version in 99.5 ms using the controlled model loader, and concurrent promotions produced exactly one activation. In the April historical shadow, two registered models tied at 10.367 µg/m³ MAE across 499 labeled forecasts and the challenger was rejected. Shadow execution took 0.996 s and the challenger inference p95 was 4.99 ms over 32 warmed samples. [Measurements, limitations and reproduction](docs/experiments/layer7.md)

## Layer 10 local Docker resource consumption

Measured on the Apple Silicon MacBook Air M4 with Docker Desktop reporting a Linux ARM64 VM, 10 logical CPUs and 7.75 GiB of VM memory. The Python and web application images both reported `linux/arm64`.

| Scope | Samples | Median CPU % | Observed peak CPU % | Median memory (MiB) | Observed peak memory (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Minimal data services, idle | 5 | 0.28 | 1.91 | 86.64 | 87.25 |
| Full demo, idle after startup | 5 | 30.92 | 57.16 | 1,673.67 | 1,683.58 |
| Full demo, paused and resumed Kafka replay and lake build | 24 | 35.09 | 124.75 | 1,542.16 | 1,870.97 |
| Full demo, champion training, forecast, agent diagnosis, approved retraining | 34 | 51.44 | 151.07 | 2,784.06 | 2,898.64 |

Each row sums Docker's reported CPU and memory usage across the project containers. There were two containers in the minimal samples and eleven in each demo sample. Docker's CPU percentage can exceed 100% across cores. A two-second pause followed each Docker stats capture, so actual sample spacing also includes Docker's sampling time. The workload windows include idle transitions and can miss brief peaks. The final workload was captured after a Docker restart and an active model was loaded into the API. The table excludes Docker engine overhead, other project containers, and native Ollama. The native daemon separately reported 3,088,926,636 bytes in its model memory field for `qwen3.5:4b`.

Redpanda acknowledged 7,128 historical receipts during the large replay. Prometheus measured 7,128 messages of lag with the consumer paused and zero after resume. The inbox contained 7,128 unique observations. A separate controlled malformed record produced one observed rejection. The verified release snapshot served a one-hour PM2.5 forecast with champion v1. Prometheus measured 32.0 ms for forecast computation, 30.70 seconds for one native single-agent investigation, 4.97 seconds for the tracked training operation, and 7.06 seconds for the corresponding recovery execution. Those are single operation samples. Approved retraining registered challenger v2 and kept champion v1 active. Performance gauges from the controlled monitoring incident were emitted separately from the real UCI forecast.

[Raw Docker samples and measured signals](docs/experiments/layer10-resource-samples.json) · [Reproduction steps](docs/runbooks/0011-local-infrastructure.md)

## Layer 11 release validation

The final measurements cover a fresh held-out forecast reproduction, 585 controlled monitor windows, live matched diagnoses, 24 controlled policy arms, and a full Compose smoke with 24 attributed HTTP forecasts. [Final benchmark and per-scenario evidence](docs/experiments/layer11.md) · [Raw results](docs/experiments/layer11-results.json)
