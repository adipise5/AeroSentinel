# Layer 5 controlled incident detection

The monitor detected **48 of 48 expected incidents** in 540 one-hour windows across 36 scenario runs. It opened **3 additional incidents**, for **94.12% precision** and **100% recall**. None of the 90 negative-control windows opened an incident.

## Scoring method

The harness ran 12 scenarios with three fixed seeds per scenario. Two scenarios were negative controls, one stable and one with a small tolerated feature shift. Each run evaluated 15 consecutive windows with the same preset policy. Faults were injected over a five-hour interval. Ground truth specified the expected rule and scope. A first matching incident in its causal window counted as a true positive. Extra openings counted as false alarms. Alert retries and cooldown reminders did not count as new detections. Delay was the simulated time from first fault exposure to incident opening.

| Injected condition or control | Expected incidents | Matched | False openings | Detection delay |
| --- | ---: | ---: | ---: | --- |
| Stable and small-shift controls | 0 | 0 | 0 | — |
| Schema violations | 3 | 3 | 0 | 120 min |
| Invalid measurement or prediction values | 3 | 3 | 0 | 120 min |
| Missing feature values | 3 | 3 | 3 | 120 min |
| Feature distribution shift | 3 | 3 | 0 | 120 min |
| Prediction distribution shift | 3 | 3 | 0 | 120 min |
| Aggregate and station degradation | 12 | 12 | 0 | 240 min |
| Single-station degradation | 3 | 3 | 0 | 240 min |
| Delayed ground truth / insufficient evidence | 12 | 12 | 0 | 240 min |
| Prediction latency spike | 3 | 3 | 0 | 120 min |
| Station feed becomes stale | 3 | 3 | 0 | 180 min |
| **Total** | **48** | **48** | **3** | **120–240 min** |

Median delay was **240 minutes**. Mature-label checks waited two hours for receipt cohort maturity and required two consecutive breaches. Freshness delay included the 90-minute age threshold. The benchmark scores deterministic incident logic. A separate CLI smoke test verified the embedded Evidently report on an injected feature-drift window. [Example evidence snapshot](layer5-example-evidence.json)

All three false openings were feature-drift signals during missingness injections. Selectively removing values shifted the distribution among the remaining rows even though the full generated feature distribution had no injected shift. For seed 0, missingness reached 35%, with 39 of 60 values present. KS p was 0.0030 and normalized Wasserstein was 0.363, crossing both configured gates. The harness labels these second signals false because missingness was the only intended causal failure. The monitor kept performance evidence separate and made no concept-drift inference.

The results characterize fixed synthetic controls and injected faults. They do not estimate live precision, drift false-alarm rates or detection delay on correlated station telemetry. [Raw per-run benchmark results](layer5-results.json)

```sh
uv run --locked aerosentinel monitor benchmark --seeds 3
```
