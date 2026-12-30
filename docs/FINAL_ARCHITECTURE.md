# AeroSentinel final architecture

AeroSentinel is a single-machine ML reliability prototype for one-hour-ahead PM2.5 forecasting. Docker Compose runs the local services. The backend and UI also run directly on the host. Ports publish to loopback, and state is split by purpose.

```mermaid
flowchart LR
    U["Pinned UCI archive and provenance"] --> B["Batch ingestion"]
    U --> P["Historical replay producer"]
    P --> K["Redpanda topics, offsets and DLQ"]
    K --> S["SQLite receipt journal"]
    B --> S
    S --> W["Polars and Pandera transformations"]
    W --> D["Checksummed Bronze, Silver and Gold Parquet in SeaweedFS"]
    D --> T["Dagster development jobs and frozen evaluation"]
    T --> M["MLflow runs, registry and artifacts"]
    M --> G["PostgreSQL release ledger and active digest"]
    D --> A["FastAPI prediction and operations API"]
    G --> A
    A --> O["PostgreSQL operation queue and prediction records"]
    O --> Q["Separate durable worker"]
    Q --> G
    A --> N["Next.js Control Center"]
    E["Prediction receipts, observations and mature labels"] --> R["Monitor and SQLite evidence history"]
    R --> A
    R --> I["Read-only MCP and advisory diagnosis"]
    I --> Q
    H["Authenticated operator and separate approver"] --> A
    K & A & Q --> X["Prometheus and Grafana"]
    P & A & Q --> Y["OpenTelemetry Collector and Jaeger"]
```

## Contracts that preserve correctness

- **Ingestion and availability.** Kafka offsets advance after durable receipt processing and DLQ delivery when required. Source-scoped IDs and station-hour checks cover duplicate and conflicting records. Historical replay explicitly simulates availability. Gold features and labels are separate, so serving can read the feature partition alone.
- **Forecast evaluation.** Development folds, final test, and later shadow release windows have separate roles. Build and model checksums pin the data and code used for each decision.
- **Release authority.** The PostgreSQL deployment row is the active-version authority. A promotion requires evidence, matching generation, a passing evaluation and distinct approval on the API path. The model pointer and audit event commit together. The MLflow champion alias is reconciled afterward.
- **Investigation isolation.** MCP exposes incident-scoped evidence. An agent returns a validated advisory report. It has no tool to train, promote or roll back a model. The rule-based diagnosis is the default.
- **Operability.** The application exposes health and readiness, retains durable jobs across API restarts and surfaces interruptions for review. Prometheus tracks bounded dimensions. Individual request and job identifiers appear in structured logs and traces.

[Architecture decisions](adr/) · [Audit and known limitations](RELEASE_AUDIT.md) · [Local infrastructure and measurement](runbooks/0011-local-infrastructure.md)
