from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text

from aerosentinel.api.storage import SCHEMA


def upgrade(engine: Engine, runtime_role: str | None = None) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")))
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(81801428)"))
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        if runtime_role:
            role = connection.dialect.identifier_preparer.quote_identifier(runtime_role)
            connection.execute(text(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {role}"))
            connection.execute(text(f"GRANT SELECT ON {SCHEMA}.alembic_version TO {role}"))
            connection.execute(text(f"GRANT SELECT, INSERT, UPDATE ON {SCHEMA}.jobs TO {role}"))
            connection.execute(text(f"GRANT SELECT, INSERT ON {SCHEMA}.predictions TO {role}"))
