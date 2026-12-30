# Release audit and known limitations

The release candidate is a demonstrated local prototype. Validate real sensor data, deployment security, reliability and operational ownership separately before exposing it to other users.

| Review area | Evidence and conclusion | Remaining risk |
| --- | --- | --- |
| Architecture | Replay → durable inbox → Gold → frozen model → registry → governed API is exercised across the local services. SQLite handles receipt and alert history; PostgreSQL handles releases and durable API jobs. | The local SQLite journals and Compose volume topology are single-host boundaries. Sustained multi-host execution and failover remain untested. |
| Data leakage | Tests exclude a late feature from its original forecast origin, perturb a future observation without changing earlier features, and reject shadow windows that overlap development or reserved test periods. Serving reads only Gold features. | UCI lacks actual receipt clocks. Historical availability is simulated, so live missingness and delays may change both coverage and accuracy. |
| Data quality | The broker-to-Gold release test covers replay duplicates, missing PM2.5, late arrivals, and a version-2 event against the version-1 contract. Schema mismatch is retained and counted through the DLQ. | Compatible schema evolution and independent live sensor reconciliation remain untested. |
| Model evaluation | A new run repeats seeded selection across five models. Frozen test evaluation runs after the selection artifact exists. Release evaluation uses a newer period with paired labels and station gates. | Three stations, one season and one horizon are insufficient for broad reliability claims. Real-world improvement after a governed promotion remains unmeasured. |
| Reproducibility | The UCI archive, Gold manifest, model packages and lockfiles are pinned. An isolated clean tree rebuild checks the Python and web packages. | A clean machine needs access to the locked dependency sources, OCI registry images and the UCI archive or a verified copy of those assets. |
| Agent reliability | Same incident evidence and labels are used for rules, single-agent and CrewAI comparisons. The suite includes unsupported claims, bounded calls, malformed output and unavailable Ollama. | Six diagnostic cases do not bound real-world error rates. Optional model-history and attribution files are more complete on the CLI path than on API worker requests. |
| Authorization | The private API enforces viewer, operator and approver roles. Recovery requests are idempotent. Layer 7 checks evidence independently of advice and prevents stale or concurrent promotions. | An OS user with local Docker or database access is trusted. Federated identity, network perimeter controls, separate remote operators and penetration testing are outside the demonstrated scope. |
| Governance | Controlled better and worse challengers, station regression, rollback and a real downloaded MLflow package corruption are covered. One real later-window evaluation compares two persistence versions. | Successful promotion and rollback are demonstrated through a controlled backend. There is no online traffic-split experiment. Artifact trust relies on the local ledger and registry; artifact signing and independent attestation are absent. |
| Failure handling | Persistence, duplicate protection, interrupted-job review, recovery after broker outage, a failed real training job, and a readiness transition under an object-store outage are verified. | Multi-node failover, out-of-region restore, automated infrastructure repair, and guarantees about partial work across the registry and object store remain untested. |
| Resource consumption | Docker CPU and memory were sampled on the M4 under minimal, idle demo and active workloads. Fresh diagnostics report client CPU/RSS and model residency. | The samples describe local workloads. Saturation, worst-case latency and service-level capacity have not been measured. |
| Dependency compatibility | Locked Python 3.12 and npm packages build locally, including native ARM64 runtime images validated in Layer 10. The GitHub Actions workflow defines separate lint, test, build and scan jobs. | The Python advisory gate remains open. Hosted CI and full release validation on other hardware still require a run. |
| Documentation | Runbooks cover startup, protected endpoints, trace inspection, replay, model recovery, and final demonstration. The benchmark labels synthetic, replayed and prior measurements. | AWS is a migration design only. No production installation or cloud performance measurements exist. |

## Incomplete features

- Live sensor acquisition, live delay characterization, and multi-season forecast validation.
- Automatic repair workers, online shadow traffic, cloud deployment, and high-availability or backup-and-restore guarantees.
- Organization-grade identity, audited separation between different real operators, artifact signing, and security testing beyond the configured checks.
- Release dependency remediation and a successful hosted CI run.

## Release handoff

Keep the Python advisory gate visible. Review the measured results and remaining gaps before assigning a release tag or publishing. The Layer 11 validation snapshot was reviewed locally before the initial prototype publication.

[Final benchmarks](experiments/layer11.md) · [Final runbook](runbooks/0012-release-validation.md) · [AWS migration design](aws-migration.md)
