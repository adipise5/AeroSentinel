# ADR 0012 · Local telemetry and container profiles

## Compose deployment

The `minimal` profile starts PostgreSQL and SeaweedFS. `demo` adds Redpanda, the API, worker and consumer, the Control Center and the telemetry services. The existing `lake`, `metadata` and `streaming` profiles still support layer-by-layer development. Use `telemetry` independently when developing against the host processes. Demo initialization creates local database roles, migrates operations metadata, and provisions API credentials. The model remains uninitialized until a trained and verified champion is explicitly selected. [Compose profiles](https://docs.docker.com/compose/how-tos/profiles/)

Python and Webpack builds use locked dependencies and base image digests. The Python application and web runtime run under non-root accounts. The bootstrap uses a scoped privileged container for local file ownership and PostgreSQL provisioning. The web container only mounts the viewer token. Database, object, broker, application and Prometheus data use named volumes. Bounded trace storage is kept in memory. Host-side publications bind to loopback. Container DNS connects private services.

## Trace and log context

The API creates or validates a correlation ID, propagates W3C trace context, and writes a structured request completion log using the route template. Kafka replay injects trace headers and the consumer extracts them before validation, DLQ handling and offset commit. Alembic adds an allowlisted trace-context column to each durable API job. On claim, the worker resumes the submitted trace and creates child operation spans. Promotion still uses the Layer 7 release engine. IDs remain in traces and logs, where a single request can be inspected. Metrics use bounded dimensions such as operation, outcome, rule and strategy. [OpenTelemetry Python context propagation](https://opentelemetry.io/docs/languages/python/propagation/)

The Collector receives OTLP/HTTP, bounds memory and batches traces to Jaeger. The Control Center forwards request headers to the API, with a shared browser-request correlation ID. The supported span boundaries are FastAPI, the durable worker, Kafka producers and consumers, and explicit Python operations. The database engine, object store, Ollama, and browser have no separately instrumented server spans in this layer.

## Metrics sources

Prometheus scrapes three private process exporters and Redpanda. Existing ingestion counters measure acknowledged offsets. Redpanda's broker-computed gauges supply per-group lag. Prediction, investigation, training and recovery durations measure active execution. The API projects the existing monitoring evidence at scrape time so finite CLI monitor runs still contribute mature-label error, invalid inputs and incident counts after the process exits. Process CPU and resident memory use `psutil`. `docker stats` captures resource use of all profile containers without a privileged exporter. Grafana provisions two dashboards and a Jaeger data source from checked-in definitions. [Redpanda metrics](https://docs.redpanda.com/streaming/current/manage/monitoring/) · [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/)

## Operational boundaries

The dashboard and Jaeger UI are for a trusted local workspace. Prometheus keeps at most seven days or its configured storage target. Jaeger evicts old traces and loses them on restart. A finite standalone training or investigation CLI can export spans but its process metrics are sampled only when it runs under a scraped process. The Docker demo supports the deterministic investigator with no inference daemon. Actual LLM investigations can use the explicitly enabled Docker Desktop bridge to native Ollama on macOS, preserving Metal acceleration. External CI and cloud deployment are separate from the local verification in this layer.
