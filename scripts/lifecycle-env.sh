# Source from the repository root after initializing the lifecycle databases.
secrets_dir=${AEROSENTINEL_LIFECYCLE_SECRETS:-.aerosentinel/secrets}
postgres_port=${AEROSENTINEL_POSTGRES_PORT:-15432}
mlflow_password=$(cat "$secrets_dir/aerosentinel_mlflow_password")
dagster_password=$(cat "$secrets_dir/aerosentinel_dagster_password")
export AEROSENTINEL_MLFLOW_TRACKING_URI="postgresql://aerosentinel_mlflow:${mlflow_password}@${AEROSENTINEL_POSTGRES_HOST:-127.0.0.1}:${postgres_port}/aerosentinel_mlflow"
export AEROSENTINEL_DAGSTER_STORAGE_URI="postgresql://aerosentinel_dagster:${dagster_password}@${AEROSENTINEL_POSTGRES_HOST:-127.0.0.1}:${postgres_port}/aerosentinel_dagster"
export DAGSTER_HOME="${DAGSTER_HOME:-$PWD/.aerosentinel/dagster}"
unset secrets_dir postgres_port mlflow_password dagster_password
