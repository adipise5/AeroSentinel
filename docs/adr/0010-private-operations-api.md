# ADR 0010 · Private API and durable operational jobs

## HTTP and identity

FastAPI serves versioned routes and Pydantic contracts for a single configured registry model. Uvicorn binds to IPv4 loopback, disables forwarded-header trust and checks the request Host. The two probes expose coarse status. Everything else, including OpenAPI, requires an API key. The startup key inventory stores SHA-256 digests of random keys in a private file. It assigns separate viewer, operator and approver identities. Requesters submit jobs, and a different approver must confirm high-risk work. A worker records that actor in Layer 7. The Layer 6 agent has no HTTP credentials or action tools. The API errors use fixed messages and per-request identifiers. [FastAPI security documentation](https://fastapi.tiangolo.com/reference/security/)

## Data ownership

A dedicated PostgreSQL database holds API job state, idempotency metadata and served prediction records. SQLAlchemy manages transactions. Alembic applies explicit revisions with the local migration owner. The operations runtime role has data privileges on the API tables. MLflow remains the model registry, and the Layer 7 PostgreSQL pointer remains the release authority. Monitoring history and evidence are exposed from a read-only SQLite connection and validated against their checksums. The verified Gold manifest remains the source of snapshot quality counts. This preserves the existing producers and avoids copying evidence into a second store.

## Forecast serving

Each forecast pins a specific deployment generation and immutable artifact digest. The process caches one verified model, reloading after a pointer change. The API retrieves one feature row by snapshot, station and UTC hour. It reads the feature dataset and applies the model’s training cutoff, feature availability, forecast horizon and quarantine checks. Predictions carry both the forecast origin and the actual generation timestamp, so historical replay is identifiable. Readiness checks the operations revision, governed model and feature bucket.

## Job execution

HTTP submissions commit a queued job and return 202 plus a status URL. The key is scoped to the configured model and requesting principal. The stored fingerprint covers the validated action, incident and normalized payload. An identical retry returns the existing job, and a changed request with the same key returns a conflict. PostgreSQL serializes queue claims. One worker per model holds a database advisory lock and resumes queued work after restart. High-risk requests first enter Layer 7’s approval state. The worker resumes them only after the API records a distinct authenticated approver, then executes the existing deterministic checks. [SQLAlchemy row locking](https://docs.sqlalchemy.org/en/20/core/selectable.html#sqlalchemy.sql.expression.GenerativeSelect.with_for_update)

If the worker stops during execution, its replacement marks the job failed with an interruption code. The operator inspects the linked Layer 7 request and Dagster run before deciding how to proceed. This preserves Layer 7’s deduplication and avoids automatically repeating external side effects. PostgreSQL, MLflow, and Dagster operations span separate transactions. The runbook documents reconciliation and cleanup.

## Operational scope

Keys are managed by the local OS account and service restart loads rotated keys. HTTP is loopback-only. A browser UI, network identity federation, continuous telemetry collection and multi-host worker coordination remain later layers.
