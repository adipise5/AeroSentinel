# Runbook · Start the private operations API

Run commands from the repository root. Follow the [lifecycle setup](0005-model-lifecycle.md) for PostgreSQL, SeaweedFS, Dagster and the feature bucket. Use the [recovery setup](0008-governed-recovery.md) to initialize the governed champion. Select the same registry model and data bucket for the API and worker.

```sh
uv sync --locked
uv run --locked python scripts/init_lifecycle_db.py
uv run --locked aerosentinel-api keys-init .aerosentinel/api-keys
(
  source scripts/api-env.sh migrate
  uv run --locked aerosentinel-api migrate
)
```

The key command creates individual viewer, operator and approver tokens and a private key inventory. It requires a new directory. Keep the directory and PostgreSQL credential files under the ignored workspace. Start the runtime with the operations app role. The migration owner is loaded only in the subshell above.

In the API shell, run

```sh
source scripts/lifecycle-env.sh
source scripts/api-env.sh
uv run --locked aerosentinel-api serve
```

In a second shell with the same environment, run

```sh
source scripts/lifecycle-env.sh
source scripts/api-env.sh
uv run --locked aerosentinel-api worker
```

Port 8080 is the default. Set `AEROSENTINEL_API_PORT` in the API shell to use another local port. `AEROSENTINEL_API_MONITOR_DATABASE` selects the existing Layer 5 history path. Its default is `.aerosentinel/monitoring/history.sqlite`. Keep the service on loopback. Use token files through your HTTP client without adding keys to URLs or sharing terminals with command tracing enabled.

## Read service state

```sh
BASE=http://127.0.0.1:8080
VIEWER=$(cat .aerosentinel/api-keys/viewer.token)
curl -fsS "$BASE/health"
curl -fsS "$BASE/ready"
curl -fsS -H "X-API-Key: $VIEWER" "$BASE/openapi.json" > .aerosentinel/openapi.json
curl -fsS -H "X-API-Key: $VIEWER" "$BASE/v1/champion"
curl -fsS -H "X-API-Key: $VIEWER" "$BASE/v1/incidents?state=open&limit=10"
```

| Endpoint | Purpose and filters |
| --- | --- |
| `POST /v1/predictions` | Forecast from JSON `snapshot`, normalized `station`, and UTC-hour `origin`. Choose an origin at or after the model’s source snapshot end. |
| `GET /v1/predictions` | Persisted forecasts filtered by `station` and `version`. |
| `GET /v1/models`, `GET /v1/champion` | Registry version inventory and authoritative pointer. Models accept a concrete `version` or an opaque `cursor`. |
| `GET /v1/monitoring/metrics`, `GET /v1/data-quality` | Windowed monitor signals with an optional `stream`. |
| `GET /v1/data-quality/snapshots/{snapshot}` | Quality counts from the verified Gold manifest. |
| `GET /v1/incidents`, `GET /v1/incidents/{incident}/history` | Incident summaries and chronological transitions. Filter incident summaries by `stream`, `severity` and `state`. |
| `GET /v1/incidents/{incident}/evidence[/{evidence_id}]` | Current or incident-linked historical checksummed evidence. |
| `GET /v1/jobs/{job_id}`, `GET /v1/jobs` | Job state and typed recovery or investigation outcomes. Job lists filter by `kind`, `state` and `incident`. |
| `GET /v1/investigations`, `/v1/training-jobs`, `/v1/retraining-requests`, `/v1/promotion-decisions`, `/v1/rollback-requests` | Operation-specific job listings. Training jobs show API-governed retraining and link to recorded Dagster and MLflow runs. |

Lists use `limit` from 1 to 100. Follow `next_offset` on operational listings or `next_cursor` on the model registry. Listings are ordered and can change as newer records arrive. The error envelope always carries an error code, message and request ID.

## Submit and approve work

The operator key can submit `POST /v1/incidents/{incident}/investigations`, `/evaluations`, `/retraining`, `/promotions` and `/rollbacks`. Every submission requires an `Idempotency-Key` header. A new request returns 202 and a job URL. Persist the key until the client has confirmed the response. A changed request with the same model, principal and key returns 409.

For example, submit a rules-based diagnosis and inspect the returned job URL.

```sh
OPERATOR=$(cat .aerosentinel/api-keys/operator.token)
INCIDENT=INCIDENT_ID_FROM_HISTORY
curl -fsS -X POST "$BASE/v1/incidents/$INCIDENT/investigations" \
  -H "X-API-Key: $OPERATOR" -H "Idempotency-Key: investigation-demo-01" \
  -H "Content-Type: application/json" -d '{"strategy":"rules"}'
```

Evaluate using the [Layer 7 shadow payload](0008-governed-recovery.md), retrain with a Layer 4 training config, promote with `{"evaluation_id":"LAYER_7_EVALUATION_ID"}`, or submit a rollback without a body. Use the evaluation job’s `recovery_id` as the promotion payload’s `evaluation_id`. Inspect the Layer 7 report and confirm the same incident before approving. Promotion, retraining and rollback jobs move to `awaiting_approval` after the worker creates their Layer 7 requests.

```sh
APPROVER=$(cat .aerosentinel/api-keys/approver.token)
JOB=JOB_UUID_FROM_SUBMISSION
curl -fsS -X POST "$BASE/v1/jobs/$JOB/approve" \
  -H "X-API-Key: $APPROVER" -H "Content-Type: application/json" \
  -d '{"confirm":true}'
curl -fsS -H "X-API-Key: $VIEWER" "$BASE/v1/jobs/$JOB"
```

A job state of `succeeded` means execution returned an outcome. Inspect `result.recovery_state` to see whether Layer 7 completed, queued or rejected the action. If a job is marked `worker_interrupted`, inspect the linked recovery request and its Dagster or MLflow run before proceeding. For an interrupted Layer 7 claim use the existing `recover status` and `recover abandon` workflow after checking the original worker. Model activation still follows Layer 7’s deterministic release policy and explicit alias reconciliation.

The worker supports `--once` for scripted local checks. Restart the API after changing its key inventory. Unset the shell token variables when finished.
