# Runbook · Investigate a monitoring incident

Start a local Ollama server with cloud features disabled. The reference experiment used the existing `qwen3.5:4b` tag with digest `2a654d98e6fba55d452b7043684e9b57a947e393bbffa62485a7aac05ee4eefd`. Use its matching local image when reproducing the measurements.

```sh
uv sync --locked
OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1 ollama serve
```

With the server active, generate an isolated fixture and use the returned incident ID. For a previously monitored incident, omit the database override to read `.aerosentinel/monitoring/history.sqlite`.

```sh
uv run --locked aerosentinel investigate --database .aerosentinel/investigation-demo.sqlite fixture feature
uv run --locked aerosentinel investigate --database .aerosentinel/investigation-demo.sqlite probe INCIDENT_ID
uv run --locked aerosentinel investigate --database .aerosentinel/investigation-demo.sqlite run INCIDENT_ID
uv run --locked aerosentinel investigate --database .aerosentinel/investigation-demo.sqlite run INCIDENT_ID --strategy single
uv run --locked aerosentinel investigate --database .aerosentinel/investigation-demo.sqlite run INCIDENT_ID --strategy multi
```

Use `--endpoint` or `AEROSENTINEL_OLLAMA_URL` to select a different loopback port. The default `rules` strategy does not require an Ollama server. An optional `--metadata` points to a trusted local JSON export from `aerosentinel lifecycle load champion` or the equivalent challenger command. An optional `--history` points to the matching local Layer 3 or MLflow `selection.json`. When a registered model has no SHAP analysis, the report records that gap.

| MCP tool | Read-only projection |
| --- | --- |
| `get_incident_evidence` | Opening signal, affected model and station context, and evidence references |
| `get_data_quality_report` | Schema, missingness, invalid observation and freshness facts |
| `get_drift_report` | Feature and prediction distribution facts |
| `get_prediction_metrics` | Delayed performance, coverage, prediction drift and latency evidence |
| `get_station_metrics` | Station-level errors, coverage and data freshness facts |
| `get_feature_analysis` | Up to three known feature names and validated SHAP magnitude values |
| `get_training_history` | Matching validation metrics and development refit count |
| `get_model_metadata` | Version-bound validation metrics and configured forecast horizon |

Ollama requests use a 4,096-token context, at most 120 generated tokens, a per-call timeout of 35 seconds and a 100-second inference budget. Transient transport errors and malformed structured outputs each get one retry. Each investigation allows at most eight actual MCP tool calls, including retries, and only on its assigned incident. Model availability and inference errors produce an advisory, undetermined result. The service emits JSON to stdout, and CrewAI logs go to stderr.

Run the matched comparison with `uv run --locked aerosentinel investigate benchmark`. It uses temporary copies of controlled monitoring incidents and records one result per method per incident. See the [comparison report](../experiments/layer6.md).
