# ADR 0009 · Govern recovery through an audited deployment pointer

Accepted in Layer 7.

## Decisions

- **Reuse PostgreSQL for release state.** One row per registry model carries the active version and digest, last working version, policy and generation. An activation checks the generation under a row lock. The pointer, result and audit event commit together. Holding the row lock only for state changes keeps model load and shadow work outside the decision transaction. A separate PostgreSQL session lock guards each worker claim and allows an operator to close an interrupted request.
- **Mirror the champion alias after commit.** Registry operations and the release ledger cannot share a transaction through the MLflow API. Readers use the governed pointer, backed by a concrete MLflow version and the package digest. An explicit, retryable reconciliation writes the alias and records its generation or failure. The Layer 4 bootstrap command is disabled for governed models.
- **Use incident evidence as the authorization input.** The request links to a checksummed opening evidence snapshot and records the source incident rule, scope and model. The engine rechecks evidence and version before execution. Model-changing actions require a local human approval of the exact request and deployment generation. A Layer 6 report is optional audit context. MCP still exposes read-only tools.
- **Score both versions on paired, later Gold rows.** Evaluation begins at or after the end of both source manifests, including their reserved test periods. Each comparison uses the same stations, forecast origins and mature labels. A fixed absolute and relative MAE margin, RMSE ceiling, per-station constraints, coverage, data quality, latency and prediction reproducibility form a single gate. The evaluation is bound to the incident, candidate digest and deployment generation.
- **Verify the full package before model loading.** A training-time digest covers every file and path, including model code and dependencies declared in the package. The release path also checks registry metadata, the source dataset and training configuration, the estimator digest and prediction parity. Repeat loading checks reproducible predictions. Legacy champions require an operator-reviewed full-package digest at initialization. Install and load from the trusted local registry.
- **Prefer bounded actions with durable outcomes.** Data quarantine records an incident time interval and optional station. Governed training, shadow and promotion refuse intersecting input manifests, including their feature lookback and target horizon. Repair creates an evidence-linked queue item for an operator. Retraining uses the existing Dagster workflow and registers only a challenger. A uniqueness constraint prevents duplicates per model, incident and action. Per-model cooldown also covers failed attempts. Rollback requires approval, verifies the retained model, and bars the displaced version from release.

## Consequences

The PostgreSQL pointer is the source for model selection. Each read sees a committed version and digest. MLflow dashboards can temporarily display an older alias. The previous deployment is one rollback target and is cleared after rollback. Incident acknowledgement and resolution remain under Layer 5, independent of recovery results.

The local OS user and holder of PostgreSQL and registry write credentials are trusted operators. Authentication for independent remote approvers, automated repair workers, live shadow routing and cross-host availability are later concerns. The current policy is pinned at initialization. Deploy a separate registry namespace to exercise another policy without changing audit history.

[Layer 7 benchmark and policy rationale](../experiments/layer7.md)
