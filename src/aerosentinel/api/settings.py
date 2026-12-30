import json
from pathlib import Path

from pydantic import Field, SecretStr, TypeAdapter, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from aerosentinel.api.contracts import Principal


class APISettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AEROSENTINEL_API_", hide_input_in_errors=True)

    database_uri: SecretStr
    migration_uri: SecretStr | None = None
    runtime_role: str | None = Field(default=None, pattern=r"^[a-z_][a-z0-9_]{0,62}$")
    keys_file: Path | None = None
    monitor_database: Path | None = None
    ingestion_metrics_port: int | None = Field(default=None, ge=1024, le=65535)
    container_network: bool = False
    port: int = Field(default=8080, ge=1024, le=65535)

    @field_validator("database_uri", "migration_uri")
    @classmethod
    def postgres_only(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        try:
            driver = make_url(value.get_secret_value()).drivername
        except ArgumentError:
            raise ValueError("Invalid operations database URI.") from None
        if driver not in {"postgresql", "postgresql+psycopg2"}:
            raise ValueError("Operations storage requires PostgreSQL with psycopg2.")
        return value

    def principals(self) -> list[Principal]:
        if self.keys_file is None:
            raise ValueError("Configure an API key file.")
        if self.keys_file.stat().st_mode & 0o077:
            raise ValueError("The API key file must be private to its owner.")
        principals = TypeAdapter(list[Principal]).validate_python(
            json.loads(self.keys_file.read_bytes())
        )
        if (
            not principals
            or len({p.name for p in principals}) != len(principals)
            or len({p.sha256 for p in principals}) != len(principals)
        ):
            raise ValueError("The API key inventory must contain distinct subjects and keys.")
        return principals
