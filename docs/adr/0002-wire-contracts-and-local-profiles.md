# ADR 0002 · Wire contracts, developer checks and optional infrastructure

Accepted 29 December 2026

| Decision | Rationale and consequence |
| --- | --- |
| Keep Git hooks and CI checks in the locked uv environment | Local pre-commit hooks call Ruff from the same lockfile as CI, avoiding separate hook environments or duplicate Ruff pins. Hooks check staged Python files and leave edits to the developer. Tests run separately. |
| Validate environment values at the CLI boundary | Prefixed Pydantic Settings keeps application configuration typed and the local setup predictable. The sample environment file contains paths and settings. Python reads exported variables explicitly. |
| Use stdlib logging with a JSON formatter | This keeps the foundation service-free and allows later collectors to read the same stderr stream. UTC timestamps, severity, logger, message and optional event/correlation fields support diagnostics. The formatter includes the exception class and omits exception messages and arbitrary extra fields. Callers should pass safe log messages. |
| Share four versioned Pydantic contracts in one module | Producers and consumers get a common set of wire invariants without adding a schema registry. Source-scoped event identity and separate event/ingestion times support replay. Concrete model versions support reproducible prediction attribution. Window bounds, evidence IDs and artifact lineage support later auditing. Strict unknown-field handling requires a coordinated schema change if the wire shape changes. Domain rules belong in the corresponding application layer. |
| Group Redpanda and PostgreSQL into separate Compose profiles | Opt-in profiles keep Python tests independent of Docker and let the M4 run only the infrastructure in use. A single local broker uses Community features and source-available terms. PostgreSQL 17 follows the planned metadata store. Both exact multi-platform image indexes contain Linux arm64 and amd64 manifests. |
| Scope service exposure and credentials locally | Published listeners bind to 127.0.0.1. Named volumes support restart persistence. PostgreSQL reads a generated password from a file in the ignored workspace. Its bootstrap account is for local setup. Dedicated app and MLflow roles arrive with their consumers. |
| Keep Ollama outside this Compose file | Native Ollama is planned for Layer 6 so Apple Silicon inference can use the host runtime. Later application and observability services receive profiles with their first integration. |

Upstream references include the [Compose profiles guide](https://docs.docker.com/compose/how-tos/profiles/), [Redpanda single-broker configuration](https://docs.redpanda.com/labs/docker-compose/single-broker/), [Redpanda licensing](https://docs.redpanda.com/streaming/current/get-started/licensing/overview/), and the [official PostgreSQL image](https://hub.docker.com/_/postgres).
