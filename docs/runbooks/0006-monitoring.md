# Runbook · Inspect PM2.5 monitoring

Run from the repository root. Use a new fixture output directory and a new database path for each independent demonstration.

```sh
uv sync --locked
uv run --locked aerosentinel monitor fixture feature .aerosentinel/monitor-demo
for cutoff in 2025-01-01T08:00Z 2025-01-01T09:00Z; do
  uv run --locked aerosentinel monitor --database .aerosentinel/monitor-demo/history.sqlite \
    run .aerosentinel/monitor-demo/config.json .aerosentinel/monitor-demo/reference.json \
    .aerosentinel/monitor-demo/current.json --reference-end 2025-01-01T00:00Z --as-of "$cutoff"
done
uv run --locked aerosentinel monitor --database .aerosentinel/monitor-demo/history.sqlite \
  history fixture-feature
uv run --locked aerosentinel monitor --database .aerosentinel/monitor-demo/history.sqlite \
  evidence EVIDENCE_ID
uv run --locked aerosentinel monitor --database .aerosentinel/monitor-demo/history.sqlite \
  acknowledge INCIDENT_ID
```

The fixture's second window opens a feature-drift incident. The stored snapshot includes both the triggering statistics and an Evidently comparison for the same receipts. The monitor defaults to `.aerosentinel/monitoring/history.sqlite`. Omit the database override to use that persistent history.

## Input and policy

For collected telemetry, supply reference and current JSON bundles with the same structure as the fixture.

- `predictions` holds receipts with a UTC-parseable `received_at` and a raw `payload`. A valid payload contains the versioned `Prediction`, numeric or null `features`, and optional `latency_ms`. The monitor checks the expected model version, station list, horizon and monitored feature names. Non-finite inputs and bad wire types count as schema violations. Negative PM2.5, configured negative features and conflicting duplicate prediction IDs count as data-quality failures.
- `labels` holds station, PM2.5, exact target time and the time the label first became available. For several records with the same station and target time, the earliest available record wins. A label available at or after the cutoff stays out of performance calculations.
- `observations` holds existing Layer 1 observation events. Freshness uses the latest event time per configured station among observations that have arrived by the cutoff. A station without a received observation breaches freshness.

Set thresholds directly in the fixture-style config. Change the stream name when changing the model, reference or thresholds. Each stream expects chronological, non-overlapping windows. A gap resets consecutive-window counters. Identical retries reuse stored evidence, and changed inputs for an already completed window are rejected to preserve its audit history.

| Check | Evidence and default policy |
| --- | --- |
| Schema | Invalid receipt fraction. Any schema violation breaches the default threshold. |
| Data quality | Invalid values or conflicting IDs above 1% of receipts. |
| Missingness | Null fraction above 20% per monitored feature. |
| Feature and prediction drift | KS significance and normalized Wasserstein at least 0.30. PSI is recorded alongside them. Additionally run Evidently against the same numeric columns. |
| Performance | At least 16 matched labels and 80% coverage in both mature cohorts. MAE must exceed the larger of 1.5 times the reference and reference plus 4 µg/m³. RMSE is recorded. |
| Station degradation | Apply the same performance check separately by station. |
| Latency | p95 above 100 ms from at least 16 recorded latency samples. |
| Freshness | Latest station event is older than 90 minutes or is absent. |

By default, the performance cohort is shifted back 120 minutes from the live receipt window to allow labels to arrive. Two consecutive breaches open an incident and two healthy windows resolve it. Unknown status breaks a streak and preserves an active incident. Severity is critical for performance and freshness and warning for the other rules. Unacknowledged breaches can create another alert after the 240-minute cooldown. An acknowledgement silences repeats for that episode.

To rerun the controlled measurement, use `uv run --locked aerosentinel monitor benchmark --seeds 3`. See the [results and scoring method](../experiments/layer5.md).
