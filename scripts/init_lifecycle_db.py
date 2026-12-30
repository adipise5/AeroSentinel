"""Create dedicated local databases and credentials with the Compose bootstrap role."""

import argparse
import os
import secrets
from pathlib import Path

import psycopg2
from psycopg2 import sql

DATABASES = ("aerosentinel_mlflow", "aerosentinel_dagster", "aerosentinel_ops")
API_RUNTIME_ROLE = "aerosentinel_ops_app"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-api-test-db", action="store_true")
    args = parser.parse_args()
    databases = (*DATABASES, "aerosentinel_ops_test") if args.with_api_test_db else DATABASES
    directory = Path(os.environ.get("AEROSENTINEL_LIFECYCLE_SECRETS", ".aerosentinel/secrets"))
    host_port = int(os.environ.get("AEROSENTINEL_POSTGRES_PORT", "15432"))
    bootstrap = (
        Path(
            os.environ.get("AEROSENTINEL_POSTGRES_BOOTSTRAP_FILE", directory / "postgres_password")
        )
        .read_text()
        .strip()
    )
    connection = psycopg2.connect(
        host=os.environ.get("AEROSENTINEL_POSTGRES_HOST", "127.0.0.1"),
        port=host_port,
        dbname="postgres",
        user="postgres",
        password=bootstrap,
        connect_timeout=5,
    )
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            for name in (*databases, API_RUNTIME_ROLE):
                key = directory / f"{name}_password"
                cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
                role_exists = cursor.fetchone() is not None
                if role_exists and not key.is_file():
                    raise SystemExit(f"Restore the local credential for existing role {name}.")
                try:
                    with open(key, "x", opener=private_file) as file:
                        file.write(secrets.token_hex(32) + "\n")
                except FileExistsError:
                    pass
                password = key.read_text().strip()
                if not role_exists:
                    cursor.execute(
                        sql.SQL("CREATE ROLE {} LOGIN PASSWORD %s").format(sql.Identifier(name)),
                        (password,),
                    )
                if name == API_RUNTIME_ROLE:
                    print(f"Ready role: {name}")
                    continue
                cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
                if not cursor.fetchone():
                    cursor.execute(
                        sql.SQL("CREATE DATABASE {} OWNER {}").format(
                            sql.Identifier(name), sql.Identifier(name)
                        )
                    )
                print(f"Ready: {name}")
    finally:
        connection.close()


def private_file(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


if __name__ == "__main__":
    main()
