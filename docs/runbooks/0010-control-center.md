# Runbook · Run the AeroSentinel Control Center

Use Node.js 22 or 24 LTS and npm. On Apple Silicon, use the native Node build. The web app's npm lockfile is independent of the Python uv lockfile.

Start FastAPI using the [operations API runbook](0009-operations-api.md) and generate the local API keys there first. Run the API and Delhi CLI against the same workspace directory.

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

Keep both HTTP listeners on loopback. The dashboard uses a viewer key through its server process.

## Populate the Delhi views

Use the [Delhi OpenAQ runbook](0014-delhi-openaq.md) to backfill station history, evaluate the one-hour baseline, and optionally poll live observations.

- **System Overview** shows stations with readings, available forecasts, and the selected source.
- **Data Operations** shows the selected station’s recent measurements and collection status or the archive observation count.
- **Model Health** charts the hourly observations and forecasts. Open the plotted values table to inspect the exact timestamps and concentrations.
- **Model Registry** describes the Delhi baseline and displays the evaluated archive metrics and snapshot digest.

Choose **Live collection** or **Historical archive** to inspect either source explicitly. The initial view uses the archive until the local collector has activity. The dashboard refreshes the live source while the tab is visible. Delhi incident history, release governance, and failure simulation have yet to be configured for this baseline.

[Architecture and source boundaries](../../ARCHITECTURE.md#delhi-pm25-workflow)
