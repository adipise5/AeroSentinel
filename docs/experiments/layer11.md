# Layer 11 system validation and benchmark

The release candidate passed **111 tests with zero skips** in **70.61 seconds** on Apple Silicon. The fresh validation combined the locked host runtime, real local Docker services, replayed UCI observations, a live Qwen3.5 4B comparison, and controlled failures. [Machine-readable results](layer11-results.json)

## Forecasting and the real release gate

The five-model evaluation reproduced the prior MAE and RMSE within floating-point tolerance. Selection used development data only. Both runs used the pinned three-station Gold manifest, one-hour forecast horizon, six tuning trials per tree model, and the same 1,292 labels on the March 14–April 1, 2014 UTC test window.

| Model | Fresh test MAE (µg/m³) | Fresh test RMSE (µg/m³) | Warm single-row p95 (ms) |
| --- | ---: | ---: | ---: |
| Persistence | 12.54 | 22.19 | 0.004 |
| Seasonal naïve | 62.63 | 86.49 | 0.004 |
| Linear regression | 14.52 | 22.53 | 0.311 |
| Random Forest | 14.03 | 22.37 | 1.138 |
| XGBoost | 22.15 | 31.53 | 0.374 |

Persistence won on validation MAE. In the later April 1–8 registry shadow, both persistence packages achieved 10.367 MAE and 24.727 RMSE across 499 labeled pairs. The release gate rejected the tie. Editing the metadata file inside a fresh local download of the candidate's actual MLflow package triggered the trained-package checksum check and left the champion unchanged. The end-to-end Compose smoke served 24 attributed predictions. HTTP p50 was **30.46 ms** and nearest-rank p95 was **38.54 ms**. The warm model timings above exclude HTTP, feature download, and durable prediction writes.

## Detection on labeled faults

Three fixed seeds across 13 scenarios yielded **585 replay windows**, **60 true positives**, **3 false incident openings** and **zero missed expected incidents**. Precision was **95.24%**, recall was **100%**, and no incident opened in 90 stable or tolerated-shift control windows. Simulated onset-to-open delay ranged from **120 to 240 minutes**, with a **240-minute median**. All three extras were feature drift alerts during missingness injections. The added concept-like case changes the conditional link between inputs and labels while preserving the per-station-hour label histogram, the feature stream, and the prediction stream. All 12 expected performance alerts were observed. The system reported measured degradation. A live incident with the same signals would require additional evidence to diagnose a cause.

## Matched diagnosis and recovery comparison

The diagnosis benchmark supplied the same six opening-evidence snapshots to each diagnosis method. The policies below then replayed the six cases independently through the real PostgreSQL release engine using the actual advisory reports and a controlled model backend. A fixture operator approved eligible requests. Operational recovery timing includes request evaluation, the fixture approval writes, and activation. It excludes diagnosis, human wait and real model training. The controlled station-fault MAE is a separate post-action sample of fixture predictions.

| Strategy | Diagnoses correct | Median diagnosis (s) | Peak client RSS (MiB) | Executed retrains | Unnecessary retrains | Controlled station-fault MAE / RMSE | Activation execution (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| Static champion | — | — | — | 0 | 0 | 10.00 / 10.10 | — |
| Rules with governed recovery | 6/6 | 1.19 | 491 | 1 | 0 | 6.00 / 6.06 | 112.09 |
| Single-agent advice with the same gate | 6/6 | 12.50 | 659 | 1 | 0 | 6.00 / 6.06 | 98.82 |
| CrewAI multi-agent advice with the same gate | 6/6 | 22.05 | 659 | 1 | 0 | 6.00 / 6.06 | 111.36 |

The three diagnosis methods returned zero unsupported claims in these cases. Median MCP calls were 1, 2 and 7, respectively. Both LLM variants reported about 2.88 GiB of model residency. The three active strategies each queued three repair requests, retrained once for the confirmed station degradation, and left all other versions unchanged. The fixture results show how deterministic release rules operate under known ground truth. Rules stay the default given the matched accuracy and lower latency. Static ships the fixed initial model, so it cannot recover even when a candidate passes. The relative benefit of adaptive recovery on real future forecasts was **not executed**.

The five predeclared controlled promotion outcomes matched the expected results. The PostgreSQL rollback test restored the previous pinned model in **34.70 ms** with a controlled loader. No real production recovery time is inferred from this timing.

## Sixteen executed scenarios

| Scenario | Execution boundary | Observed result |
| --- | --- | --- |
| 1. Normal operation | Full ARM64 Compose, real registry and Gold | Readiness passed and the API served 24 attributed replay forecasts. |
| 2. Missing sensor values | Redpanda receipt through Gold; controlled monitor | Null PM2.5 was preserved, and missingness alerts were exercised. |
| 3. Duplicate events | Redpanda → durable inbox → Gold | The replay duplicate was counted and excluded from clean observations. |
| 4. Late-arriving events | Redpanda → durable inbox → Gold | The value was absent from the earlier origin and appeared when eligible. |
| 5. Schema changes | Version-2 payload over real Redpanda; controlled schema alert | The version-1 consumer preserved the invalid receipt, emitted a DLQ record, and kept it out of Silver. |
| 6. Feature drift | Controlled detector and live diagnostics | The feature distribution alert was scored independently of performance. |
| 7. Simulated concept drift | Real Compose API → worker → detector → Jaeger; synthetic labels | Four isolated performance alerts for seed 2; operational incidents and champion were unchanged. |
| 8. Station-specific degradation | Controlled detector, real ledger | The affected station was identified. The release gate also blocked a candidate regressing at one station despite aggregate improvement. |
| 9. Broker interruption | Real isolated Redpanda paused and resumed | Producer failure stayed bounded; replay recovered and the duplicate was handled. |
| 10. Training failure | Actual Dagster and MLflow with injected training error | The run failed safely and neither registry alias changed. |
| 11. Worse challenger | Real ledger with a worse controlled predictor | Release rejected. The actual registry tie was independently rejected. |
| 12. Better challenger | Real ledger and API with controlled forecast outputs | An approved passing challenger activated exactly once. |
| 13. Corrupted artifact | Actual MLflow package download plus a controlled post-approval mutation | Checksums halted loading and activation; the champion stayed active. |
| 14. Model rollback | Real API approval and PostgreSQL pointer with a controlled loader | The verified previous version was restored. |
| 15. Incorrect agent recommendation | Injected high-confidence performance advice on drift-only evidence | Retraining and promotion were denied. |
| 16. Local LLM unavailable | Real invocation against a closed loopback port | An explicit advisory-only unknown result with missing service evidence. |

The failures use separate controlled paths so their evidence remains attributable. A single continuous 16-fault replay across all containers was **not executed**. Multi-host failover, live sensor integrations, an online traffic split, cross-region restore, and AWS deployment were **not executed**.

## Resources and release scope

Five Docker stats captures around the fresh Compose smoke reported **1,571 MiB median container memory**, **1,580 MiB peak**, **33.67% median combined CPU**, and **143.57% peak**. CPU can exceed 100% across cores. Container measurements exclude the Docker VM processes and native Ollama. For the longer workload samples, see [Layer 10 resource consumption](../../BENCHMARKS.md#layer-10-local-docker-resource-consumption).

The clean locked Python and npm installations, builds, real Compose health checks and local regression passed. The first clean install tried offline and lacked two cached wheels; fetching the locked artifacts resolved it. The fresh Python advisory scan still reports 50 records across six packages. Hosted CI awaits its first run.

[Installation and reproduction](../runbooks/0012-release-validation.md) · [Audit and limitations](../RELEASE_AUDIT.md)
