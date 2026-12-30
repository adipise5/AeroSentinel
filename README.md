# AeroSentinel

**A local ML reliability platform that takes a PM2.5 forecast from ingestion to an audited model release.**

AeroSentinel replays historical air-quality observations, builds point-in-time features, and forecasts PM2.5 one hour ahead. It monitors data quality, drift, and forecast error as labels arrive. When a fault opens an incident, operators can inspect the evidence, request recovery, and review a challenger before approval. The project runs locally on Apple Silicon and uses Ollama for optional LLM diagnosis.

[Quick start](#quick-start) · [Architecture](#architecture) · [Measured results](#measured-results) · [Five-minute demo](docs/portfolio/DEMO.md)

![AeroSentinel Control Center showing PM2.5 forecasts, service health, and incident status during a local validation run](docs/assets/control-center.png)

*Control Center during local validation with historical UCI forecasts and a controlled incident.*

## What the platform does

1. **Ingest and validate.** Batch ingestion and Redpanda replay feed a durable receipt journal. The consumer handles duplicates, late events, retries, and dead-letter records.
2. **Build and evaluate.** Polars and Pandera turn raw receipts into versioned Parquet snapshots. Dagster runs chronological training, and MLflow records experiments and artifacts. Persistence, seasonal naïve, linear regression, Random Forest, and XGBoost are compared on the same data.
3. **Detect and investigate.** Monitoring distinguishes data quality, distribution drift, and confirmed forecast degradation using delayed labels. A read-only MCP interface supplies evidence to rule-based, single-agent, or CrewAI investigations.
4. **Recover under policy.** PostgreSQL records recovery requests, approvals, and the active model version and digest. Promotion requires a passing shadow evaluation and explicit approval. Rollback restores a verified previous version.
5. **Operate locally.** FastAPI and a separate worker serve forecasts and run durable jobs. The Control Center shows system health, experiments, incidents, and recovery history. Failure simulations use an isolated monitoring store.

## Architecture

```mermaid
flowchart LR
    U["UCI observations"] --> K["Batch ingestion or Redpanda replay"]
    K --> B["SQLite receipt journal and dead-letter handling"]
    B --> L["Bronze → Silver → Gold Parquet on SeaweedFS"]
    L --> D["Dagster training and evaluation"]
    D --> M["MLflow runs, registry and model artifacts"]
    M --> R["PostgreSQL release ledger and active model"]
    L --> A["FastAPI forecast and operations API"]
    R --> A
    A --> W["Durable job worker"]
    W --> R
    A --> C["Next.js Control Center"]
    E["Telemetry and mature labels"] --> I["Monitor and incident evidence"]
    I --> A
    I --> G["MCP diagnosis and advisory reports"]
    G --> W
    K & A & W --> T["OpenTelemetry, Prometheus, Grafana and Jaeger"]
```

Gold stores features and labels separately. Training uses only data available at each cutoff, and the release gate evaluates both models on a later window. The serving API reads Gold features and attributes each prediction to a concrete model version and package digest. Agents can recommend an action. The deterministic recovery engine checks evidence, approval, and deployment generation before a model changes.

[Full architecture and contracts](docs/FINAL_ARCHITECTURE.md) · [Architecture decisions](docs/adr/) · [Recovery policy](docs/runbooks/0008-governed-recovery.md)

## Quick start

### Check the project

Use Python 3.12 with uv. For the web app, use Node.js 22 or 24 and npm. Docker Compose v2 is required for the local services.

```sh
git clone https://github.com/adipise5/AeroSentinel.git
cd AeroSentinel
uv sync --locked
uv run --locked aerosentinel doctor
uv run --locked pytest -q
```

The default test command skips integration cases whose services are unavailable. The [release validation runbook](docs/runbooks/0012-release-validation.md) explains how to enable them and reproduce the benchmarks.

### Start the local demo

```sh
(
  umask 077
  mkdir -p .aerosentinel/secrets
  test -s .aerosentinel/secrets/postgres_password ||
    openssl rand -hex 32 > .aerosentinel/secrets/postgres_password
)
docker compose -f infra/compose.yaml --profile demo up -d --build --wait
```

| Service | Local address |
| --- | --- |
| Control Center | http://127.0.0.1:3000 |
| Operations API | http://127.0.0.1:8080 |
| Grafana | http://127.0.0.1:13000 |
| Prometheus | http://127.0.0.1:19090 |
| Jaeger | http://127.0.0.1:16686 |

The first startup creates the operational database and local API keys. Follow the [demo seeding instructions](docs/runbooks/0011-local-infrastructure.md#seed-real-replay-data-and-a-champion) to replay UCI data, train a model, and initialize the champion. The Control Center opens before model seeding. API readiness requires a verified champion. Use the `minimal` profile to run only PostgreSQL and SeaweedFS. The rule-based path runs without Ollama.

## Measured results

| Check | Observed result |
| --- | --- |
| Forecasting | Persistence won on validation MAE and scored **12.54 MAE / 22.19 RMSE µg/m³** on **1,292 held-out forecasts** across three Beijing stations. |
| Incident detection | **60 of 60 expected incidents** detected with **3 false openings** across **585 controlled windows**. Precision was **95.24%**. |
| Diagnosis | Rules, one agent, and CrewAI each scored **6/6** on matched cases. Median diagnosis took **1.19 s**, **12.50 s**, and **22.05 s**, respectively. Rules remain the default. |
| Governance | **5 of 5** controlled promotion decisions matched expectations. A real later-window comparison of two persistence versions tied, and the gate kept the champion. |
| System validation | **111 tests passed** with no skips in the full local suite. The Compose smoke served **24 attributed forecasts** at **38.54 ms HTTP p95**. |

[Benchmark methods, raw evidence, and all 16 scenarios](docs/experiments/layer11.md) · [Apple Silicon resource measurements](BENCHMARKS.md#layer-10-local-docker-resource-consumption)

## Repository guide

| Path | Contents |
| --- | --- |
| [`src/aerosentinel/`](src/aerosentinel/) | Ingestion, lake, forecasting, model lifecycle, monitoring, investigation, recovery, and API |
| [`web/`](web/) | Next.js, TypeScript, Tailwind CSS, and shadcn/ui Control Center |
| [`infra/`](infra/) | Compose profiles, ARM64-compatible images, telemetry configuration, and dashboards |
| [`tests/`](tests/) | Unit, service integration, and release validation tests |
| [`docs/`](docs/) | Architecture, operational runbooks, measured experiments, and portfolio material |

**Project status.** AeroSentinel is a validated local prototype. Live sensor acquisition, online traffic splitting, multi-host failover, and AWS deployment remain undemonstrated. The Python advisory scan has open findings. See the [release audit](docs/RELEASE_AUDIT.md) and [AWS migration design](docs/aws-migration.md).

**Data and license.** The first use case uses the [UCI Beijing Multi-Site Air Quality dataset](https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data). Application code is licensed under [Apache 2.0](LICENSE).
