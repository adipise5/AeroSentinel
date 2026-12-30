# AeroSentinel

[![CI](https://github.com/adipise5/AeroSentinel/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/adipise5/AeroSentinel/actions/workflows/ci.yml)

**A local ML reliability platform that forecasts PM2.5 one hour ahead and governs what happens when forecasts degrade.**

AeroSentinel replays historical Beijing air-quality observations, builds features from data available at forecast time, and serves forecasts through an API and dashboard. It tracks data quality, drift, and forecast error as labels arrive. When an incident opens, an operator can follow the evidence through diagnosis, challenger evaluation, approval, and rollback.

[Explore the public demo](https://adipise5.github.io/AeroSentinel/) · [Five-minute local walkthrough](docs/portfolio/DEMO.md) · [How it works](#how-it-works) · [Measured results](#measured-results) · [Run locally](#run-locally)

![AeroSentinel Control Center showing service health, PM2.5 forecasts, and incident status](docs/assets/control-center.png)

*Control Center during local validation using historical UCI observations and a controlled incident.*

## What happens during an incident?

1. **Monitoring opens an incident with evidence.** A shift in feature distributions and a rise in forecast errors are tracked separately. Confirmed degradation requires ground-truth labels.
2. **Diagnosis recommends a response.** Rules provide the default diagnosis. Optional Ollama-backed agents can read incident evidence through MCP and return a cited recommendation.
3. **Release policy controls recovery.** A challenger must pass a later-window comparison, station-level checks, and artifact verification. An approval is required before the system atomically switches the active model. The previous verified version is retained for rollback.

In one validation scenario, a high-confidence recommendation called for retraining even though the evidence showed only feature drift. The recovery engine denied retraining and promotion. In a separate test with actual registered artifacts, the challenger tied the champion on 499 labeled forecasts, so the champion stayed active. [See the validation scenarios](docs/experiments/layer11.md#sixteen-executed-scenarios)

## How it works

```mermaid
flowchart TD
    U["Historical UCI observations"] --> I["Batch ingestion or Redpanda replay"]
    I --> L["Validated Bronze, Silver and Gold Parquet snapshots"]
    L --> T["Dagster training and MLflow registry"]
    L --> S["FastAPI forecast service"]
    S --> O["Monitoring with observations and delayed labels"]
    O --> D["Incident evidence and advisory diagnosis"]
    H["Operator approval"] --> G["PostgreSQL release ledger and policy gate"]
    D -.-> G
    T --> G
    G -->|"Verified active model"| S
    S --> W["Next.js Control Center"]
    O --> W
```

The data platform uses Polars and Pandera for validation and transformation, DuckDB for local query workloads, and SeaweedFS for S3-compatible snapshot storage. Feature snapshots and labels are separate. Development folds, the held-out test period, and the later release window each serve a distinct purpose. Every forecast records its model version and artifact digest. OpenTelemetry, Prometheus, Grafana, and Jaeger expose what happened across the services. [Architecture and correctness contracts](docs/FINAL_ARCHITECTURE.md)

## Measured results

| Question | What the validation showed |
| --- | --- |
| Which model won? | **Persistence** had the lowest validation MAE among five candidates. It scored **12.54 MAE** and **22.19 RMSE** in µg/m³ on **1,292 held-out forecasts** across three Beijing stations. |
| How well did detection work? | Monitoring caught **60 of 60 expected incidents** and opened **3 false alerts** across **585 controlled windows**, for **95.24% precision**. |
| Did agents improve diagnosis? | Rules, a single agent, and CrewAI each got **6/6** matched cases correct. Median times were **1.19 s**, **12.50 s**, and **22.05 s**, respectively. Rules remain the default. |
| Did the release policy behave as expected? | **5 of 5** controlled promotion outcomes matched expectations. The actual registry comparison rejected a tie. |
| What ran end to end? | **111 local tests passed with zero skips**. The Compose smoke test served **24 model-attributed forecasts** at **38.54 ms p95 HTTP latency**. |

These measurements come from replay and controlled experiments on Apple Silicon. [Benchmark methods and scenario results](docs/experiments/layer11.md) · [Local resource measurements](BENCHMARKS.md#layer-10-local-docker-resource-consumption)

## Run locally

The full demo uses Docker Compose v2. It runs on one machine and needs no paid API. Ollama is optional for the agent comparison.

```sh
git clone https://github.com/adipise5/AeroSentinel.git
cd AeroSentinel
(
  umask 077
  mkdir -p .aerosentinel/secrets
  test -s .aerosentinel/secrets/postgres_password ||
    openssl rand -hex 32 > .aerosentinel/secrets/postgres_password
)
docker compose -f infra/compose.yaml --profile demo up -d --build --wait
```

Open the [Control Center](http://127.0.0.1:3000). To populate it with real replay data, follow the [demo seeding guide](docs/runbooks/0011-local-infrastructure.md#seed-real-replay-data-and-a-champion) to replay UCI observations, build Gold features, and initialize a champion. The API becomes ready after the champion and its data are available.

To check the Python project without starting the full stack, use [uv](https://docs.astral.sh/uv/) and Python 3.12 from the repository root.

```sh
uv sync --locked
uv run --locked aerosentinel doctor
uv run --locked pytest -q
```

Tests that require local services are skipped when their prerequisites are absent. [Full integration test and benchmark instructions](docs/runbooks/0012-release-validation.md)

## Explore the repository

| Start here | What you’ll find |
| --- | --- |
| [Backend](src/aerosentinel/) | Ingestion, snapshot building, forecasting, monitoring, governed recovery, and API |
| [Control Center](web/) | Next.js and TypeScript UI for models, incidents, recovery jobs, and isolated simulations |
| [Infrastructure](infra/) | Local Compose profiles, service configuration, metrics, and dashboards |
| [Tests](tests/) | Unit, integration, and release validation coverage |
| [Architecture decisions](docs/adr/) · [Runbooks](docs/runbooks/) | Design rationale and instructions for operating the local stack |

**Scope.** AeroSentinel is a validated single-machine prototype. It uses historical replay with simulated arrival times, and its forecast evaluation covers three stations and one season. Live sensor integration, online traffic splitting, multi-host failover, and production deployment are outside the demonstrated scope. The dependency audit currently has one documented temporary exception. [Release limitations](docs/RELEASE_AUDIT.md) · [Dependency audit](docs/runbooks/0013-dependency-audit.md)

**Data and license.** AeroSentinel uses the [UCI Beijing Multi-Site Air Quality dataset](https://archive.ics.uci.edu/dataset/501/beijing+multi+site+air+quality+data). Application code is licensed under [Apache 2.0](LICENSE).
