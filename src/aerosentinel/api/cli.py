import argparse
import hashlib
import json
import os
import secrets
from pathlib import Path

from aerosentinel.api.contracts import Role


def private_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def keys_init(directory: Path) -> None:
    directory.mkdir(mode=0o700)
    identities = []
    for role in Role:
        token = secrets.token_urlsafe(32)
        with open(directory / f"{role}.token", "x", opener=private_file) as file:
            file.write(token + "\n")
        identities.append(
            {
                "name": f"local-{role}",
                "role": role,
                "sha256": hashlib.sha256(token.encode()).hexdigest(),
            }
        )
    with open(directory / "keys.json", "x", opener=private_file) as file:
        json.dump(identities, file)


def main() -> int:
    parser = argparse.ArgumentParser(prog="aerosentinel-api")
    commands = parser.add_subparsers(dest="command", required=True)
    keys = commands.add_parser(
        "keys-init", help="Create new local API keys in a private directory."
    )
    keys.add_argument("directory", type=Path)
    commands.add_parser("migrate", help="Upgrade the operations database.")
    commands.add_parser("serve", help="Serve HTTP on the local loopback interface.")
    worker = commands.add_parser("worker", help="Execute durable API jobs.")
    worker.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.command == "keys-init":
        keys_init(args.directory)
        return 0

    from aerosentinel.api.settings import APISettings
    from aerosentinel.config import Settings
    from aerosentinel.observability import initialize, serve_metrics

    api = APISettings()
    settings = Settings()
    initialize(f"aerosentinel-{args.command}", settings.log_level)
    if args.command == "serve":
        import uvicorn

        from aerosentinel.api.app import create_app
        from aerosentinel.api.monitor_metrics import MonitorMetrics
        from aerosentinel.api.services import Services

        data = Services(settings, api)
        serve_metrics(collector=MonitorMetrics(data))
        uvicorn.run(
            create_app(api, settings, services=data, schedule_delhi=True),
            host="0.0.0.0" if api.container_network else "127.0.0.1",
            port=api.port,
            proxy_headers=False,
            access_log=False,
        )
        return 0

    from aerosentinel.api.storage import connect

    connection_settings = (
        api.model_copy(update={"database_uri": api.migration_uri})
        if args.command == "migrate" and api.migration_uri
        else api
    )
    engine = connect(connection_settings)
    try:
        if args.command == "migrate":
            from aerosentinel.api.migrate import upgrade

            upgrade(engine, api.runtime_role)
        else:
            from aerosentinel.api.services import Services
            from aerosentinel.api.worker import Worker

            serve_metrics()
            Worker(engine, Services(settings, api)).run(once=args.once)
    except KeyboardInterrupt:
        return 0
    finally:
        engine.dispose()
    return 0
