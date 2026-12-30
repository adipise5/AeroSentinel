# Layer 3 PM2.5 experiment

**Persistence was selected.** It had the lowest validation MAE at **16.07 µg/m³**, compared with 16.17 for Random Forest. Random Forest had the lowest validation RMSE at 38.95, compared with 41.29 for persistence. The fixed selection rule gave MAE priority and used RMSE to break ties. The held-out audit scored the frozen artifacts after selection. Persistence had the lowest held-out MAE and RMSE.

## Data and protocol

The run used the native Apple M4, Python 3.12 and a checksum-verified Gold snapshot from UCI station records for Aotizhongxin, Changping and Dingling. The horizon was one hour. The historical simulation used event time as the observation availability proxy.

| Period, UTC | Start | End exclusive | Scored or fitted rows |
| --- | --- | --- | ---: |
| Training | 2014-01-01 | 2014-02-24 | 3,799 |
| Validation | 2014-02-24 | 2014-03-14 | 1,236 |
| Held-out test | 2014-03-14 | 2014-04-01 | 1,292 |

The development refit used 5,038 rows, including eligible boundary rows once their labels became available. Each fit excludes labels outside its cutoff. Six seeded sequential Optuna trials per tree model used three expanding folds inside training. Each candidate used its own training-only imputation or median fallback. The accompanying development JSON includes fold dates, all trial parameters and scores, SHAP, residuals and exact package versions. [Development results](layer3-selection.json)

## Overall comparison

Errors are in µg/m³. Latencies are the p50 and p95 of 120 warmed, single-row calls per frozen model and include model-input conversion and preprocessing. They exclude feature generation, network transport and model loading.

| Model | Validation MAE | Validation RMSE | Test MAE | Test RMSE | Test p50 (ms) | Test p95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Persistence | 16.07 | 41.29 | 12.54 | 22.19 | 0.004 | 0.006 |
| Seasonal-naive | 82.68 | 121.45 | 62.63 | 86.49 | 0.006 | 0.007 |
| Linear regression | 17.03 | 39.97 | 14.52 | 22.53 | 0.367 | 0.422 |
| Random Forest | 16.17 | 38.95 | 14.03 | 22.37 | 1.382 | 1.474 |
| XGBoost | 17.99 | 40.15 | 22.15 | 31.53 | 0.411 | 0.461 |

Across the three training walk-forward folds, persistence MAE was 16.01, 9.48 and 16.10. Random Forest scored 32.00, 10.48 and 19.56. The validation MAE margin between persistence and Random Forest was 0.10 µg/m³. The difference is descriptive for one period and sample. Persistence used the training median for one test row. Seasonal-naive fell back to persistence once.

## Held-out MAE by station and realized pollution range

The four ranges are descriptive bins in µg/m³. Counts are shared across models within each slice.

| Slice | Rows | Persistence | Seasonal-naive | Linear | Random Forest | XGBoost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Aotizhongxin | 431 | 12.87 | 66.12 | 14.34 | 15.45 | 25.03 |
| Changping | 431 | 13.84 | 59.56 | 15.94 | 14.67 | 20.82 |
| Dingling | 430 | 10.90 | 62.21 | 13.28 | 11.98 | 20.58 |
| Below 35 | 453 | 5.70 | 38.70 | 8.94 | 7.03 | 11.17 |
| 35 to below 75 | 222 | 10.27 | 42.93 | 12.33 | 10.50 | 14.28 |
| 75 to below 150 | 273 | 16.24 | 90.73 | 18.16 | 16.96 | 20.86 |
| 150 and above | 344 | 20.08 | 84.56 | 20.40 | 23.21 | 42.69 |

## Residuals and SHAP

Residuals are actual minus predicted. The frozen persistence model had mean residual **+0.32**, with p05 **−34.45** and p95 **+31.45**. XGBoost had mean residual **+9.08** and p95 **+66.18**, indicating larger underpredictions in the upper tail of this period. The full audit includes per-station and per-range RMSE, residual quantiles and latency. [Held-out results](layer3-test.json)

The origin-hour PM2.5 value led mean absolute SHAP importance for linear regression, Random Forest and XGBoost on their 96-row validation samples. The three-hour PM2.5 mean ranked second for linear regression and Random Forest. Dew point ranked second for XGBoost. These attributions describe the models' outputs on sampled development rows, with strongly correlated lag and rolling features.

## Limitations and reproduction

The evaluation covers three stations and one January–March window. Real operational arrival delays are unavailable in the archive and can change feature coverage. Performance outside this geography, season and horizon remains unmeasured. The benchmark sampled warmed predictions on one machine. The held-out results are reserved as a historical audit and future promotion experiments require another evaluation period. [Exact reproduction commands](../runbooks/0004-forecasting.md)
