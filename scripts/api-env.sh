# Source from the repository root. Use "migrate" only in the migration shell.
api_secrets_dir=${AEROSENTINEL_LIFECYCLE_SECRETS:-.aerosentinel/secrets}
api_postgres_port=${AEROSENTINEL_POSTGRES_PORT:-15432}
api_db_password=$(cat "$api_secrets_dir/aerosentinel_ops_app_password") || return 1
export AEROSENTINEL_API_DATABASE_URI="postgresql://aerosentinel_ops_app:${api_db_password}@${AEROSENTINEL_POSTGRES_HOST:-127.0.0.1}:${api_postgres_port}/aerosentinel_ops"
export AEROSENTINEL_API_KEYS_FILE="${AEROSENTINEL_API_KEYS_FILE:-.aerosentinel/api-keys/keys.json}"
unset AEROSENTINEL_API_MIGRATION_URI AEROSENTINEL_API_RUNTIME_ROLE
if [ "${1:-}" = migrate ]; then
  api_owner_password=$(cat "$api_secrets_dir/aerosentinel_ops_password") || return 1
  export AEROSENTINEL_API_MIGRATION_URI="postgresql://aerosentinel_ops:${api_owner_password}@${AEROSENTINEL_POSTGRES_HOST:-127.0.0.1}:${api_postgres_port}/aerosentinel_ops"
  export AEROSENTINEL_API_RUNTIME_ROLE=aerosentinel_ops_app
fi
unset api_secrets_dir api_postgres_port api_db_password api_owner_password
