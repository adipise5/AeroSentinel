# AeroSentinel implementation plan

28 December 2026 · 3–4 weeks · ₹0 cloud spend · one Apple Silicon development host

## Repository and environment

The supplied working directory is Desktop and is outside a Git checkout. A bounded search of likely local project folders found no AeroSentinel checkout. Use a new `~/Desktop/AeroSentinel` directory for Layer 0. Leave other repositories and files alone.

The host reports macOS 26.5.1 on arm64, an M4 with 10 CPU cores, 16 GB unified memory and 57 GiB free on the data volume. CPython 3.12.16 is installed through uv. The PATH default is Python 3.14.7. Git 2.50.1, uv 0.14.0, Docker CLI 29.8.0, Compose 5.5.1, Node 25.1.0, npm 11.6.2 and Ollama CLI 0.33.3 were detected. Docker Desktop is installed and its socket was unavailable. The Ollama server was unreachable. Ruff was absent from PATH. In the shell sandbox PyPI DNS resolution failed and the default uv cache was read-only. These findings describe the current session.

## Milestones and scope

- Week 1, Layers 0–3. Establish the repo, replay an offline source, materialize validated features, and produce a reproducible baseline and candidate.
- Week 2, Layers 4–7. Track and register the candidate, detect a seeded incident, investigate with bounded evidence tools, and exercise one guarded model change plus rollback. This is the vertical slice, initially driven by the CLI using fixtures.
- Week 3, Layers 8–11. Expose the slice through the API and a thin operational UI, add signals, run the system scenarios, and capture measurements.
- Week 4 if available. Resolve compatibility issues and improve reproducibility and documentation. Use the buffer for failed gates before adding optional technology.

Each layer receives a separate preflight with the current Git state, existing interfaces, dependency evidence, changed file list, commands and acceptance gates. Finish the layer with recorded results, ADRs, tracker updates, reproduction commands, interview notes and a suggested commit. Advance only after explicit approval. The paths below are proposals and can be refined at the corresponding preflight.

## Proposed repository structure

```text
AeroSentinel/
  README.md  ARCHITECTURE.md  ROADMAP.md  PROGRESS.md
  TESTING.md  BENCHMARKS.md  INTERVIEW_GUIDE.md  LICENSE
  pyproject.toml  uv.lock  .python-version  .gitignore
  .github/workflows/ci.yml
  src/aerosentinel/
    cli.py  config.py
    ingestion/  lake/  forecasting/  orchestration/
    monitoring/  investigation/  governance/  api/
  tests/
    fixtures/  integration/  system/
  docs/
    adr/  runbooks/
  web/
  infra/
    compose.yaml  prometheus/  grafana/
```

Add directories with their first working use. Keep one Python project and explicit process entry points. Core detection, evaluation and authorization accept typed inputs and return typed outputs. Connect vendor clients at the CLI, jobs or API boundary. Keep PM2.5-specific feature definitions and metric thresholds in the forecasting and use-case configuration. Introduce additional interfaces when a second use case or adapter needs them.

## Planned service dependencies

```mermaid
flowchart LR
    CSV["Local CSV / replay fixture"] --> I["Ingestion CLI and consumer"]
    I -->|"publish replay"| K["Optional Kafka-compatible broker"]
    K -->|"consume"| I
    I -->|"commit before offset ack"| L["Bronze / Silver / Gold Parquet"]
    D["Dagster jobs"] -->|"materialize and train"| L
    D -->|"log runs, register artifacts"| M["MLflow"]
    M -->|"tracking and registry metadata"| DB["PostgreSQL"]
    M -->|"model artifacts"| A["Local S3 artifact bucket"]
    D -->|"monitoring evidence"| DB
    G["Policy executor"] -->|"audit and deployment pointer"| DB
    G -->|"validate version, reconcile alias"| M
    X["CrewAI investigation job"] -->|"read typed evidence"| E["MCP stdio evidence process"]
    E -->|"read-only incident evidence"| DB
    X -->|"local inference"| O["Native Ollama"]
    X -->|"persist proposed diagnosis"| DB
    API["FastAPI"] -->|"read deployment and incidents"| DB
    API -->|"load immutable model version"| M
    API -->|"request authorized workflow"| G
    W["Next.js control center"] -->|"local HTTP"| API
    P["Prometheus"] -->|"scrape API metrics"| API
    Q["Optional Grafana"] -->|"query"| P
```

All runtime dependencies can operate locally after dependencies, public data and the model have been provisioned. Single-node scopes and loopback-only host endpoints are the default. CI may run hosted checks when the project is published. The local checks are the baseline.

## Data and model contracts

- Use UCI Beijing Multi-Site Air Quality as the candidate real dataset. The source describes 420,768 hourly records across 12 sites with missing measurements. Start with three stations and a 90-day benchmark slice, plus a synthetic committed fixture. Record source, attribution, license, archive digest and exact selection before downloading data in Layer 1. Treat historical replay as simulated event arrival. [UCI dataset](https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data)
- Forecast PM2.5 in µg/m³ at one-hour horizon for each station on a UTC hourly grid. Convert Beijing source timestamps from Asia/Shanghai. Observation envelope carries schema version, source, stable event ID, station, event time, ingest time, and measurements. Duplicate deliveries are harmless. Conflicting duplicates quarantine. Valid late events can be incorporated in a deterministic rematerialization of affected partitions.
- Bronze stores received observations and provenance. Silver normalizes data, records validation status and keeps quarantine evidence. Gold records issue time, horizon and feature schema version. A source value must be available at issue time. Label timestamps must fit their assigned chronological split. Join delayed ground truth on station plus target time and keep coverage with the reported metric. Missing hours remain missing. A seasonal-naive forecast for target time uses the observation for target time minus 24 hours.
- Record source digest, feature version, training settings, seed, split boundaries, baseline metrics, candidate metrics and model digest. Compute comparisons on identical eligible targets and report coverage by station. Use a predeclared policy and a reserved evaluation window. Diagnose on earlier windows and avoid repeatedly tuning on the reserved window.
- Keep an authoritative versioned deployment pointer in operational state. MLflow identifies immutable versions and its alias can mirror the pointer. The executor validates a candidate before serving, serializes changes against the expected current version, records attempt and result, and reconciles alias failures without moving the serving pointer a second time. Rollback targets a retained, validated previous version. Operators approve mutations using a dedicated entry point and an auditable record. Agent output is schema-checked guidance.

## Compatibility and license assessment

These are upstream observations and candidates. Except where the environment table indicates an executable check, the application stack has yet to be resolved, imported or started on this host.

| Area | Candidates and adoption gate |
| --- | --- |
| Foundation | Use CPython 3.12, uv, Ruff, pytest and Pydantic v2. uv and Ruff use MIT or Apache-2.0 terms, pytest and Pydantic use MIT. Verify locked development dependencies and a clean import on Python 3.12 arm64. Confirm the Pydantic range with future consumers at their adoption gates. [uv](https://github.com/astral-sh/uv) · [Ruff](https://github.com/astral-sh/ruff) · [pytest](https://pypi.org/project/pytest/) · [Pydantic](https://pypi.org/project/pydantic/) |
| Broker | Use Kafka APIs with a single broker and a local replay fallback for fixtures. Redpanda is a zero-cost candidate within Community limits and uses source-available terms. Upstream lists Linux AArch64 support. Make the profile optional and use only Community features. Apache Kafka is the Apache-2.0 alternative if a mandatory open-source broker is needed. Inspect the chosen OCI manifest for linux/arm64 and test restart, redelivery and advertised listeners. Budget separately for the Docker VM. [Redpanda licensing](https://docs.redpanda.com/streaming/current/get-started/licensing/overview/) · [Redpanda quickstart](https://docs.redpanda.com/streaming/current/get-started/quick-start/) · [Redpanda architecture requirements](https://docs.redpanda.com/streaming/current/deploy/redpanda/manual/production/requirements/) · [Apache Kafka](https://kafka.apache.org/) |
| Lake | Polars and DuckDB use MIT. Pandera uses MIT and supports Polars via its extra. Parquet is an Apache project. Test the exact Polars/Pandera version pair on eager value checks and quarantine. Check native Polars and DuckDB wheels. DuckDB queries the Parquet lake locally and provides no extra service. [Polars](https://pypi.org/project/polars/) · [DuckDB](https://github.com/duckdb/duckdb) · [Pandera with Polars](https://pandera.readthedocs.io/en/stable/polars.html) · [Apache Parquet](https://parquet.apache.org/) |
| Object storage | Start with local filesystem paths. Revisit SeaweedFS as an Apache-2.0 S3 candidate when remote object semantics have a testable use. Verify a pinned stable ARM64 image, credentials and put/read/list behavior before adoption. [SeaweedFS](https://github.com/seaweedfs/seaweedfs) |
| ML | Scikit-learn uses BSD-3-Clause and is the first candidate model toolkit. XGBoost uses Apache-2.0 with documented Apple Silicon support and release-specific macOS OpenMP handling. Check pinned wheel size, runtime dependencies and a one-fit CPU smoke. Optuna uses MIT and SHAP uses MIT. Defer them until repeated experiments or investigation need them, and verify NumPy/Numba compatibility before accepting SHAP. [scikit-learn](https://scikit-learn.org/stable/install.html) · [XGBoost](https://xgboost.readthedocs.io/en/stable/install.html) · [Optuna](https://github.com/optuna/optuna) · [SHAP](https://github.com/shap/shap) |
| Orchestration and metadata | Dagster and MLflow use Apache-2.0. PostgreSQL uses the PostgreSQL License. Prefer a PostgreSQL 17 Debian image with a verified ARM64 digest and distinct MLflow/app roles and databases. Use the local S3 store for MLflow artifacts. Smoke-test register, reload and aliases. Dagster and integrations must resolve together and run a materialization on CPython 3.12. [Dagster](https://github.com/dagster-io/dagster) · [MLflow registry](https://mlflow.org/docs/latest/ml/model-registry/workflow/) · [PostgreSQL image](https://hub.docker.com/_/postgres) |
| Monitoring | Evidently core uses Apache-2.0. Run embedded reports only after testing the same windows and verifying import alongside the locked stack, especially pandas/NumPy. Instrument business rules independently of report rendering. [Evidently package metadata](https://github.com/evidentlyai/evidently/blob/main/pyproject.toml) |
| Agents | CrewAI (MIT) upstream Python metadata includes 3.12. Verify CrewAI, MCP SDK (MIT), Pydantic and telemetry dependencies as a group. Disable external telemetry and prove local-only requests. Start with native Ollama plus Qwen3 4B Q4_K_M. The published model is 2.5 GB and Apache-2.0. Run a structured-output and MCP tool-call smoke with the candidate model digest before relying on it. [CrewAI](https://github.com/crewAIInc/crewAI) · [CrewAI telemetry](https://docs.crewai.com/en/telemetry) · [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) · [Qwen3 4B](https://ollama.com/library/qwen3:4b) |
| API and UI | FastAPI and Next.js use MIT, TypeScript uses Apache-2.0, and Tailwind and shadcn/ui use MIT. Candidate Node 24 LTS supports a longer maintenance window than host Node 25. At Layer 9 verify the selected Next.js Node engine, SWC arm64 and Tailwind native binaries by building clean from the lockfile. [FastAPI](https://github.com/fastapi/fastapi) · [Next.js installation](https://nextjs.org/docs/app/getting-started/installation) · [Node release schedule](https://nodejs.org/en/about/previous-releases) |
| Observability and delivery | OpenTelemetry and Prometheus use Apache-2.0. Grafana OSS is AGPL-3.0. Use pinned official images and audit packaging and distribution terms for what is shipped. Docker Desktop is free for personal and education use under its terms. Validate Compose ARM64 and GitHub Actions on the target matrix. Testcontainers adds Docker socket access and native-helper requirements, so defer until Compose integration tests need it. [OpenTelemetry](https://opentelemetry.io/) · [Prometheus](https://github.com/prometheus/prometheus) · [Grafana licensing](https://grafana.com/licensing/) · [Docker Desktop terms](https://docs.docker.com/subscription-billing/desktop-license/) · [Testcontainers Python](https://github.com/testcontainers/testcontainers-python) |

Before pinning a later dependency, choose a maintained release line, inspect its exact metadata and license, resolve the complete affected group with uv or npm, verify native binaries for the intended hosts, then run the layer smoke. Pin container tags with their verified manifests. CI Linux x86 testing and local macOS arm64 testing cover different targets.

## Local resource budget

Planning envelopes, to be measured in Layer 11. Docker VM allocations include the containers inside it. Mac memory pressure is the final host check. Run only one training or investigation job at a time.

| Item | Initial budget |
| --- | --- |
| macOS and other apps | Reserve ~5 GiB of the 16 GB unified memory |
| Docker VM | 4 GiB cap, 3–4 vCPUs. Start with at most ~1.5 GiB for one broker, 512 MiB for PostgreSQL and 768 MiB for optional observability. Verify resource limits and the minimum broker settings before claiming the profile fits. |
| Native control plane | ~1.5–2 GiB total for API, MLflow, orchestration and UI under the demo workload. Run command-driven jobs and skip unused UIs. |
| CPU training | 2–4 threads, target ≤2 GiB incremental RSS. Run while Ollama is unloaded. |
| Ollama | One Qwen3 4B request, cap context at 4K tokens, allow ~4 GiB incremental host memory for weights and overhead. Stop optional UI and monitoring profiles if needed. |
| Storage | Target ≤18 GiB total including up to 8 GiB for VM/images, 4 GiB for model/cache, 3 GiB for Python/frontend and 3 GiB for Parquet, artifacts and logs. Recheck free space before image/model pulls. |
| Benchmark scope | 3 stations × 90 days of hourly events, fixed seeds, 3 repeated runs after 1 warm-up, plus one cold-start observation. Report wall time, p50/p95 latency under specified concurrency and request count, peak process RSS, VM settings, swap and footprint. Record failures and measured variance. |

## Acceptance gates by layer

| Layer | Planned work and paths | Acceptance evidence |
| --- | --- | --- |
| 0 · Foundation | Python project and CLI package, typed settings and wire contracts, JSON logging, dev hooks and lock, CI, optional streaming and metadata profiles, and foundational docs and ADRs. Files include `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `.github/workflows/ci.yml`, `src/aerosentinel/`, `tests/`, and the listed root docs. | Fresh locked sync on 3.12. CLI starts without network or services. Tests cover settings, contracts and logging. Pre-commit and Ruff pass. The Compose configuration resolves and pinned image indexes include Linux arm64. Tracker distinguishes completed work from future scope. |
| 1 · Ingestion | `ingestion/`, replay CLI, fixtures, broker profile and contract tests. Add source attribution and document event-time, ingest-time and checkpoint semantics. | Replay a fixed mixed fixture in batch and through the broker. Match the set of accepted and quarantined records. Redeliver after an injected crash between storage commit and offset acknowledgement and preserve one canonical event per identity. Test finite retries and out-of-order delivery. |
| 2 · Lake and features | `lake/`, Polars and Pandera validation, local Parquet manifests, DuckDB checks and one point-in-time feature builder. | Fixture contains duplicate, late, missing, conflicting and malformed input. Rebuild yields stable logical rows and lineage for the same inputs. Quarantine reasons are queryable. Interrupted materialization preserves previous committed data. A future-value perturbation never alters prior features. |
| 3 · Forecasting | `forecasting/`, fit and forecast CLI, persistence, daily seasonal-naive and one scikit-learn regressor. | Chronological folds and target-time assertions pass. Same configuration reproduces predictions within a declared tolerance. Report MAE/RMSE, coverage and station metrics on shared keys. Test no-history behavior and train/serve feature parity. A candidate may lose to a baseline. |
| 4 · MLOps and orchestration | `orchestration/`, local Dagster jobs, MLflow registry, PostgreSQL roles and artifacts. | One execution materializes and logs dataset digest, parameters, metrics, seed, signature and immutable model version. Load that version in a fresh process and match recorded fixture predictions. Repeated job requests have observable idempotency and retain their lineage. |
| 5 · Detection | `monitoring/`, windows, incidents, optional Evidently report adapter. | Seed each of the seven incident classifications listed below, including zero and partial label coverage. Evaluate stable and shifted controls. Confirm persistent-window thresholds and idempotent incident updates. Each incident records evidence identifiers, rule version and time window. |
| 6 · Investigation | `investigation/`, one CrewAI Flow with a bounded crew/task, MCP stdio tools, schema validator and evidence-backed report. | Offline scenarios cover valid output, invented evidence reference, malformed output, timeout and hostile instructions in untrusted evidence. Record inconclusive status on invalid or unavailable evidence. A native Ollama run produces machine-validated references to returned evidence with no lifecycle writes. |
| 7 · Recovery and governance | `governance/`, approval record, policy, challenger comparison, executor and rollback runbook. Use PostgreSQL for the request ledger and deployment pointer. Read incident evidence from the Layer 5 SQLite history. | Approve/evaluate a candidate, reject an ineligible or underperforming challenger, promote an eligible candidate, and roll back to the tested previous version. Reject stale, missing or repeated approval misuse. Inject failure after pointer commit and show serving state stays consistent and alias reconciliation is retryable. |
| 8 · API and operational DB | `api/`, PostgreSQL migrations and least-privilege roles, serving, incidents, evidence, authorization and health endpoints. | Migrations work on a blank DB and retain state after restart. Contract tests verify model attribution, validation failures, liveness/readiness, unauthorized requests and idempotent retries. An integration smoke forecasts through the active immutable model version. |
| 9 · Control center | `web/`, typed API client, health, charts, incidents/evidence, and model decisions. | Clean `npm ci`, type checking and production build succeed. A fixture browser walkthrough opens an incident, follows evidence and shows a promotion/rollback in history. Include loading, empty and failed request states. Governed actions use the same authenticated API path. |
| 10 · Observability | `infra/`, container profiles, structured logs, OTel context propagation, Prometheus and optional Grafana dashboards. | Fresh ARM64 Compose smoke validates service health and optional profiles. One replayed incident correlates logs and spans through a shared ID. Prometheus observes request latency, ingest lag and incident counts with bounded cardinality. Exercise a missing dependency and confirm readiness reflects it. |
| 11 · Validation and release docs | `tests/system/`, benchmark harness, recovery runbooks and refreshed README, TESTING, BENCHMARKS and interview guide. | Script clean start through replay, prediction, incident, investigation, rejected candidate, approved promotion and verified rollback. Run applicable local unit, lint, integration and UI checks and record raw results with versions and commands. Demonstrate missing-data and restart recovery. Publish measured resource use and known limits in repo docs. |

Incident types are data quality failure, feature drift, prediction drift, confirmed performance degradation, suspected concept drift, infrastructure failure, and insufficient evidence. Missing labels preclude a confirmed performance conclusion. Concept drift remains a hypothesis with references to supporting and competing evidence. Drift-only alerts can request investigation. A governed retraining request requires validated data, evidence and explicit approval, with policy checking again before promotion.

## Defer by default

Defer object storage, schema registry, Redpanda Console, hosted dashboards, dedicated feature store, vector databases, multi-agent teams, distributed training, extensive Optuna searches, SHAP dashboards, Testcontainers, Kubernetes and automatic retraining schedules. Keep Grafana and an OTLP collector in an opt-in profile if measured headroom permits. Add XGBoost only as a challenger when the scikit-learn path can already train and serve. Avoid locking the entire proposed stack up front.

## Layer 0 preflight decision

Create the new local Git repository, adopt Apache-2.0 for the application code, pin Python 3.12, and implement a small `aerosentinel doctor` command with validated local configuration. Check the environment through Git, uv and Python. Keep the default workspace out of version control. Layer 0 introduces optional definitions for future services and no Python service dependencies or dataset downloads. Document planning estimates separately from benchmark results and write one local architecture ADR plus a bootstrap runbook. Stop at Layer 0 after reporting the checks.
