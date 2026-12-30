# Runbook · Delhi PM2.5 backfill and live collection

Run from the repository root with uv and Python 3.12. The Delhi workflow uses `.aerosentinel/delhi` under the configured `AEROSENTINEL_WORKSPACE_DIR`. It uses the [OpenAQ public archive](https://docs.openaq.org/aws/about) for historical data and the [OpenAQ v3 sensor measurement endpoint](https://docs.openaq.org/api/operations/sensor_measurements_get_v3_sensors__sensors_id__measurements_get) for current observations.

## Reproduce the archive benchmark

```sh
uv sync --locked
uv run --locked aerosentinel delhi backfill --start 2026-09-01 --end 2026-12-01
uv run --locked aerosentinel delhi evaluate --start 2026-11-01T00:00Z --end 2026-12-01T00:00Z
```

All end dates are exclusive. The backfill caches the raw gzip files, writes a checksummed Parquet snapshot, and publishes `backfill.json` after the snapshot is complete. The evaluator verifies the Parquet digest and writes `baseline.json`. Retain both the manifest and raw cache to repeat a specific run if the upstream files change. See the [station-level results](../experiments/delhi-openaq.md).

## Collect recent observations and issue a forecast

Get a free OpenAQ API key and set `AEROSENTINEL_OPENAQ_API_KEY` through your shell or secret manager. The archive workflow does not need that key. Source attribution is required. [OpenAQ API terms and limits](https://docs.openaq.org/using-the-api/rate-limits)

```sh
uv run --locked aerosentinel delhi poll --lookback-hours 24
uv run --locked aerosentinel delhi predict
```

Use `delhi poll --watch` for a polling cycle followed by a 15-minute pause. Press Ctrl-C to stop it. Each poll rechecks a recent window, paginates, and returns counts for inserted, repeated, invalid, and conflicting readings. Inspect `last-poll.json` for per-station errors and latest measurement times. When resuming after an outage, increase `--lookback-hours` up to 72. Historical gaps beyond that limit belong in an archive backfill.

The local SQLite store keeps measurement time, first ingestion time, sensor ID, and PM2.5 in µg/m³. Later conflicting revisions are counted and the first reading is retained. Use `predict --origin 2026-12-30T12:00Z` to replay an issue time supported by your local collector history. The default uses the current UTC hour. Readings first received after that origin are excluded, even if they describe earlier measurements. A station with insufficient recent data returns an explicit missing forecast.

## Open the Control Center

The **Data Operations** and **Model Health** pages let you select a station and a data source. **Historical archive** shows evaluated observations and forecasts from the final archive day. **Live collection** shows local polling results, the last 24 hours of qualifying station observations, and a forecast for the next hour ending after the current issue time. The visible live view refreshes once a minute. Archive metrics appear on the **Model Registry** page. Live collection requires a user-provided API key.

**Host setup.** Start the operational API and Next.js using the [operations API runbook](0009-operations-api.md) and the [Control Center runbook](0010-control-center.md). Keep the API and the Delhi CLI on the same `AEROSENTINEL_WORKSPACE_DIR`. Open the Control Center at `http://127.0.0.1:3000` with the default web port.

**Docker setup.** With the [Compose password file](0011-local-infrastructure.md#minimal-profile) initialized, run the Delhi CLI inside the API container so both use the same state volume.

```sh
docker compose -f infra/compose.yaml --profile demo up -d --build --wait web
docker compose -f infra/compose.yaml --profile demo exec -T api \
  aerosentinel delhi backfill --start 2026-09-01 --end 2026-12-01
docker compose -f infra/compose.yaml --profile demo exec -T api \
  aerosentinel delhi evaluate --start 2026-11-01T00:00Z --end 2026-12-01T00:00Z
docker compose -f infra/compose.yaml --profile demo exec -e AEROSENTINEL_OPENAQ_API_KEY api \
  aerosentinel delhi poll --watch
```

The protected `GET /v1/delhi/dashboard` accepts `station` (OpenAQ location ID) and `source` (`auto`, `live`, or `archive`). Auto mode selects live collection once the local collector reports activity. Selecting live explicitly returns an empty live view when data are unavailable. The API reads the local files and does not contact OpenAQ on a dashboard refresh. Delhi does not use the older MLflow release ledger. Its local model activation is covered below.

## Train and compare models

Use a separate archive workspace for the December held-out experiment.

```sh
AEROSENTINEL_WORKSPACE_DIR=.aerosentinel/delhi-training \
  uv run --locked aerosentinel delhi backfill --start 2026-09-01 --end 2026-12-28

AEROSENTINEL_WORKSPACE_DIR=.aerosentinel/delhi-training \
  uv run --locked aerosentinel delhi train \
  --validation-start 2026-11-01T00:00Z --test-start 2026-12-01T00:00Z \
  --end 2026-12-28T00:00Z --output .aerosentinel/delhi/training
```

For the optional local PySpark comparison, set `JAVA_HOME` to your Java 21 installation, set `SPARK_LOCAL_IP=127.0.0.1`, replace `uv run --locked` with `uv run --locked --with pyspark==4.1.2`, and add `--spark` to the train command.

The output includes `training.json`, a checksummed Parquet file of held-out estimates, and a checksummed fitted-model bundle. Open **Model Health → Compare trained models** to see the selected model and persistence overlaid with observed Delhi PM2.5. The comparison reads from the workspace of the dashboard API. Use that same workspace for `--output`. The comparison uses the precomputed test predictions. The live forecast path loads only an approved, checksummed local model bundle. See the [measured results](../experiments/delhi-model-comparison.md).

## Activate a trained model for live forecasting

From the workspace that contains `delhi/training/training.json`, use the model bundle SHA-256 in that report. Supply your local operator name for the release record.

```sh
uv run --locked aerosentinel delhi activate --sha256 MODEL_BUNDLE_SHA256 --operator OPERATOR_NAME
```

The local release check requires the selected gradient-boosting model, the expected feature contract and library version, at least 50 matched validation forecasts per station, at least 5% pooled validation MAE improvement, no pooled RMSE or station MAE regression, and a passing local inference smoke check. The check uses validation evidence. The holdout remains a separate audit. The activation records the operator, artifact and report digests, and gate evidence in `delhi/release.sqlite`. Use artifacts produced by your trusted local training workflow. The bundle contains a serialized Python estimator.

In **Model Health → Live collection**, the dashboard shows the configured model and the model that produced each forecast. Gradient boosting uses observations received by issue time and input hours ending two to six hours before issue time, matching the training feature ages. Persistence uses the newest qualifying hour within six hours when the model bundle is unavailable or the station lacks eligible model inputs. Stations with no eligible persistence input show no forecast. Data must first arrive through the OpenAQ collector.

To deliberately restore persistence for all stations, run

```sh
uv run --locked aerosentinel delhi use-persistence --operator OPERATOR_NAME
```

The next dashboard request reads the updated release without an API restart.

## Score issued live forecasts

Keep the API running with `aerosentinel-api serve` and the OpenAQ collector pointed at the same workspace. The API schedules an hourly forecast without an open browser. It records predictions in `delhi/forecast-scoring.sqlite` during the first five minutes of each UTC hour. Forecasts use only measurements and receipts known by the hour boundary. The ledger records the actual issuance time, feature hour, target hour, model, and artifact digest. A restart or repeat write cannot replace an issued station-hour forecast. If the API misses the issue window, that hour stays unissued. The CLI `delhi predict` is a preview and does not record a forecast.

A target is eligible to score three hours after it ends. The scorer matches by station and exact UTC target-hour end using live OpenAQ observations only. Each observed hour requires at least three of its four quarter-hour intervals. A qualifying label that arrives late can still score while the target is inside the seven-day scoring window. The first qualifying actual matched after maturity is frozen in the ledger. An hour without a qualified label stays unmatched. Archive forecasts and observations stay outside this ledger.

In **Model Health → Live collection**, the chart shows saved forecasts and observed hours. The **Live forecast accuracy** table shows issued and matched counts for the last seven days, grouped by model and artifact. MAE and RMSE appear once a row has at least 30 matches. The persistence fallback gets its own row.
