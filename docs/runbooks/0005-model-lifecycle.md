# Runbook · Train and register a local PM2.5 model

Start PostgreSQL and a local object store from the repository root. If reusing the Layer 3 reference, start its SeaweedFS volume using the [forecasting runbook](0004-forecasting.md). Another lake bucket can be selected with `AEROSENTINEL_LAKE_BUCKET`.

```sh
uv sync --locked
(
  umask 077
  mkdir -p .aerosentinel/secrets
  test -s .aerosentinel/secrets/postgres_password ||
    openssl rand -hex 32 > .aerosentinel/secrets/postgres_password
)
docker compose -p aerosentinel-layer4 -f infra/compose.yaml \
  --profile metadata up -d --wait postgres
uv run --locked python scripts/init_lifecycle_db.py
mkdir -p .aerosentinel/dagster
cp -n infra/dagster/dagster.yaml .aerosentinel/dagster/dagster.yaml
source scripts/lifecycle-env.sh
```

The setup provisions `aerosentinel_mlflow` and `aerosentinel_dagster` with separate local credentials. The environment script exports their URIs from ignored credential files. The PostgreSQL host port defaults to 15432. The registry model, experiment and S3 artifact bucket default to `aerosentinel-pm25`, `pm25-development` and `aerosentinel-models`. Override them with `AEROSENTINEL_MLFLOW_MODEL`, `AEROSENTINEL_MLFLOW_EXPERIMENT` and `AEROSENTINEL_MLFLOW_ARTIFACT_BUCKET`.

## Upgrade existing metadata databases

When moving an existing installation from MLflow 3.8 or Dagster 1.12, stop workflows and services that use the databases and back up both databases. Keep PostgreSQL running and apply migrations with the new locked dependencies before restarting the application.

```sh
uv sync --locked
source scripts/lifecycle-env.sh
uv run --locked mlflow db upgrade "$AEROSENTINEL_MLFLOW_TRACKING_URI"
uv run --locked dagster instance migrate
```

Check the champion with `uv run --locked aerosentinel lifecycle load champion` when a champion exists. Keep the backups until the registry and Dagster run history have been verified. [MLflow upgrade guidance](https://www.mlflow.org/docs/latest/self-hosting/migration/)

## Run and inspect the lifecycle

Create `.aerosentinel/layer4-config.json` from this format. Substitute the checksum returned by your Gold build and choose cutoffs inside that snapshot.

```json
{
  "snapshot": "b0751c1cae5e8c2e22f21ba57b6f4889202065801b71d45bbb422366edacea82",
  "train_until": "2014-02-24T00:00:00Z",
  "validation_until": "2014-03-14T00:00:00Z",
  "trials": 6
}
```

Set `AEROSENTINEL_LAKE_BUCKET=layer3-forecast` for the reference manifest. Run training and inspect the registered model.

```sh
uv run --locked aerosentinel lifecycle train .aerosentinel/layer4-config.json
uv run --locked aerosentinel lifecycle load challenger
uv run --locked aerosentinel lifecycle status MLFLOW_RUN_ID
uv run --locked aerosentinel lifecycle evaluate MLFLOW_RUN_ID
```

The command prints the new Dagster run ID and the registry's original source run ID. An exact candidate retry can return an existing model version. Use the training asset's MLflow metadata in Dagster to find the newest attempt. The evaluation job is repeatable and returns the verified development report from a previous successful evaluation.

To initialize the champion, explicitly supply a verified version. If another version already holds the alias, bootstrap returns an error.

```sh
uv run --locked aerosentinel lifecycle bootstrap-champion VERSION
uv run --locked aerosentinel lifecycle load champion
```

Both model inspection commands download the registered model from S3, verify the artifact checksum and reproduce the recorded predictions. After governance initialization, champion inspection reads the active deployment pointer. [Governed recovery operations](0008-governed-recovery.md)

## Asset graph and weekly schedule

```mermaid
flowchart LR
    B["Bronze events (external)"] --> S["Silver observations (external)"]
    S --> GF["Gold features (external)"]
    S --> GL["Gold labels (external)"]
    GF --> V["Verified Gold manifest"]
    GL --> V
    V --> T["Tracked training run"]
    T --> E["Development evaluation and artifact"]
    E --> R["Registered candidate and challenger"]
    R --> C["Explicit champion bootstrap"]
```

The lake CLI publishes the external assets. The materialized Dagster assets verify their manifest, train on development data, reproduce validation scores and register the candidate. A standalone evaluation job accepts a tracked run ID. The final test audit from Layer 3 stays outside these jobs.

```sh
export AEROSENTINEL_TRAINING_CONFIG="$PWD/.aerosentinel/layer4-config.json"
uv run --locked dagster dev -m aerosentinel.lifecycle.definitions -h 127.0.0.1 -p 3000
```

Enable `weekly_pm25` in Dagster when ready. It runs Mondays at 03:00 UTC. Schedule evaluations with a missing configuration path setting skip the tick. Dagster persists run and tick histories in its PostgreSQL database.

Manifest verification and registration retry twice with bounded backoff. An MLflow `FAILED` training run carries an exception type tag. An evaluation error records a failed evaluation tag and blocks registration. A Dagster run can fail before MLflow creates a run, for example when manifest verification fails. Retry after correcting the input or service, then inspect the new Dagster and MLflow attempts.
