# Delhi one-hour PM2.5 model comparison

Histogram gradient boosting had the lowest November validation MAE. On the December holdout it reduced MAE from **40.12 to 32.95 µg/m³** and RMSE from **59.11 to 49.76 µg/m³** across **4,207 paired forecasts**. Its MAE was lower than persistence at all ten stations. At Anand Vihar it fell from 33.85 to 29.01 µg/m³ on 437 forecasts. These results use archival availability assumptions. Live accuracy has not been measured.

| Model | November validation MAE | December test MAE | December test RMSE | December MAE at ≥150 µg/m³ |
| --- | ---: | ---: | ---: | ---: |
| Persistence | 52.43 | 40.12 | 59.11 | 59.24 |
| Seasonal naïve | 58.40 | 44.58 | 64.09 | 61.07 |
| Autoregressive ridge | 46.06 | 33.80 | 49.92 | 55.07 |
| PySpark autoregressive ridge | 45.89 | 33.76 | 49.87 | **54.81** |
| Histogram gradient boosting | **45.01** | **32.95** | **49.76** | 54.93 |

Errors are in µg/m³. The high-pollution slice contains 1,536 matched forecasts. The Spark ridge traded slightly higher overall MAE for a lower RMSE on this high-pollution slice (72.12 versus 73.19). The test comparison was kept separate from live activation. The local activation gate uses November validation evidence.

## Method

- Backfilled 89,371 observations across ten OpenAQ CPCB stations from September 1 through the December 28 exclusive UTC cutoff. The archive was checked against its manifest and Parquet digest.
- Used 11,308 fit targets before November, 5,723 November validation targets, and 4,207 December holdout targets. A two-hour label embargo at both fit and validation boundaries respects the simulated reporting delay. The holdout ran December 1–28 UTC, with scored labels available through December 25 at 05:00 UTC. All methods scored exactly the same pairs.
- Each forecast uses the most recent eligible hourly mean, older exact-hour lags, a recent trend, station indicators, and the target's hour and weekday in India Standard Time. Missing lags have explicit flags. Both ridge models and gradient boosting fit corrections to persistence. The seasonal baseline uses the previous day's matching hour when available and otherwise uses persistence.
- Fixed model parameters before generating holdout predictions. Candidate selection used validation MAE. Test metrics describe one archived window across ten stations with gaps. They do not measure alerting value, live feed latency, or accuracy on unseen seasons.
- PySpark ran locally with two threads and Java 21. Polars prepared the feature table, Spark MLlib fitted the ridge model, and NumPy used its coefficients for evaluation. Spark is optional and stays outside the serving environment. [Spark MLlib linear regression](https://spark.apache.org/docs/latest/api/python/reference/api/pyspark.ml.regression.LinearRegression.html)

Archive SHA-256 is `669f2cfeee40ccfe1594e618c3573eba572f677f24f090acab17917f6e7bc745`. The predictions and fitted estimators have separate checksums in `training.json`.

[Reproduce the experiment](../runbooks/0014-delhi-openaq.md#train-and-compare-models)
