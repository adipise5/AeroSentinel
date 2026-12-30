# Runbook · Local bootstrap

## Python foundation

Run from the repository root.

```sh
uv python install 3.12
uv sync --locked
uv run --locked pre-commit install
uv run --locked aerosentinel doctor
```

On Apple Silicon, the diagnostic should report `arm64`. For status 2, check exported `AEROSENTINEL_WORKSPACE_DIR` and `AEROSENTINEL_LOG_LEVEL`. Workspace paths resolve from the current working directory. See the [settings table](../../README.md#quick-start) for accepted values.

If a cache directory is read-only, point `UV_CACHE_DIR` or `PRE_COMMIT_HOME` at a writable cache. With a provisioned environment, run `uv run --no-sync --offline aerosentinel doctor` for an offline check. See [TESTING.md](../../TESTING.md) for acceptance tests.

## Optional Docker profiles

With Docker running, use the streaming profile to start the single local broker.

```sh
docker compose -f infra/compose.yaml --profile streaming up -d --wait --wait-timeout 90
```

For the metadata profile, create a local password file if one does not exist. This preserves an existing password on reruns.

```sh
(
  umask 077
  mkdir -p .aerosentinel/secrets
  password_file=.aerosentinel/secrets/postgres_password
  if ! test -s "$password_file"; then
    openssl rand -hex 32 > "$password_file"
  fi
)
docker compose -f infra/compose.yaml --profile metadata up -d --wait --wait-timeout 90
```

The PostgreSQL image uses that password to initialize a new volume. Updating the file alone does not rotate credentials in an existing database. The services listen at `127.0.0.1:19092` and `127.0.0.1:15432` by default. See `.env.example` for host port overrides and the alternative password file location. Compose resolves the relative secret path from `infra/`.

Use `docker info` to check daemon connectivity and the following commands for a health check or normal stop. The stop command retains both named volumes.

```sh
docker compose -f infra/compose.yaml --profile '*' ps
docker compose -f infra/compose.yaml --profile '*' logs --tail=50
docker compose -f infra/compose.yaml --profile '*' stop
```
