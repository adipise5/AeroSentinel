# Architecture

## Delhi PM2.5 workflow

```mermaid
flowchart LR
    A["OpenAQ archive"] --> P["Checksummed Delhi Parquet snapshot"]
    P --> E["Point-in-time persistence evaluation"]
    API["OpenAQ API v3"] --> S["Delhi SQLite measurement journal"]
    S --> F["One-hour gradient boosting or persistence fallback"]
    P --> D["Authenticated Delhi dashboard API"]
    E --> D
    F --> D
    D --> W["Next.js Delhi Control Center"]
```

The Delhi workflow is the primary use case. It pins ten station and sensor pairs and uses PM2.5 concentration in µg/m³. The archive snapshot and live journal are separate so that archived values cannot enter an issued live forecast as if they had already arrived. The CLI owns backfill and polling. An authenticated read-only endpoint serves both sources to the Control Center. The API schedules as-of forecasts and pairs immutable issued estimates with mature station-hour labels. Live mode displays recorded forecasts and live error metrics, and archive mode displays historical forecast pairs alongside the benchmark for the matching snapshot. The Delhi release ledger pins the approved local gradient booster. Serving falls back to persistence by station when model inputs or inference are unavailable. Delhi uses a separate ledger from the platform’s MLflow governance workflow. See the [Delhi runbook](docs/runbooks/0014-delhi-openaq.md). The layers below describe the earlier platform validation paths.


## Layer 0 repository

```text
src/aerosentinel/       Installed Python package
  cli.py                Diagnostic console entry point
  config.py             Environment validation
  contracts.py          Versioned payload contracts
  logging.py            JSON log formatting and logger setup
tests/                  CLI, configuration, contracts and logging tests
infra/compose.yaml      Opt-in development service profiles
docs/adr/               Architecture decisions
docs/runbooks/          Local bootstrap and recovery guidance
.github/workflows/      Linux and macOS checks
```

The monorepo starts with one Python distribution, one locked dependency graph and one application namespace. Add modules with the layers that use them.

```mermaid
flowchart LR
    U["Terminal"] --> C["aerosentinel doctor"]
    S["Environment → Settings"] --> C
    P["Installed package and Python runtime"] --> C
    C --> O["Diagnostic JSON on stdout"]
    C --> L["Application JSON logs on stderr"]
```

Settings read the process environment with the `AEROSENTINEL_` prefix. The CLI validates the workspace path and logging level and returns status 2 when configuration fails. A valid config produces a read-only diagnostic. `.env.example` documents inputs. Python settings consume exported values. Compose can also read the example or a local file through `--env-file`.

## Shared interfaces

| Contract | Layer 0 guarantees |
| --- | --- |
| Observation event | Source plus event ID identifies an observation across retries. Entity, event time, ingestion time and nullable numeric measurements are explicit. |
| Prediction | A target occurs after issuance. Model name and positive concrete registry version are carried with the forecast. |
| Incident | Seven incident categories, a half-open time window, rule version and a list of evidence IDs. An empty evidence list can represent insufficient evidence. |
| Model metadata | Concrete model reference, training run ID and time, dataset and feature versions, artifact SHA-256 digest and finite evaluation metrics. |

Top-level payloads use schema version 1 and reject unknown fields. Aware timestamps normalize to UTC. These validators enforce wire invariants. Feature availability, units, deduplication, incident thresholds and promotion eligibility are policies for the layers consuming these contracts.

## Optional services

`streaming` defines a single Redpanda broker, with a host listener on loopback and a separate Docker network listener. `metadata` defines one PostgreSQL instance with a file-backed bootstrap password. Both services have health checks, named volumes, resource limits and pinned multi-platform image indexes. The Python foundation has no dependency on either service. See the [runbook](docs/runbooks/0001-local-bootstrap.md) for service setup and [ADR 0002](docs/adr/0002-wire-contracts-and-local-profiles.md) for tradeoffs.

The [roadmap](ROADMAP.md#planned-service-dependencies) describes future application processes and governance boundaries.

## Layer 1 historical ingestion

```mermaid
flowchart LR
    U["UCI archive and provenance"] --> V["Checksum and station CSV merge"]
    V -->|Historical replay| P["Kafka producer with delivery reports"]
    P --> K["Redpanda observations v1"]
    K --> C["Consumer validation"]
    V -->|Batch| C2["Local validation"]
    C2 --> S["SQLite inbox and quarantine"]
    C --> S
    C -->|Rejected and persisted| D["Redpanda DLQ v1"]
    S --> A["Synchronous offset acknowledgement"]
    D --> A
    C --> M["Optional loopback Prometheus metrics"]
```

The consumer stores accepted observations and rejections before moving offsets. Rejections also require a successful DLQ delivery report. Source-scoped IDs identify canonical observations and exclude replay ingestion time from the duplicate fingerprint. A stale historical event remains admissible even after newer arrivals. The SQLite inbox is a local ingestion boundary and precedes the Layer 2 Parquet lake. See [ADR 0003](docs/adr/0003-historical-ingestion.md).

## Layer 2 Medallion lake

```mermaid
flowchart LR
    I["Layer 1 receipt journal"] --> B["Bronze raw Parquet"]
    B --> S["Silver validated observations"]
    B --> Q["Silver quarantine and quality counts"]
    S --> G["Gold features at forecast origin"]
    S --> L["Gold labels at target hour"]
    B --> M["Checksummed snapshot manifest"]
    Q --> M
    S --> M
    G --> M
    L --> M
    M --> V["DuckDB Parquet verification"]
```

The build uses a consistent SQLite read snapshot and publishes content-addressed Parquet via local S3. Gold features and labels share a station and origin key. Each feature requires an eligible observation time and a matching availability cutoff. See [ADR 0004](docs/adr/0004-medallion-lake.md).

## Layer 3 forecasting

The forecast experiment reads checksummed Gold features and labels. The CLI freezes model selection, Optuna results and local fitted artifacts before the test audit. See [ADR 0005](docs/adr/0005-forecast-experiment.md) for the split and preprocessing contract.

## Layer 4 lifecycle

Dagster reads a pinned Gold manifest and calls the existing forecast experiment. The asset graph links external Bronze, Silver, Gold features and Gold labels to manifest verification, training, development evaluation and candidate registration. MLflow records configurations, metrics and model versions in PostgreSQL and reads or writes model artifacts through local S3. Dagster uses its own PostgreSQL database for operational history. The training path can publish a verified challenger. An explicit operator bootstrap initializes the champion alias. [Lifecycle graph and operations](docs/runbooks/0005-model-lifecycle.md)

## Layer 5 model monitoring

Monitoring reads prediction receipts, station observations and delayed ground truth for a concrete model version. Independent rules compare chronological reference and operational windows. The incident state machine writes checksummed evidence, severity, transitions and cooldown-controlled alerts in one local SQLite transaction. Evidently snapshots supplement the deterministic tests. See [ADR 0007](docs/adr/0007-windowed-monitoring.md).

## Layer 6 incident investigation

A read-only MCP stdio server projects opening-incident evidence into typed facts. A local Ollama adapter can make bounded, incident-scoped tool calls and produce structured proposals for a single Crew or a three-role CrewAI Flow. The validation gate checks evidence support and constructs an advisory Pydantic report. The deterministic option uses the same opening evidence and validation vocabulary. [Investigation boundaries](docs/adr/0008-read-only-investigation.md)

```mermaid
flowchart LR
    I["Layer 5 incident and opening evidence"] --> M["Read-only MCP tool server"]
    M --> R["Deterministic rules"]
    M --> O["Loopback Ollama adapter"]
    O --> S["Single Incident Commander Crew"]
    O --> F["CrewAI Flow with Data, ML and Commander roles"]
    R --> V["Evidence and recommendation validation"]
    S --> V
    F --> V
    V --> A["Advisory incident report"]
```


## Layer 7 governed recovery

```mermaid
flowchart LR
    M["Layer 5 incident and opening evidence"] --> R["Recovery request and deterministic authorization"]
    A["Layer 6 advisory report"] -. "Audit context" .-> R
    R --> G["PostgreSQL request ledger"]
    H["Local operator approval"] --> G
    G --> E["Dagster retraining or paired offline shadow"]
    E --> G
    G --> D["Atomic version, digest and generation"]
    D --> V["Verified model resolution"]
    D --> L["Retryable MLflow champion reconciliation"]
```

The incident lifecycle is `open → acknowledged → resolved`, with direct resolution allowed after healthy monitoring windows. Recovery has its own lifecycle. A request moves from `requested` through `approved` when human authorization is required, then through `running` to `queued`, `completed`, `rejected` or `failed`. A stale generation or ineligible activation can go directly to `rejected` before external work. A release leaves incident state with the monitor.

Version selection reads the committed deployment row and loads the exact digest. Promotion keeps the previous model and increments the generation in the same transaction as the decision and audit event. Alias reconciliation follows separately. [ADR 0009](docs/adr/0009-controlled-recovery.md)


## Layer 8 private operations API

```mermaid
flowchart LR
    C["Local user or client"] --> A["FastAPI roles and validated HTTP contracts"]
    A --> F["Gold feature lookup and verified model resolution"]
    F --> D["PostgreSQL operations metadata"]
    A --> I["Read-only monitoring history and evidence"]
    A --> D
    D --> W["Local durable job worker"]
    W --> G["Layer 7 recovery and human approval checks"]
    W --> E["Layer 6 advisory investigation"]
    G --> M["MLflow and Dagster"]
```

The worker owns long-running operations. Requests and approvals are persisted before work begins. The operations database stores API jobs and prediction attribution, while verified monitoring history, registry versions, and release decisions remain in their source stores. [ADR 0010](docs/adr/0010-private-operations-api.md)


## Layer 9 control center

```mermaid
flowchart LR
    B["Local browser"] --> W["Next.js Control Center"]
    W --> A["Loopback FastAPI"]
    A --> P["Forecast and job metadata"]
    A --> R["MLflow and governed release ledger"]
    A --> E["Checksummed Gold and monitoring evidence"]
    A --> C["Optional consumer exporter"]
    P --> S["Worker's isolated simulation database"]
```

The UI presents operational evidence and historical replay forecasts with source context. A simulation job creates a temporary monitoring database and reports its measured outcomes separately. [ADR 0011](docs/adr/0011-local-control-center.md)


## Layer 10 local infrastructure and telemetry

```mermaid
flowchart LR
    H["Browser and API"] --> J["Durable operations jobs"]
    J --> W["Worker and Dagster"]
    R["Kafka replay producer"] --> K["Redpanda"] --> C["Consumer and SQLite inbox"]
    H --> O["OpenTelemetry Collector"]
    R --> O
    C --> O
    W --> O
    O --> T["Jaeger"]
    K --> P["Prometheus"]
    C --> P
    H --> P
    W --> P
    P --> G["Grafana"]
    T --> G
```

The minimal profile runs PostgreSQL and SeaweedFS. The demo profile adds the Python processes, web UI, Redpanda, and local telemetry. Kafka and the durable API queue both carry trace context. Metrics aggregate bounded dimensions, while logs and trace records retain individual correlation IDs. [Decision record](docs/adr/0012-local-telemetry-and-container-profiles.md) · [AWS migration design](docs/aws-migration.md)

## Layer 11 release view

The [final architecture diagram](docs/FINAL_ARCHITECTURE.md) connects the data, serving, recovery, and telemetry paths. The [release audit](docs/RELEASE_AUDIT.md) records the tested boundaries and remaining risks.
