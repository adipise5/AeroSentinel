#!/bin/bash
set -euo pipefail

setup_lifecycle() {
    source /app/scripts/lifecycle-env.sh
    source /app/scripts/api-env.sh
}

case "${1:-}" in
    bootstrap)
        umask 077
        mkdir -p /provisioning/secrets /runtime/secrets /data/dagster /data/monitoring /viewer
        AEROSENTINEL_LIFECYCLE_SECRETS=/provisioning/secrets python /app/scripts/init_lifecycle_db.py
        if [[ ! -f /provisioning/keys/keys.json ]]; then
            aerosentinel-api keys-init /provisioning/keys
        fi
        for role in mlflow dagster ops_app; do
            install -m 0600 "/provisioning/secrets/aerosentinel_${role}_password" "/runtime/secrets/"
        done
        install -m 0600 /provisioning/keys/keys.json /runtime/keys.json
        install -m 0444 /provisioning/keys/viewer.token /viewer/viewer.token
        install -m 0644 /app/infra/dagster/dagster.yaml /data/dagster/dagster.yaml
        chown -R 10001:10001 /runtime /data
        source /app/scripts/api-env.sh
        api_migration_password=$(cat /provisioning/secrets/aerosentinel_ops_password)
        export AEROSENTINEL_API_MIGRATION_URI="postgresql://aerosentinel_ops:${api_migration_password}@${AEROSENTINEL_POSTGRES_HOST}:${AEROSENTINEL_POSTGRES_PORT}/aerosentinel_ops"
        export AEROSENTINEL_API_RUNTIME_ROLE=aerosentinel_ops_app
        unset api_migration_password
        exec aerosentinel-api migrate
        ;;
    token)
        case "${2:-}" in
            viewer|operator|approver) exec cat "/provisioning/keys/${2}.token" ;;
            *) exit 2 ;;
        esac
        ;;
    api)
        setup_lifecycle
        exec aerosentinel-api serve
        ;;
    worker)
        setup_lifecycle
        exec aerosentinel-api worker
        ;;
    ingestion)
        aerosentinel ingestion topics
        exec aerosentinel ingestion consume --metrics-port "${AEROSENTINEL_METRICS_PORT:-9102}"
        ;;
    cli)
        shift
        setup_lifecycle
        exec "$@"
        ;;
    *)
        exec "$@"
        ;;
esac
