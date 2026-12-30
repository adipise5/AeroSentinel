# AeroSentinel · Possible migration to AWS

This document describes a future design. Layer 10 was run on one local Apple Silicon machine. No AWS environment or cloud performance measurements were created.

| Local component | Candidate AWS deployment | Work required |
| --- | --- | --- |
| Python API, worker, Control Center | ECR images, ECS tasks on ARM64 Fargate or EC2 | Establish a private VPC, task health checks and HTTPS. Use authenticated ingress for operators and an internal route for the API. Set runtime architecture in task definitions and validate wheel and image compatibility. |
| PostgreSQL roles, registries and jobs | RDS for PostgreSQL in private subnets | Migrate MLflow, Dagster and operations databases separately. Verify dedicated roles and TLS, run the Alembic migration as a restricted owner, and rehearse point-in-time restore and atomic promotion under load. |
| SQLite inbox and monitoring evidence | PostgreSQL ingestion/evidence ledger or another transactional store | Preserve source IDs, open-incident snapshots and offset-commit ordering. Replace the local WAL handoff before running tasks on multiple hosts. Keep durable evidence checksums and separate simulation data. |
| SeaweedFS and artifact manifests | Private S3 buckets with versioning | Replace local unsigned requests with IAM role signing. Preserve object keys and manifests, revalidate hashes, and plan registry URI cutover before activation. Scope write access to data producers and artifact publishers. |
| Redpanda | Amazon MSK or a private Kafka-compatible cluster | Enable encrypted Kafka transport and choose authentication. Configure client credentials and broker discovery. Validate group offset semantics and translate broker metrics and alert queries to the selected service. |
| Prometheus, Grafana, Jaeger and JSON logs | OpenTelemetry collectors, managed Prometheus/Grafana or self-hosted equivalents, and CloudWatch Logs with a trace backend | Migrate OTLP and scrape configurations, enforce retention and cardinality budgets, and verify that correlation IDs appear across the API and worker. Recheck metric compatibility after switching brokers. |
| Local Ollama | A separately sized private inference host or a host-local agent where required | Preserve advisory-only agent capabilities. Evaluate memory, inference costs and approval boundaries before exposing any inference service. |

Use ECS task roles, private security groups, a managed secret store, and operator-specific identities. The local dashboard's viewer file and loopback binding are a single-workspace design. Introduce authenticated ingress and identity-aware read policies before opening a network route. Put budgets and explicit environment limits in place before provisioning resources.

A migration rehearsal should replay a checksummed dataset in a sandbox account, verify consumer offsets and manifest checksums, reproduce forecast accuracy and model activation, exercise rollback, and measure resource use and cost against requirements. Restore tests and a rollback plan should precede cutover. The local benchmark should only inform the first task sizing experiment.

[ECS ARM64 runtime](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-arm64.html) · [RDS for PostgreSQL](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_PostgreSQL.html) · [Amazon MSK IAM access control](https://docs.aws.amazon.com/msk/latest/developerguide/iam-access-control.html) · [AWS Distro for OpenTelemetry](https://aws.amazon.com/otel/)
