# Testing

## Reproduce Layer 0

Run from the repository root with uv installed.

```sh
uv python install 3.12
uv sync --locked
uv lock --check
uv run --locked pre-commit install
uv run --locked pre-commit run --all-files
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked aerosentinel doctor
AEROSENTINEL_LOG_LEVEL=DEBUG uv run --locked aerosentinel doctor
uv build
docker compose -f infra/compose.yaml --profile '*' config --quiet
```

Pre-commit's `--all-files` uses the Git index. On a fresh repository with untracked files, pass them explicitly with `pre-commit run --files` or run the check from a staged snapshot. With a populated cache, add `--offline` to uv commands. In a restricted shell, point `UV_CACHE_DIR` and `PRE_COMMIT_HOME` to writable cache directories. Set `UV_PROJECT_ENVIRONMENT` to a new path to verify a fresh virtual environment.

To check an invalid input, run `AEROSENTINEL_WORKSPACE_DIR=' ' uv run --locked aerosentinel doctor` independently. It emits a JSON error on stderr and exits 2. See the [runbook](docs/runbooks/0001-local-bootstrap.md) for optional service startup and shutdown.

## Recorded local results

29 December 2026 · Apple M4 · macOS 26.5.1 · CPython 3.12.16 · uv 0.14.0

| Check | Result |
| --- | --- |
| Locked bootstrap | Passed in a fresh staged snapshot using the populated offline cache. Installed 24 packages including AeroSentinel. |
| pre-commit 4.6.0 and Ruff 0.15.22 | Hook installation and both lint and format hooks passed. |
| pytest 8.4.2 | 21 passed in 0.80 s in the staged snapshot. |
| CLI | Default and debug outputs, configuration overrides and invalid configuration status were exercised. |
| Packaging | Built the source distribution and wheel offline. |
| Secrets | Git ignores `.env`, `.env.local` and the default password path. The staged snapshot had no matches for the checked private key, common token and direct PostgreSQL password patterns. |
| Compose | Both profiles validated. The pinned indexes contain Linux arm64 and amd64 manifests. |
| Native service smoke | Both pinned containers ran as `aarch64` and became healthy in an isolated Compose project. Redpanda reported a healthy cluster, PostgreSQL returned `1` for an authenticated `SELECT 1`, and both host loopback ports accepted connections. |
| Hosted CI | Workflow configured, with no hosted job run. |

Foundation checks require no running services. Data replay, forecasting, and model lifecycle tests belong to their respective layers.

## Layer 1 integration tests

Use a dedicated Redpanda instance because one test pauses its container. From the repository root, start the streaming profile with an isolated project name and host port.

```sh
uv sync --locked
export AEROSENTINEL_KAFKA_PORT=39092
export AEROSENTINEL_TEST_KAFKA_BROKERS=127.0.0.1:39092
export AEROSENTINEL_TEST_COMPOSE_PROJECT=aerosentinel-layer1-test
docker compose -p "$AEROSENTINEL_TEST_COMPOSE_PROJECT" -f infra/compose.yaml \
    --profile streaming up -d --wait --wait-timeout 90
uv run --locked pytest -q
```

Integration tests allocate and remove test-specific topics. The interruption case starts with a successful producer delivery, pauses only the isolated broker, verifies bounded delivery failure, unpauses, and replays successfully. The retry and restart cases verify that the SQLite inbox stays unique and an unacknowledged Kafka offset redelivers. Separate cases cover malformed and delayed events, batch/stream parity, duplicate conflicts, a failed DLQ send, HTTP metrics and SIGTERM.

Without a broker, run `uv run --locked pytest -q -m 'not integration'`. To limit the isolated run to integration tests, use `-m integration`. The replay benchmark and its results are in [BENCHMARKS.md](BENCHMARKS.md). To stop the isolated broker with its volume intact, run

```sh
docker compose -p "$AEROSENTINEL_TEST_COMPOSE_PROJECT" -f infra/compose.yaml \
    --profile streaming down
```

## Layer 1 recorded results

29 December 2026 · Apple M4 arm64 · macOS 26.5.1 · Python 3.12.16 · Redpanda 26.2.4

- The source checksum matched the 8,192,212-byte UCI archive. A complete parse produced 420,768 observations.
- The full local suite passed, including 32 unit and 5 broker integration tests.
- Ruff lint, formatting, pre-commit hooks and the uv lockfile check passed.
- A one-station, one-day batch accepted 24 records. The corresponding installed streaming CLI smoke acknowledged and durably consumed 24 records.
- Hosted CI configured in Layer 0 remains unrun.

## Layer 2 tests

Run `uv run --locked pytest -q tests/test_lake.py` for contracts, missing and invalid values, duplicates, late arrivals, leakage, legacy inboxes, snapshot integrity and interrupted writes.

With the lake profile running, exercise conditional writes against SeaweedFS.

```sh
docker compose -f infra/compose.yaml --profile lake up -d seaweedfs
AEROSENTINEL_TEST_S3_ENDPOINT=http://127.0.0.1:18333 \
  uv run --locked pytest -q -m lake_integration
```

Set both the S3 test endpoint and the Redpanda test settings above to run the full local suite. The object-store test creates a dedicated bucket and removes it after testing. The Layer 2 benchmark also verified 13 real Parquet files and their recorded row counts with DuckDB. See [BENCHMARKS.md](BENCHMARKS.md#layer-2--local-medallion-materialization).

The complete Layer 2 regression run passed **45 tests in 11.53 seconds**, including all five Redpanda tests and the SeaweedFS integration test. The lockfile, Ruff lint and format hooks, and Compose configuration passed. The SeaweedFS container reported `aarch64`.

## Layer 3 forecasting checks

Run `uv run --locked pytest -q tests/test_forecast.py` for chronological windows, delayed-label cutoffs, preprocessing isolation, baseline fallbacks, configurable horizons and native TreeSHAP coverage. Use the services above for the full suite.

The full local run passed **54 tests in 12.91 seconds**. Lockfile, Ruff lint and formatting checks passed. The real UCI experiment completed both CLI stages. A second selection on the same Gold snapshot matched the first run's parameters, Optuna trials, walk-forward metrics and validation scores exactly. The held-out audit was run once. [Experiment report](docs/experiments/layer3.md)

## Layer 4 lifecycle tests

Use the [lifecycle runbook](docs/runbooks/0005-model-lifecycle.md) to provision PostgreSQL, start the object store and publish or locate a compatible Gold snapshot. Then run from the repository root.

```sh
source scripts/lifecycle-env.sh
export AEROSENTINEL_LAKE_BUCKET=layer3-forecast
export AEROSENTINEL_TEST_LIFECYCLE_SNAPSHOT=SNAPSHOT_ID
uv run --locked pytest -q tests/test_lifecycle.py
```

The real integration case creates a dedicated experiment, registry name and artifact bucket. It verifies model loading, dataset inputs, identical development metrics and estimator checksum under the same manifest and configuration, and idempotent registration. A changed configuration creates a new challenger. A subsequent injected training failure is recorded in both Dagster and MLflow, and neither alias moves. The schedule test resolves the real definitions and checks that repeated evaluation of a fixed tick produces the same run key. Scheduled launching remains opt-in.

The reference job used snapshot `b0751c1cae5e8c2e22f21ba57b6f4889202065801b71d45bbb422366edacea82`. It registered persistence as version 1 with validation MAE 16.0720 and RMSE 41.2917 µg/m³. Registration retries reused the verified version. Separate CLI processes loaded and checked both aliases and ran the standalone evaluation job against the tracked source run. The champion was explicitly bootstrapped after successful registration.

The final full regression run passed **57 tests in 42.72 seconds**, including the real lifecycle, Redpanda and SeaweedFS cases. Ruff lint, formatting, lockfile, Compose configuration and local documentation links passed. Direct PostgreSQL queries confirmed that both tracking and orchestration stored run records in their dedicated databases.

## Layer 5 monitoring tests

Run `uv run --locked pytest -q tests/test_monitoring.py` to exercise drift statistics, missing labels and station degradation, incident lifecycle and cooldowns, immutable evidence, and the real Evidently adapter. The adapter failure test confirms that deterministic detection still runs when Evidently fails.

The installed CLI generated a controlled feature fault, evaluated two windows, and opened an evidence-linked feature incident. Two benchmark runs reproduced identical per-scenario metrics. See the [results and reproduction command](docs/experiments/layer5.md).

The full regression run passed **66 tests in 48.13 seconds**, including the PostgreSQL lifecycle, Redpanda, SeaweedFS and monitoring checks. Ruff lint, format, pre-commit hooks and the lockfile check passed.

## Layer 6 investigation tests

Run `uv run --locked pytest -q tests/test_investigation.py` for MCP inventory and scope checks, read-only evidence, unsupported claims, poisoned text, bounded retries, missing-service handling and supplemental metadata provenance.

To verify the real model after starting local Ollama, run

```sh
AEROSENTINEL_TEST_OLLAMA_URL=http://127.0.0.1:11434 \
  uv run --locked pytest -q -m ollama_integration
```

The live check requires Ollama to issue the MCP tool call and then produce a Pydantic-valid, evidence-supported diagnosis. See the [investigation runbook](docs/runbooks/0007-incident-investigation.md) and [matched benchmark](docs/experiments/layer6.md).

The full Layer 6 regression run passed **73 tests in 72.39 seconds**, including the live Ollama structured-output and MCP tool-call probe and the existing Redpanda, SeaweedFS and PostgreSQL integration cases. Ruff lint, formatting, pre-commit and the lockfile check passed. Dependency deprecation warnings were present.

## Layer 7 recovery and model governance

The [experiment commands](docs/experiments/layer7.md#reproduce) run the deterministic gate tests, controlled PostgreSQL transitions and real MLflow shadow evaluation with JUnit timing properties. The test matrix covers better and worse challengers, station regression, tampering after approval, model-load and training failures, repeated incidents, concurrent requests, rollback, and incorrect agent advice. Additional cases cover bad labels, quality, latency, reproducibility, incident evidence integrity, stale activation, missing approval, the feature lookback around quarantine, and interrupted execution.

For the full regression, follow the [lifecycle setup](docs/runbooks/0005-model-lifecycle.md) and set the two manifest IDs using the experiment commands. Start the local Redpanda broker in a dedicated test project. The local Ollama probe uses the installed Qwen model described in the Layer 6 section.

```sh
export AEROSENTINEL_KAFKA_PORT=29092
export AEROSENTINEL_TEST_COMPOSE_PROJECT=aerosentinel-layer1-layer7
docker compose -p "$AEROSENTINEL_TEST_COMPOSE_PROJECT" -f infra/compose.yaml \
  --profile streaming up -d --wait redpanda
export AEROSENTINEL_TEST_KAFKA_BROKERS=127.0.0.1:29092
export AEROSENTINEL_TEST_S3_ENDPOINT=http://127.0.0.1:18333
export AEROSENTINEL_TEST_OLLAMA_URL=http://127.0.0.1:11434
export CREWAI_DISABLE_TELEMETRY=true OTEL_SDK_DISABLED=true
uv run --locked pytest -q -o junit_family=legacy --junitxml=.aerosentinel/layer7-tests.xml
uv run --locked ruff check .
uv run --locked ruff format --check .
uv lock --check
```

The installed recovery CLI returned valid JSON for `active`, `load-active` and `status` on an isolated governed deployment. A noninteractive attempt to approve returned exit 1 with the local-terminal requirement.

The final full regression run passed **96 tests in 134.99 seconds** on Apple Silicon, with Redpanda, PostgreSQL, SeaweedFS and the local Ollama probe enabled. The run reported 31 dependency warnings. Ruff lint, Ruff formatting, both pre-commit hooks, the uv lockfile check and local documentation links passed.

## Layer 8 private operations API

The API suite provisions its Alembic revision in a dedicated `aerosentinel_ops_test` PostgreSQL database. It covers role boundaries, protected OpenAPI, concurrent idempotency, pagination and filters, response validation, checksummed incident evidence, worker interruption and approval. The promotion and rollback test uses the real Layer 7 PostgreSQL ledger with controlled model outputs. The live forecast test loads the registered package, reads checksummed Gold features, persists attribution and verifies a real Layer 7 denial on a drift-only incident.

Start the local services and prepare the separate development and April Gold snapshots from the [Layer 7 experiment commands](docs/experiments/layer7.md#reproduce). In an isolated MLflow registry namespace, use the [lifecycle setup](docs/runbooks/0005-model-lifecycle.md) and [governance initialization](docs/runbooks/0008-governed-recovery.md) to create a verified champion before running the live case. The isolated registry name is the value of `AEROSENTINEL_TEST_API_MODEL`.

```sh
uv run --locked python scripts/init_lifecycle_db.py --with-api-test-db
source scripts/lifecycle-env.sh
api_test_password=$(cat .aerosentinel/secrets/aerosentinel_ops_test_password)
api_test_port=${AEROSENTINEL_POSTGRES_PORT:-15432}
export AEROSENTINEL_TEST_API_URI="postgresql://aerosentinel_ops_test:${api_test_password}@127.0.0.1:${api_test_port}/aerosentinel_ops_test"
unset api_test_password api_test_port
export AEROSENTINEL_LAKE_BUCKET=layer3-forecast
export AEROSENTINEL_TEST_API_MODEL=ISOLATED_GOVERNED_REGISTRY_NAME
export AEROSENTINEL_TEST_RELEASE_SNAPSHOT=APRIL_SNAPSHOT_SHA256
uv run --locked pytest -q tests/test_api.py
```

For the full local regression, keep those variables and add the broker, lifecycle, lake and Ollama variables from the Layer 7 and earlier sections. Run `uv run --locked pytest -q`. The installed Uvicorn process also passed the [runbook probes](docs/runbooks/0009-operations-api.md#read-service-state) with the restricted PostgreSQL runtime account. The checks confirmed that the runtime account can insert jobs and lacks schema creation and job deletion privileges. Source and wheel builds passed, and the wheel included both Alembic migration modules.

The full Layer 8 regression passed **102 tests in 140.85 seconds**, including six API integration tests, with no skips. Ruff lint, formatting, both pre-commit hooks, the lockfile check and local documentation links passed. The run reported 31 dependency warnings.

## Layer 9 Control Center

Use the [Control Center startup steps](docs/runbooks/0010-control-center.md), configured with a governed test model and a real Gold snapshot. The clean npm install, ESLint, TypeScript, and optimized Next.js production build passed on native Apple Silicon. The frontend uses Next.js 16.5.3's Webpack option. Turbopack's internal CSS helper could not bind a port in the test environment.

```sh
npm --prefix web ci
npm --prefix web run lint
npm --prefix web run typecheck
NEXT_TELEMETRY_DISABLED=1 npm --prefix web run build
```

The full backend regression passed **104 tests in 99.75 seconds** with no skips. The eight API tests cover real MLflow and Gold feature reads, point-in-time labels, committed streaming counter deltas and resets, and simulation authorization and isolation. Ruff lint, formatting, and the uv lock check passed.

The desktop Chromium walkthrough used the production build with a test registry and local API. It recorded 36 forecasts from the verified model on two UCI replay windows and read 48 committed records from the isolated Redpanda replay. It navigated all seven pages, inspected the Gold quality manifest, selected a station and its plotted values, opened the tracked experiment, followed an incident timeline into checksummed evidence, displayed governed rejection history, and verified a filtered empty result. It also checked a missing registry version error.

For the mutation walkthrough, submit the performance degradation scenario with the operator key and inspect the completed, marked result in Failure Simulation. The browser test verified that a cross-origin request was denied and the same-origin submission completed. The API test independently verified that running the simulation left operational incident history unchanged. The mobile walkthrough used a 390 px viewport with no document overflow. The browser reported no uncaught runtime exceptions.

## Layer 10 local infrastructure and telemetry

The [infrastructure runbook](docs/runbooks/0011-local-infrastructure.md) reproduces Compose startup, the UCI replay and an isolated trace probe. The 108-test final local regression passed with zero skips. The trace tests check parent continuity, allowlisted context, redacted errors, monitoring-store reads, durable job correlation and the optional local Ollama bridge. Native ARM64 application builds, npm lint and type checks, Compose configuration, and Prometheus configuration passed.

The demo passed its configured health checks and the Collector health probe. Prometheus showed all four scrape targets up. Grafana loaded `aero-pipeline` and `aero-reliability`. Jaeger contained an API-to-worker simulation trace and a 25-span Kafka trace with separate producer and consumer services. A browser-facing Control Center request supplied a correlation ID that appeared in the API's structured request log. The simulation and replay trace checks used an isolated project.

The CI workflow adds a web job, image and configuration validation, and scanners. The local Gitleaks source scan found no secrets. npm audit reported zero production dependency advisories. pip-audit reported 50 advisory records across six existing locked Python packages.

| Package | Locked version | Advisory records |
| --- | --- | ---: |
| cryptography | 46.0.7 | 7 |
| dagster | 1.12.10 | 1 |
| mlflow | 3.8.1 | 38 |
| mlflow-skinny | 3.8.1 | 1 |
| pillow | 13.0.0 | 1 |
| pyarrow | 22.0.0 | 2 |

The Python audit remains a failing gate until its findings are resolved. The hosted workflow has not run. A local reference database credential appeared in a failed test traceback during recovery from the stopped containers. The affected development credentials were rotated before the final regression, which used shorter tracebacks and suppressed captured output.

The demo additionally registered a new verified champion from the UCI replay, served a real forecast, completed a native Ollama investigation over the Docker Desktop bridge and registered a challenger after approved retraining. Stopping the demo's object store kept API liveness at 200 and changed readiness to 503. Readiness returned to 200 after restoring the object store. [Measured runtime evidence](BENCHMARKS.md#layer-10-local-docker-resource-consumption)

## Layer 11 release gate

The complete local regression passed **111 tests in 70.61 seconds with zero skips**. It included the real broker-to-Gold wire contract path, the controlled feature–target shift, the 24-arm recovery comparison using real diagnostic reports, and tampering with a downloaded MLflow package. The final Compose smoke served 24 forecasts and completed an isolated concept-shift simulation with a shared API and worker trace and unchanged operational history. The clean locked Python and npm install and builds passed. The earlier offline clean attempt lacked two cached wheels and was resolved by fetching the locked dependencies.

[Installation and exact reproduction](docs/runbooks/0012-release-validation.md) · [Scenario matrix and measured results](docs/experiments/layer11.md) · [Open findings](docs/RELEASE_AUDIT.md)

Chromium verified the final overview and its historical replay label, and the completed isolated concept simulation. The final redacted Gitleaks scan found no credentials in the source snapshot. The runtime npm audit returned zero findings. The 50 Python advisory records remain open, and hosted CI was not executed.
