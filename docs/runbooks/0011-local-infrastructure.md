# Runbook · Start and observe AeroSentinel locally

Run from the repository root with Docker Compose v2. The default published ports are loopback-only and configurable through `.env.example`. Keep these services on a trusted local machine.

## Minimal profile

```sh
(
  umask 077
  mkdir -p .aerosentinel/secrets
  test -s .aerosentinel/secrets/postgres_password ||
    openssl rand -hex 32 > .aerosentinel/secrets/postgres_password
)
docker compose -f infra/compose.yaml --profile minimal up -d --wait
docker compose -f infra/compose.yaml --profile minimal ps
python3 scripts/measure_local.py aerosentinel --samples 5 --interval 2
```

Minimal starts PostgreSQL and SeaweedFS. Use the [model lifecycle runbook](0005-model-lifecycle.md) for host-side commands. The optional legacy profiles continue to start only their individual services. Use `--profile telemetry` for Collector, Jaeger, Prometheus, and Grafana without the application containers. Scrape targets for absent services will display as down.

## Demonstration profile

Use an isolated Compose project if you already use the host workflows. Change host ports before starting a second project. If changing the secret file location, provide its absolute path in `AEROSENTINEL_POSTGRES_PASSWORD_FILE`.

```sh
docker compose -f infra/compose.yaml --profile demo up -d --build --wait
docker compose -f infra/compose.yaml --profile demo ps
```

The profile starts the Control Center on `127.0.0.1:3000`, the API on `127.0.0.1:8080`, Grafana on `127.0.0.1:13000`, Prometheus on `127.0.0.1:19090`, and Jaeger on `127.0.0.1:16686`. Grafana uses a loopback-only anonymous viewer. Collector health is at `http://127.0.0.1:13133/`. Host processes can export OTLP/HTTP traces to `http://127.0.0.1:14318/v1/traces`. Application metric listeners stay inside the demo network.

The first run creates isolated database credentials and seeds Alembic state and API keys. The Control Center can open before a model exists. API liveness reports the HTTP server, and readiness requires a verified governed champion plus the operational database and feature bucket.

### Seed real replay data and a champion

In your shell, define these helpers for the selected Compose project.

```bash
aero_compose() { docker compose -f infra/compose.yaml --profile demo "$@"; }
aero_exec() { aero_compose exec -T api /app/infra/entrypoint.sh cli "$@"; }

aero_exec aerosentinel ingestion fetch
aero_exec aerosentinel ingestion replay --station Aotizhongxin --station Changping \
  --station Dingling --start 2013-12-31 --end 2014-04-09 --speed 0
```

Wait for 7,128 unique observations in the inbox before building from a fresh demo. The producer acknowledgement count precedes the consumer's durable commits.

```sh
aero_exec python -c 'import sqlite3; print(sqlite3.connect("/data/ingestion/stream.sqlite").execute("select count(*) from observations").fetchone()[0])'
aero_exec aerosentinel lake build --station Aotizhongxin --station Changping \
  --station Dingling --start 2014-01-01T00:00Z --end 2014-04-01T00:00Z \
  --as-of 2014-04-01T01:00Z --availability historical-replay
```

Use the returned manifest ID in this training configuration. The shell input is read inside the container and stored in its application state volume.

```sh
aero_compose exec -T api sh -c 'cat > /data/training.json' <<'JSON'
{"snapshot":"DEVELOPMENT_MANIFEST_SHA256","train_until":"2014-02-24T00:00:00Z","validation_until":"2014-03-14T00:00:00Z","trials":1}
JSON
aero_exec aerosentinel lifecycle train /data/training.json
aero_exec aerosentinel lifecycle bootstrap-champion VERSION_FROM_TRAINING
aero_compose exec -T api sh -c 'cat > /data/policy.json' <<'JSON'
{"stations":["aotizhongxin","changping","dingling"]}
JSON
aero_compose exec api /app/infra/entrypoint.sh cli aerosentinel recover init /data/policy.json
curl -fsS http://127.0.0.1:8080/ready
```

Type the requested initialization phrase in the interactive terminal. Use the same lake build command with start April 1, end April 8, and cutoff April 8 at 01:00 UTC to build a forecast snapshot beyond development. Follow the [API runbook](0009-operations-api.md) for forecasts, investigations, approvals, and recovery. Historical ingestion simulates replay and commits real offsets. Start the [native Ollama workflow](0007-incident-investigation.md) on Apple Silicon when needed. Rules-based investigation runs entirely within the demo without Ollama. On Docker Desktop, an optional worker bridge reaches the native Ollama daemon without starting another inference service.

```sh
AEROSENTINEL_ALLOW_HOST_OLLAMA=1 AEROSENTINEL_OLLAMA_URL=http://host.docker.internal:11434 \
  aero_compose up -d worker
```

Keep both variables in the environment when recreating the bridged worker. The bridge accepts only the fixed Docker Desktop hostname and still uses a local Ollama model.

### Inspect telemetry from a safe test job

Retrieve the local operator key into an ignored private file and run the trace probe. The probe queues an isolated synthetic simulation. It does not change the champion or production incident ledger.

```sh
(
  umask 077
  mkdir -p .aerosentinel
  aero_compose run --rm --no-deps -T bootstrap token operator > .aerosentinel/demo-operator.token
)
python3 scripts/verify_observability.py --operator-key-file .aerosentinel/demo-operator.token
```

The command prints a trace ID and correlation ID. Retrieve the same trace from Jaeger or Grafana Explore using the provisioned Jaeger source. Match the correlation ID in structured output from `aero_compose logs api worker`. To inspect replay, query Jaeger for `aerosentinel-ingestion-replay` and `kafka.publish`. A replay trace links acknowledges and consumes through Kafka headers. Consumer group lag appears only once Redpanda knows the group. Histograms require actual operations and a scrape interval before rates and p95 calculations appear.

Use Prometheus targets to diagnose missing signals and `aero_compose logs collector jaeger` to inspect trace transport. Training and recovery histograms exclude queue and human approval time. SQLite monitor projections reflect recorded evidence, including a window timestamp, so an old window is visible as old. Simulations store their result separately. Jaeger evicts old traces, and a container restart clears its buffer.

## Measure and stop

```sh
python3 scripts/measure_local.py aerosentinel --samples 7 --interval 2
aero_compose stop
```

Compose stop preserves the named volumes. Use `docker compose -p YOUR_PROJECT ...` consistently for a separate project. For a future cloud design, see the [AWS migration notes](../aws-migration.md).
