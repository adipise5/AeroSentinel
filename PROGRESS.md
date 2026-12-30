# Implementation tracker

## Delhi OpenAQ workflow

- Added an isolated OpenAQ backfill, a one-hour PM2.5 persistence baseline, and a periodic collector that retains actual receipt times.
- Backfilled 71,663 readings across ten Delhi stations. The November archive evaluation scored 5,723 forecasts. See the [Delhi benchmark](docs/experiments/delhi-openaq.md) and [runbook](docs/runbooks/0014-delhi-openaq.md).
- Live authentication requires an OpenAQ API key. The Delhi Control Center now reads the archive and local collector through an authenticated API. It shows station observations, one-hour forecasts, and archive metrics. Delhi incident monitoring and MLflow registry enrollment are pending.


- Trained local autoregressive ridge, PySpark ML ridge, and histogram gradient boosting. The selected booster scored 32.95 MAE on 4,207 December holdout pairs and is available in the dashboard comparison. See the [experiment report](docs/experiments/delhi-model-comparison.md).
- Activated the verified gradient booster in the local Delhi release ledger. Live forecasts show which model produced each estimate and use persistence when the trained path is unavailable.
- Added scheduled issuance, delayed same-station label matching, and seven-day live MAE and RMSE grouped by model version. The local scheduler recorded ten real forecasts in its first batch. Scores await qualifying labels.

## Layer 0 · Foundation

29 December 2026

- Initialized the local Git repository and added the Apache-2.0 license, Python 3.12 package, uv lockfile and Linux/macOS CI workflow.
- Added locked pre-commit hooks, validated environment settings, the installed `aerosentinel doctor` CLI and JSON logging.
- Added shared event, prediction, incident and model metadata contracts with schema versioning and UTC time normalization.
- Added optional `streaming` and `metadata` Compose profiles with pinned ARM64-compatible images and file-backed PostgreSQL credentials.
- Verified a locked install in an isolated project snapshot, both hooks, 21 tests, CLI behavior, source and wheel builds, and Compose configuration. See the [test evidence](TESTING.md).
- Started both pinned services in an isolated Apple Silicon Compose project and verified health, native container architecture and local connectivity.

## Layer 1 · Historical ingestion

29 December 2026

- Verified and cached UCI dataset 501 with a provenance manifest and pinned SHA-256. Parsed all 420,768 historical observations.
- Added chronological batch and Redpanda replay, explicit offsets, idempotent SQLite persistence, dead-letter publication, bounded retries, graceful shutdown and loopback metrics.
- Measured the fixed 6,480-event replay workload over one warm-up and three measured runs. See [BENCHMARKS.md](BENCHMARKS.md).
- Passed 32 unit and 5 broker integration tests, including interruption and restart. Recorded the [ingestion ADR](docs/adr/0003-historical-ingestion.md) and [runbook](docs/runbooks/0002-historical-ingestion.md).

## Layer 2 · Data platform and features

- Added a durable receipt journal and immutable Bronze, Silver and Gold Parquet snapshots on local SeaweedFS.
- Added Pandera schema validation, quarantine, deduplication, manifests and DuckDB verification.
- Verified feature availability, late arrivals, separate labels and cutoff behavior.
- Measured real-data build times and storage in [BENCHMARKS.md](BENCHMARKS.md).

## Layer 3 · Reproducible PM2.5 forecasting

- Implemented three baselines, Random Forest and XGBoost on verified Gold with a configurable horizon.
- Added training-only preprocessing, expanding folds, limited Optuna search, SHAP, and a frozen held-out audit.
- Selected persistence on validation MAE. The [experiment report](docs/experiments/layer3.md) records the metrics and rationale.

## Layer 4 · Model lifecycle and orchestration

- Added MLflow tracking and registry on PostgreSQL with model artifacts on SeaweedFS, plus independent PostgreSQL storage for Dagster.
- Added manifest verification, training, development evaluation and candidate registration assets plus an opt-in weekly schedule.
- Verified registry loading, idempotent registration and champion protection after injected training failure. See the [lifecycle runbook](docs/runbooks/0005-model-lifecycle.md).

## Layer 5 · Monitoring and incident detection

- Added independent data, distribution, delayed-performance and operational checks with configurable policies.
- Added Evidently comparison artifacts and transactional incident state, history and evidence.
- Measured precision, recall, false alarms and detection delay with labeled injections. See the [controlled results](docs/experiments/layer5.md).

## Layer 6 · Agentic incident investigation

- Implemented a read-only MCP evidence server, Pydantic proposal validation and advisory reports, a native Ollama adapter, and a three-role CrewAI Flow.
- Verified native tool calls and schema-constrained responses with the local Qwen3.5 4B model.
- Retained deterministic rules as the default after the matched comparison. [Experiment results](docs/experiments/layer6.md)

## Layer 7 · Governed recovery

- Added durable recovery states, incident-linked authorization, approvals, retraining cooldowns, quarantine and a repair queue.
- Added paired offline shadow evaluation, package verification and repeat-load prediction checks.
- Added PostgreSQL deployment generations, atomic promotion and rollback, and MLflow alias reconciliation.
- Verified the release gate against controlled faults and a later UCI validation window. The full local regression passed 96 tests. [Benchmark results](docs/experiments/layer7.md)

## Layer 8 · Private operations API

- Added loopback FastAPI, protected OpenAPI, scoped role credentials and consistent error responses.
- Added a migrated PostgreSQL job and forecast store, a local worker, request idempotency and authenticated approval.
- Integrated immutable Gold prediction, model provenance, verified monitoring evidence and Layer 7 recovery. The full regression passed 102 tests. [API runbook](docs/runbooks/0009-operations-api.md)

## Layer 9 · Control Center

- Added seven responsive Next.js operations pages with loading, empty and error states.
- Connected verified predictions and labels, streaming counters, quality, registry experiments, incident evidence and canonical recovery decisions.
- Added operator-authorized, idempotent fault simulation with isolated detector outputs. Verified 104 backend tests, the frontend production build, and all seven pages in Chromium. [Control Center runbook](docs/runbooks/0010-control-center.md)

## Layer 10 · Local infrastructure and telemetry

- Added ARM64-compatible Compose profiles, locked application images, health checks, resource limits, and persistent service volumes.
- Added OpenTelemetry and JSON request correlation across Kafka and durable jobs. Provisioned Prometheus and Grafana dashboards with Jaeger traces.
- Added frontend and container CI jobs plus dependency and secret scans. Verified the local workflow with 108 passing tests and recorded Docker resource samples. [Local infrastructure runbook](docs/runbooks/0011-local-infrastructure.md)

## Layer 11 · Final validation and portfolio

- Reproduced the five-model forecasting study and ran all 16 listed failure and control scenarios across real-service and controlled-fixture paths.
- Ran the matched diagnosis and recovery comparison, confirmed Compose serving and isolated concept simulation, and passed 111 local tests with zero skips.
- Published the final architecture, audit, benchmark, runbook, demonstration, and portfolio evidence. The owner approved publication of the validated prototype.

## Scope by layer

| Layer | Status |
| --- | --- |
| 0 · Foundation | Complete |
| 1 · Ingestion and event streaming | Complete |
| 2 · Lake, validation and features | Complete |
| 3 · Forecasting | Complete |
| 4 · Registry and orchestration | Complete |
| 5 · Monitoring and incident detection | Complete |
| 6 · Agentic investigation | Complete |
| 7 · Governed recovery | Complete |
| 8 · APIs and operational DB | Complete |
| 9 · Control center | Complete |
| 10 · Observability and infrastructure | Complete |
| 11 · System testing, benchmarks and documentation | Validated locally |

Hosted CI awaits a run. Local resource measurements describe these workloads on Apple Silicon. The Python dependency audit remains open. See the [release audit](docs/RELEASE_AUDIT.md) for scope and blockers.
