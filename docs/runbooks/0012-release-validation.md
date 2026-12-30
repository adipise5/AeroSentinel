# Runbook · Validate and operate the release candidate

## Reproducible installation

Use Docker Compose v2, uv 0.14, Python 3.12 and Node 22 or 24. Install the locked host tools from the repository root.

```sh
uv python install 3.12
uv sync --locked
npm --prefix web ci
uv run --locked aerosentinel doctor
uv run --locked ruff check .
npm --prefix web run typecheck
NEXT_TELEMETRY_DISABLED=1 npm --prefix web run build
```

Start the [minimal or full profile](0011-local-infrastructure.md). Use the [lifecycle runbook](0005-model-lifecycle.md) to provision the separate databases for host-side tests, and use the [forecasting runbook](0004-forecasting.md) to build a compatible Gold manifest. Keep one later Gold release snapshot separate from the development and frozen test dates. Use the [governed recovery runbook](0008-governed-recovery.md) to initialize a test champion.

For local API access, initialize keys with the [operations API runbook](0009-operations-api.md). Keep credential files private and ignored by Git. To use the optional local diagnostic comparison, start the [native Ollama model](0007-incident-investigation.md).

## Reproduce release validation

Set the local integration environment from [TESTING.md](../../TESTING.md). Use a dedicated Redpanda Compose project beginning with `aerosentinel-layer1-` for the interruption test. Point the operations tests to their dedicated `aerosentinel_ops_test` database. Supply a test registry model and the later snapshot to enable the real shadow and API cases.

```sh
mkdir -p .aerosentinel/release-validation
uv run --locked aerosentinel monitor benchmark --seeds 3 \
  > .aerosentinel/release-validation/detection.json
uv run --locked aerosentinel investigate benchmark \
  > .aerosentinel/release-validation/diagnostics.json
export AEROSENTINEL_TEST_RELEASE_DIAGNOSES="$PWD/.aerosentinel/release-validation/diagnostics.json"
uv run --locked pytest -q --tb=line --show-capture=no -o junit_family=legacy \
  --junitxml .aerosentinel/release-validation/regression.xml
```

The matched recovery table is stored as the JUnit `matched_recovery` property. The PostgreSQL test drives the real decision engine with a controlled model backend and the fresh agent reports. Never attach those synthetic outcomes to operational monitoring history.

## Triage and recovery

1. Start with API liveness, readiness and Prometheus targets. If readiness fails due to the lake or PostgreSQL, restore the dependency first and load the current champion before re-enabling operational jobs.
2. For a replay anomaly, inspect committed offsets, the DLQ and Bronze receipts. Keep failed source records intact. Correct the producer or materialize a new checksummed snapshot and compare quality and timestamp coverage.
3. For a model alert, inspect the window's evidence and label maturity. Treat a feature-distribution change and a measured error increase as different signals. Use an agent report as advisory context.
4. For recovery, record the requested action and explicit approval. Evaluate a challenger outside development and reserved test windows. Inspect station gates, package digest and measured latency before activation. Verify the canonical active generation and reconcile the MLflow alias after a successful release.
5. For an interrupted job, inspect the durable operation record, recovery ledger and training run state before retrying. Reuse the existing idempotency key when the caller cannot confirm submission. Use the approved rollback flow to restore a verified version.
6. For an unavailable LLM, switch to the rule-based investigation strategy and retain the incident evidence. Leave authorization with Layer 7.

[Ingestion recovery](0002-historical-ingestion.md) · [Monitoring operations](0006-monitoring.md) · [Release and rollback commands](0008-governed-recovery.md)
