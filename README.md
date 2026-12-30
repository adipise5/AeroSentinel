# AeroSentinel

[![CI](https://github.com/adipise5/AeroSentinel/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/adipise5/AeroSentinel/actions/workflows/ci.yml)

**A local ML reliability platform for one-hour-ahead PM2.5 forecasting in Delhi, India.**

AeroSentinel collects OpenAQ measurements from ten Delhi monitoring stations, evaluates forecasting models on chronological data, and serves an approved model through a local dashboard. Each live forecast identifies the model that produced it. If gradient boosting cannot run for a station, the service uses persistence when a recent observation is available.

[Measured results](#measured-results) · [Architecture](#architecture) · [Reproduce the benchmark](#reproduce-the-benchmark) · [Run the dashboard](#run-the-dashboard)

![AeroSentinel Control Center showing Anand Vihar's December holdout forecasts, observed PM2.5, and the five-model benchmark](docs/screenshots/delhi-model-comparison.png)

*Actual Control Center screenshot. The chart compares archived observations, persistence, and gradient boosting at Anand Vihar. The table reports the December holdout. The live accuracy panel uses separately recorded forecasts and publishes errors after enough matches.*

## Measured results

Gradient boosting reduced **mean absolute error (MAE) by 17.9%** against persistence on **4,207 held-out forecasts** across ten Delhi stations. It lowered MAE at every station. In Anand Vihar, MAE fell from **33.85 to 29.01 µg/m³** on **437 forecasts**. An independent refit reproduced the benchmark scores.

| Model | November validation MAE | December test MAE | December test RMSE |
| --- | ---: | ---: | ---: |
| Persistence | 52.43 | 40.12 | 59.11 |
| Seasonal naïve | 58.40 | 44.58 | 64.09 |
| Autoregressive ridge | 46.06 | 33.80 | 49.92 |
| PySpark autoregressive ridge | 45.89 | 33.76 | 49.87 |
| Histogram gradient boosting | **45.01** | **32.95** | **49.76** |

MAE and root mean squared error (RMSE) are in µg/m³. All five models scored the same December targets. The evaluation used a **simulated 120-minute reporting delay**. The archive had gaps, and the last scored target was on December 25, 2026. [Full protocol, station scores, and high-pollution slice](docs/experiments/delhi-model-comparison.md)

| Evidence | Verified result |
| --- | --- |
| Historical data | **89,371** validated PM2.5 measurements from ten Delhi stations in the training archive |
| Live ingestion | The first successful poll stored **2,280 readings** from all ten stations with **zero station failures** |
| Local checks | **99 Python tests passed**, with 26 service-dependent tests skipped in the default run. Frontend lint, type checks, production build, and desktop and mobile browser checks passed. |

## Architecture

```mermaid
flowchart LR
    H["OpenAQ archive"] --> P["Checksummed Parquet snapshot"]
    P --> E["Chronological training and validation"]
    E --> G["Local release checks and approval"]
    E --> B["Held-out benchmark"]
    L["OpenAQ API v3"] --> C["Periodic collector"]
    C --> S["SQLite measurement journal"]
    S --> F["Point-in-time one-hour forecast"]
    G --> F
    F --> R["Issued forecasts and delayed actuals"]
    S --> R
    R --> A["FastAPI read-only dashboard endpoint"]
    B --> A
    A --> W["Next.js Control Center"]
```

- **Data lineage.** The archive records source checksums and station identifiers. Live polling rechecks a recent window, deduplicates readings, and stores measurement time separately from first receipt time.
- **Forecasting.** Polars builds station-hour inputs and point-in-time lags. Scikit-learn trains ridge and gradient boosting. PySpark runs locally as an optional ridge comparator. The API does not need Spark to serve forecasts.
- **Release control.** November validation MAE selected the model. Activation checks overall improvement, station-level regression, artifact integrity, and inference before recording approval. The December test stays separate. The dashboard shows the serving model and any fallback reason.
- **Live scoring.** The API scheduler saves forecasts at each UTC hour and matches them with delayed OpenAQ observations. The dashboard reports seven-day MAE and RMSE after 30 matches per model and artifact.
- **Operator views.** Data Operations shows collection status and raw readings. Model Health separates live forecasts from archive evaluation. Model Comparison overlays the selected model, persistence, and observed values on matched test targets.

[Architecture and boundaries](ARCHITECTURE.md) · [Delhi operating runbook](docs/runbooks/0014-delhi-openaq.md)

## Reproduce the benchmark

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). The public archive needs no key. This example trains the local models and generates the dashboard comparison artifacts.

```sh
git clone https://github.com/adipise5/AeroSentinel.git
cd AeroSentinel
uv sync --locked

AEROSENTINEL_WORKSPACE_DIR=.aerosentinel/delhi-training \
  uv run --locked aerosentinel delhi backfill --start 2026-09-01 --end 2026-12-28

AEROSENTINEL_WORKSPACE_DIR=.aerosentinel/delhi-training \
  uv run --locked aerosentinel delhi train \
  --validation-start 2026-11-01T00:00Z --test-start 2026-12-01T00:00Z \
  --end 2026-12-28T00:00Z --output .aerosentinel/delhi/training
```

The September–October training rows, November validation rows, and December test rows are chronological. Add the optional PySpark run to reproduce the fifth model. [PySpark, training artifacts, and activation](docs/runbooks/0014-delhi-openaq.md#train-and-compare-models)

## Run the dashboard

Follow the [local Control Center setup](docs/runbooks/0014-delhi-openaq.md#open-the-control-center) to run FastAPI and Next.js with the same data workspace. The default address is [http://127.0.0.1:3000](http://127.0.0.1:3000).

- **Historical archive.** Run the backfill and benchmark to explore archived readings and model comparisons.
- **Live collection.** Set `AEROSENTINEL_OPENAQ_API_KEY` in the collector’s environment, then run `uv run --locked aerosentinel delhi poll --watch`. Live forecasts use only readings received by the issue time. A station with too little eligible data displays no forecast.

## Project scope

AeroSentinel is a single-machine prototype. The December archive demonstrates forecast accuracy under a reporting-delay assumption. The OpenAQ collector and local model activation cover live ingestion and serving. The live scorer reports results once the matched sample reaches its threshold. Broader seasonal performance and multi-host operation remain unmeasured. The Delhi release ledger is local. The MLflow release workflow and incident monitoring are outside the Delhi deployment.

| Start here | What you’ll find |
| --- | --- |
| [Delhi backend](src/aerosentinel/delhi/) | Collection, feature engineering, training, and release checks |
| [Control Center](web/) | Next.js dashboard for observations, forecasts, and benchmark comparisons |
| [Tests](tests/) | Point-in-time checks, API authentication, release validation, and fallback tests |
| [Runbooks](docs/runbooks/) · [Architecture decisions](docs/adr/) | Reproduction steps and design rationale |

**Data and license.** Delhi observations are provided by CPCB through [OpenAQ](https://openaq.org/). Application code is licensed under [Apache 2.0](LICENSE).
