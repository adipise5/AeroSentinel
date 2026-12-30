# Runbook · Run the AeroSentinel Control Center

Use Node.js 22 or 24 LTS and npm. On Apple Silicon, use the native Node build. The web app's npm lockfile is independent of the Python uv lockfile.

Start FastAPI and its worker using the [operations API runbook](0009-operations-api.md). Make sure the API and worker point at the same governed registry model. Generate the local API keys there first.

From the repository root, run

```sh
export AEROSENTINEL_WEB_API_URL=http://127.0.0.1:8080
export AEROSENTINEL_WEB_VIEWER_KEY_FILE="$PWD/.aerosentinel/api-keys/viewer.token"
export NEXT_TELEMETRY_DISABLED=1
npm --prefix web ci
npm --prefix web run dev
```

Open [http://127.0.0.1:3000](http://127.0.0.1:3000). The production checks and startup use

```sh
npm --prefix web run lint
npm --prefix web run typecheck
npm --prefix web run build
npm --prefix web run start
```

Keep both HTTP listeners on loopback. The dashboard has access to the local viewer role through its server process. Avoid forwarding its port. The active model, metadata, and incident views indicate dependency failures and missing records independently.

## Populate the data views

- **System Overview and Model Health.** Use the [forecast endpoint](0009-operations-api.md#read-service-state) with a champion-compatible Gold snapshot and its UTC origins. Generate forecasts for a station. The model-health view reads matching labels from that snapshot and calculates scores only when labels have matured. Its plotted values are available in a table.
- **Data Operations.** Start the [Redpanda consumer](0002-historical-ingestion.md) with `--metrics-port 19110`. Set `AEROSENTINEL_API_INGESTION_METRICS_PORT=19110` in the API shell and restart the API. Then run a historical replay. Accepted, duplicate and rejected counters refer to committed offsets since the consumer started. A throughput sample becomes available once the dashboard has taken two valid scrapes. Paste a Gold manifest digest to inspect quality and missing-value counts.
- **Registry and Recovery.** Train and register a candidate through the lifecycle workflow. Use an approved recovery workflow and valid release evidence to populate comparisons and decisions. The dashboard's Recovery Center reads the Layer 7 ledger, while its retraining jobs come from the Layer 8 queue.
- **Incident Center.** Run Layer 5 monitoring against the history configured in `AEROSENTINEL_API_MONITOR_DATABASE`. Open an incident and select a timeline event to inspect its checksummed evidence. Investigation reports submitted through Layer 8 appear when the worker completes them.

For example, with a compatible release snapshot and the Layer 8 default API port, post a forecast and inspect the result in the dashboard.

```sh
VIEWER=$(cat .aerosentinel/api-keys/viewer.token)
SNAPSHOT=APRIL_RELEASE_MANIFEST_SHA256
curl -fsS http://127.0.0.1:8080/v1/predictions \
  -H "X-API-Key: $VIEWER" -H "Content-Type: application/json" \
  -d "{\"snapshot\":\"$SNAPSHOT\",\"station\":\"aotizhongxin\",\"origin\":\"2014-04-03T04:00:00Z\"}"
unset VIEWER
```

## Run a failure simulation

Open Failure Simulation, choose a fault and seed, then enter the local **operator** token from the keys directory. The workspace viewer key is for reads. The form sends the operator token only for the submission. The worker evaluates synthetic data with the real detector and writes the marked report into Simulation history. It never writes to the monitoring or release ledgers.

If the job stays queued, confirm the API worker is running against the same operations database and registry model. If the browser could not confirm submission, retry with the same scenario and seed in the same form session to reuse the idempotency key.

[Architecture and source boundaries](../adr/0011-local-control-center.md)
