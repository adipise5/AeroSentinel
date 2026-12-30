# Delhi PM2.5 persistence baseline

The September 1–December 1, 2026 UTC backfill retained **71,663 PM2.5 observations** from ten CPCB stations. The November 1–December 1, 2026 UTC evaluation scored **5,723** one-hour forecasts at **52.43 MAE** and **79.94 RMSE** in µg/m³.

| Station | Backfill observations | Usable November labels | Forecasts scored | MAE | RMSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Anand Vihar](https://explore.openaq.org/locations/235) | 7,223 | 606 | 599 | 49.70 | 77.81 |
| [R K Puram](https://explore.openaq.org/locations/17) | 7,233 | 606 | 593 | 50.48 | 75.82 |
| [Punjabi Bagh](https://explore.openaq.org/locations/50) | 7,301 | 610 | 604 | 69.72 | 97.67 |
| [Mandir Marg](https://explore.openaq.org/locations/6358) | 7,050 | 609 | 596 | 40.74 | 67.22 |
| [Shadipur](https://explore.openaq.org/locations/5630) | 7,171 | 546 | 519 | 50.15 | 79.45 |
| [IHBAS, Dilshad Garden](https://explore.openaq.org/locations/6359) | 7,110 | 558 | 544 | 30.73 | 56.80 |
| [Pusa (IMD)](https://explore.openaq.org/locations/5404) | 7,166 | 566 | 550 | 60.51 | 87.69 |
| [CRRI Mathura Road](https://explore.openaq.org/locations/5627) | 7,418 | 607 | 597 | 48.71 | 70.99 |
| [DTU](https://explore.openaq.org/locations/5626) | 7,565 | 574 | 556 | 69.45 | 93.81 |
| [ITO](https://explore.openaq.org/locations/5613) | 6,426 | 584 | 565 | 53.48 | 83.34 |

## Method

- The backfill requested 920 station-day objects, including the final local-date partition needed for UTC boundary coverage. OpenAQ returned 32 missing objects. The snapshot had zero invalid pinned-sensor records, repeated records, or conflicting timestamps in the counted backfill.
- Each hourly observation is the mean of available quarter-hour averages and requires at least three of four quarters. Intervals end on the UTC hour and include the reading at that boundary.
- A forecast issued at an hourly origin targets the hour ending one hour later. Persistence uses the newest qualifying station hour available at issue time. It abstains if none is available within six hours.
- Archive availability is simulated by adding 120 minutes to the feature hour end. This assumption was not calibrated against historical ingestion timestamps. The live command uses actual local receipt times.
- The model has no fitted parameters. November was the scoring window, and the archive preceding November supplied lookback history. MAE and RMSE are pooled over scored station-hours. Of 7,200 possible targets, 5,866 had qualified labels and 5,723 had both a label and an eligible input.
- This experiment covers one scoring month and does not establish seasonal or live forecast accuracy.

| Artifact | SHA-256 |
| --- | --- |
| OpenAQ archive Parquet | `dab2a1ae9e30177a4fce4dd7388718940b2c68c5aad57118e29e2fbe9012eb2b` |
| Backfill manifest | `2bf09f811556c230e69e4ef038c7470436a4d38c9e8fafd1e4b188d74ee92704` |

[Reproduction and live collection](../runbooks/0014-delhi-openaq.md)
