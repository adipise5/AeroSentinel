# Layer 7 · Release decisions and recovery timings

Measured locally on Apple Silicon M4 with Python 3.12, PostgreSQL 17.12, MLflow 3.8.1 and SeaweedFS 4.27. Test namespaces isolate the reference champion from experiments.

[Measured results as JSON](layer7-results.json)

## Controlled recovery cases

The scorer received 120 paired labels across three stations (40 per station). The incumbent absolute error was 10 µg/m³ at every row. The controlled backend used real checksummed package files and modeled loading, training and alias failures. Each recovery request and pointer transition used the local PostgreSQL ledger.

| Promotion scenario | Expected and observed | Approval-to-decision execution (ms) |
| --- | --- | ---: |
| Better candidate, 6 µg/m³ MAE | Promoted | 133.5 |
| Worse candidate, 12 µg/m³ MAE | Rejected | 46.9 |
| Station errors of 13, 1 and 1 µg/m³ | Rejected | 53.6 |
| Candidate package corrupted after approval | Failed safely | 82.2 |
| Model load failure after approval | Failed safely | 68.7 |

The decisions matched **5 of 5** predeclared promotion outcomes. The station regression case improved aggregate MAE to 5 µg/m³. Its first station breached the 2 µg/m³ allowed increase. Two conflicting approved promotions produced one commit and one stale rejection in **139.4 ms**. Executing an approved rollback restored the previous digest in **99.5 ms**. The simulated training failure was recorded in **236.7 ms** and a distinct repeated incident was blocked by cooldown. Duplicate concurrent submissions returned one request ID. A high-confidence performance recommendation attached to a verified feature-drift incident could neither authorize retraining nor promote a model.

Timings are single-execution observations from `perf_counter_ns()` in the focused ledger run. The timed calls begin after approval and include local execution, PostgreSQL arbitration and durable audit. They exclude alert detection, approval wait, alias reconciliation, and real training or artifact downloads. The race timer covers both competing requests. The rollback number measures how long the controlled loader took to restore the authoritative pointer.

## Real held-out shadow

Two separately registered persistence packages from the Layer 4 development workflow scored the April 1–8, 2014 UTC window. Their source manifests ended April 1 and reserved the March test period. The release cutoff was April 8 at 01:00 UTC. Of 501 eligible origin-target pairs, 499 mature labels were available (99.6%). The exact same rows were scored by both versions.

| Station | Labeled / eligible | MAE, both versions (µg/m³) | RMSE, both versions (µg/m³) |
| --- | ---: | ---: | ---: |
| Aotizhongxin | 167 / 167 | 9.886 | 16.072 |
| Changping | 166 / 167 | 13.614 | 37.164 |
| Dingling | 166 / 167 | 7.602 | 14.037 |
| Overall | 499 / 501 | 10.367 | 24.727 |

Single-row warm challenger inference p95 was **4.99 ms** over 32 evenly spaced samples. The shadow command's execution took **0.996 s**, including artifact and manifest reads, model loads, predictions and the ledger transition. The Gold snapshot covered 720 Bronze receipts with zero quarantines and 92,501 bytes across six Parquet objects. Release checks passed for quality, RMSE, station coverage, latency and reproducibility. Both models tied on MAE, below the required improvement of 1 µg/m³. The promotion remained rejected after an explicit approval attempt, and the previously active version still loaded.

## Threshold rationale

| Default | Basis and sensitivity |
| --- | --- |
| Global MAE gain ≥ max(1 µg/m³, 5%) and zero RMSE regression | On the controlled cohort, a 0.9 µg/m³ improvement failed and a 1.0 µg/m³ improvement passed. At a 40 µg/m³ reference MAE the relative floor prevents promoting a small absolute difference. The RMSE test rejects a candidate with lower aggregate MAE but substantially larger squared errors. An April tie remained rejected. |
| Station tolerance max(2 µg/m³, 15%) | The injected 3 µg/m³ station increase was rejected despite halving global MAE. In the real cohort, this tolerance ranged from 2.00 to 2.04 µg/m³ at the three stations. |
| At least 60 total, 16 per station and 80% label coverage | The controlled 67% coverage case was rejected. All real stations were near 100%. Counts target a small hourly replay and are minimum gates for evidence, with no claim of statistical power in other seasons or stations. |
| Quarantine rate ≤1% | Matches the starting invalid-data budget in Layer 5. The controlled 1.1% sample failed and the real sample had zero quarantines. |
| Local p95 ≤25 ms | Observed local p95 was about 5 ms, with room for variance. The controlled 25.1 ms case failed. This is a local model-compute budget without serving or network overhead. |
| Reload absolute tolerance 1e-9, no relative tolerance | Matches the precision expected for same-runtime deterministic predictions. An injected reproducibility failure halted release and real reload predictions met the bound. |
| Retraining cooldown 1,440 minutes | Caps accepted recovery training starts to roughly one per day per model. The duplicate, failed-attempt and new-incident tests confirmed enforcement. Tune cadence for different labeling delays and compute budgets. |

These are starting operational thresholds. The fixed fault cases show release sensitivity around selected boundaries. A single historical week and three stations do not establish performance across seasons or calibrate industry-wide thresholds. The positive promotion and successful rollback used controlled forecast outputs. The real registry experiment established a rejection and exercised true artifact download, loading and reproducibility.

## Reproduce

Provision the [lifecycle services](../runbooks/0005-model-lifecycle.md), prepare the earlier snapshot using the [forecasting runbook](../runbooks/0004-forecasting.md), and fetch the pinned UCI dataset. Run from the repository root.

```sh
source scripts/lifecycle-env.sh
export AEROSENTINEL_LAKE_BUCKET=layer3-forecast
export AEROSENTINEL_TEST_GOVERNANCE_URI="$AEROSENTINEL_MLFLOW_TRACKING_URI"
export AEROSENTINEL_TEST_LIFECYCLE_SNAPSHOT=DEVELOPMENT_SNAPSHOT_SHA256
uv run --locked aerosentinel ingestion batch \
  --station Aotizhongxin --station Changping --station Dingling \
  --start 2014-03-30 --end 2014-04-09 --database .aerosentinel/layer7-release.sqlite
uv run --locked aerosentinel lake build \
  --database .aerosentinel/layer7-release.sqlite \
  --station Aotizhongxin --station Changping --station Dingling \
  --start 2014-04-01T00:00Z --end 2014-04-08T00:00Z \
  --as-of 2014-04-08T01:00Z --availability historical-replay --horizon-hours 1
export AEROSENTINEL_TEST_RELEASE_SNAPSHOT=APRIL_SNAPSHOT_SHA256
uv run --locked pytest -q tests/test_governance.py tests/test_lifecycle.py \
  -o junit_family=legacy --junitxml=.aerosentinel/recovery-results.xml
```

Use the checksums returned by the builds. The development snapshot used here was `b0751c1cae5e8c2e22f21ba57b6f4889202065801b71d45bbb422366edacea82` and the release snapshot was `f436cc12f1dc81dc979cb54d9da71a7e7e5fd5e1ad7d1ad71afaf231399dc5fc`. Receipt metadata is part of a snapshot, so fresh ingestion can produce a different checksum. The JUnit properties preserve per-case timings, real shadow scores and release check results.
