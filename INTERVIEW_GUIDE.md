# Interview guide

## Layer 0

- **How do you reproduce the environment?** Explain how the Python constraint, `.python-version`, direct dependency ranges and `uv.lock` each contribute. Explain why `uv sync --locked` fails when project metadata and the lock disagree. Record the exact interpreter patch when reporting checks or benchmarks.
- **Why use a src layout?** It separates importable code from the repository root and makes tests exercise the installed package layout. Describe how the CLI entry point is installed from `pyproject.toml`.
- **Where should configuration be validated?** Parse environment values at the process boundary, then pass typed settings to code that needs them. Explain the existing behavior for absent, non-empty and blank workspace values.
- **What can CI tell you about Apple Silicon?** A hosted build can catch dependency and packaging issues on its reported architecture. Verify local M4 service behavior and performance separately using real processes and resource measurements.

For later layers, use the [roadmap](ROADMAP.md) to prepare explanations of point-in-time feature construction, idempotent replay, delayed labels, evidence-linked diagnosis and auditable promotion.

- **Why carry two event timestamps?** Event time determines chronological windows. Ingestion time records arrival and supports diagnosing late delivery. A source-scoped event ID provides an independent identity for idempotent processing.
- **Why put the concrete model version in a prediction?** A mutable registry alias can point to a different model tomorrow. Persist the concrete version to reconstruct which model served a historical forecast.
- **Why separate Python setup from Compose profiles?** Unit checks and diagnostic tooling need no broker or database. Profile-specific health checks can verify the actual services when a layer adds their consumers.
- **Why write log records to stderr?** Tools can parse stdout as a diagnostic JSON report while a local collector can read JSON log lines from stderr.

## Layer 1

- **What if the consumer dies after writing SQLite?** Kafka redelivers the uncommitted record. The source/event identity and canonical fingerprint let the restarted consumer acknowledge it without inserting a second observation.
- **Does an idempotent producer make the entire pipeline exactly-once?** Its retry guarantee applies to broker delivery within a producer session. The local inbox and Kafka offset commit are separate operations, so downstream idempotency is still required. The DLQ can repeat the same stable key.
- **What does a station key guarantee?** It sends one station to one partition while the partition count is fixed. Kafka preserves arrival order within the partition. Historical event time can differ from arrival order, and there is no cross-partition ordering guarantee.
- **What does the latency benchmark measure?** The consumer percentile starts after poll and ends after both the durable write and offset acknowledgement. The throughput number includes source verification, replay, Kafka and the sink for a fixed local workload.

## Layer 2

- **How is point-in-time correctness enforced?** Join on exact event hours and require availability by forecast origin. Explain how a 12:00 observation that arrives at 14:00 affects the 14:00 forecast but cannot affect the 13:00 forecast.
- **How do you handle delayed labels and missing lags?** Keep labels separate with their own availability timestamp. Leave missing features null and expose rolling counts. A chronological split should apply its own label cutoff.
- **How can readers avoid partial snapshots?** Artifacts use immutable content hashes. Readers follow a checksummed manifest written after all artifact uploads complete.

## Layer 3

- **Where does tuning stop?** Explain the three expanding folds inside training, the separate validation ranking, and the frozen holdout audit. The input cutoff applies to the target timestamp and when its label arrived.
- **Why compare persistence on identical observations?** Dropping every missing lag would favor some models and change what the metric represents. Explicit fallbacks keep coverage comparable and let you report where a baseline needed imputation.
- **Why report both MAE and RMSE?** MAE measures average absolute error. RMSE places more weight on large misses. Use station and concentration breakdowns and signed residuals to examine where those misses occur.

## Layer 4

- **How do you reproduce a deployed candidate?** Start with the immutable Gold manifest and training configuration recorded with the MLflow run. Explain how development scores are reproduced and how the serialized estimator and prediction fixture detect artifact mismatches.
- **What happens if the registry write fails midway?** Explain why a configuration and artifact identity lets a retry find the version created by its first attempt. Dagster records job status, MLflow tracks training status, and a training failure cannot update the champion alias.

## Layer 5

- **Can a distribution shift establish degradation?** Explain how feature drift, prediction drift and error measured on mature labels give different evidence. Describe the impact of a time-varying missing-data mechanism on the observed feature distribution.
- **Why pair KS and Wasserstein?** KS quantifies distribution separation and supplies a calibrated p-value under its assumptions. Normalized Wasserstein imposes an effect-size gate. PSI provides a descriptive view of changes in reference bins.
- **How do cooldown and recovery differ?** Cooldown limits repeated alerts. Recovery requires healthy windows. Unknown evidence can interrupt a streak without closing the episode.

## Layer 6

- **How does the agent avoid following text embedded in evidence?** Only enumerated facts, numbers and opaque references cross from the MCP projection into the prompt. Explain the server scope, tool allowlist, and final cause-to-evidence checks.
- **What makes an investigation result actionable?** An evidence reference supports an advisory recommendation. It grants no authority to modify a model or system. Explain why investigated facts and authorization metadata are separate.
- **When is a multi-agent workflow worth deploying?** Compare matched-case accuracy, unsupported proposals and latency on the same evidence before accepting extra model calls.


## Layer 7

- **Why bind the gate to a deployment generation?** Shadow compares against a specific champion. If two operators approve changes concurrently, the second request becomes stale when the first commits, even if both candidates passed their own evaluation.
- **Why split activation and registry alias updates?** The MLflow API writes its own transaction. The release engine commits the active version, prior version and audit event together in PostgreSQL, then reconciles the convenience alias independently.
- **What keeps the shadow comparison point-in-time correct?** The models receive the same forecast origins and feature rows. Training manifests reserve earlier periods, and the evaluation accepts only exact-horizon ground truth available by the release snapshot cutoff.
- **Why require station gates with global metrics?** An aggregate improvement can hide a station regression. The injected station regression scenario improves overall MAE while breaching the station constraint.
- **How does advisory AI fit in the release path?** Its report can accompany a request, while opening evidence, approval, artifact checks and measured release gates determine what executes.


## Layer 8

- **Why return 202 for recovery and training?** The job commits before the response, and the worker can claim it independently. The client can poll after a disconnect without starting the same job twice.
- **How are idempotency and authorization different?** The idempotency key detects retries of one normalized request. The approver identity and Layer 7 policy determine whether an eligible mutation executes.
- **How is a prediction attributed during promotion?** Each request pins the committed generation and package digest before resolving the predictor and persists both with its output.
- **What happens when a worker loses its session?** The database releases its lock. The replacement surfaces interrupted work for review and preserves the Layer 7 reference if it was already recorded.


## Layer 9

- **Why calculate station metrics from paired labels?** Drift and delayed labels are separate signals. The UI computes model error only where a forecast and its observed target align at the exact station and forecast horizon.
- **How does the browser access the operations API?** The Next.js server forwards fixed reads using a local viewer credential. Model-changing authority remains with Layer 8 and the Layer 7 deterministic engine.
- **How is failure simulation isolated?** The worker feeds synthetic inputs into the actual detector in a dedicated temporary database, then stores a report marked simulated on the job.
- **What makes streaming throughput interpretable?** The displayed rate measures committed offsets between scrapes. Counter resets and unavailable exporters leave the measurement unavailable.


## Layer 10

- **How do traces cross Kafka and the durable queue?** A publisher injects trace context into Kafka headers. The API stores the same allowlisted headers on a durable job. Each consumer extracts that context before starting processing so asynchronous work shares a trace.
- **Why keep IDs out of Prometheus labels?** Request and incident IDs create unbounded series. Aggregates use a small set of operations, outcomes and rules. Logs and traces retain IDs for individual investigations.
- **What does Kafka lag measure?** Broker-reported consumer group lag compares log-end offsets with committed offsets. It rose while the consumer was paused and returned to zero after processing resumed.
- **How do you size the demo?** Separate the configured cgroup limits, observed container CPU and memory, and Docker VM capacity. The native Ollama process and host overhead have a separate budget.

## Layer 11 · Practice explaining the evidence

| Interview prompt | Evidence to discuss |
| --- | --- |
| Why keep persistence when you built XGBoost? | Walk through development selection and the untouched final period. Compare the measured test error and explain why the observed ordering might change under real arrival delays or another season. |
| How did you investigate concept drift? | Describe the label permutation that preserves marginal distributions. Explain why measured degradation with stable marginals gives a useful diagnostic hypothesis in live operations. |
| Why keep rules as the default? | All three methods scored 6/6 on the matched evidence. Discuss the differing latency and residency, the small sample, and the shared deterministic release gate. |
| How did you prove rollback safety? | Describe the immutable digest, deployment generation, operator approval, and atomic pointer update. Distinguish the controlled successful rollback from the real registry tie rejection. |
| What needs to change for production? | Discuss live data, security advisories, identity, shared durable receipt storage, observability scope, restore drills, and experiments under sustained load. |

Use the [five-minute walkthrough](docs/portfolio/DEMO.md) to rehearse, and cite only verified work from the [resume bullets](docs/portfolio/RESUME.md).
