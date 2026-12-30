# Five-minute AeroSentinel walkthrough

## Before the timer

Start the full local profile and seed the verified champion using the [infrastructure runbook](../runbooks/0011-local-infrastructure.md). Confirm readiness, serve several forecasts from the later Gold snapshot, and open the Control Center and Jaeger. Keep the operator token in the private credential file. Use an isolated demo project. Prepare a real or explicitly controlled incident with an evidence snapshot, and confirm the most recent recovery rows match the demo you intend to show.

| Time | Screen and action | What to say |
| --- | --- | --- |
| 0:00–0:45 | Open System Overview and Model Health. Select a station and expand plotted values. | “This is UCI replay. The forecast service pins the champion digest. The chart compares those stored forecasts with available labels for the same target hour.” |
| 0:45–1:30 | Open Data Operations. Show committed offsets and open a verified Gold manifest. | “Duplicates and incompatible events go through the consumer and journal. Late data cannot be used by a forecast issued before it arrived.” |
| 1:30–2:20 | Show Model Registry and a later-window evaluation. | “Persistence won on development MAE. The final test was frozen. Two registry persistence versions tied on the later release window, so the challenger stayed inactive.” |
| 2:20–3:20 | Open an incident and follow the timeline to its evidence. Open Failure Simulation and run the feature–target relationship shift with the operator token. | “The worker changes the synthetic feature–target relationship while preserving marginal distributions. The detector reports measured performance degradation. This scenario is stored apart from operational incidents and cannot initiate recovery.” |
| 3:20–4:15 | Open Recovery Center and the recorded approvals or decisions. | “Evidence determines whether a recovery request is eligible. An advisory diagnosis cannot approve a mutation. Evaluation and approval are followed by an atomic, versioned release decision.” |
| 4:15–5:00 | Show one API-to-worker trace in Jaeger and the Grafana pipeline dashboard. Close on the benchmark and limitations. | “The job kept its trace context across PostgreSQL. The prototype was measured on Apple Silicon. Live sensors and production failover remain outside this demo.” |

If a page has no data, show the empty state and use the recorded benchmark instead of entering fabricated data. For a live trace, run the existing isolated probe.

```sh
python3 scripts/verify_observability.py --operator-key-file .aerosentinel/demo-operator.token
```

[Release measurements](../experiments/layer11.md) · [Operational runbook](../runbooks/0012-release-validation.md)
