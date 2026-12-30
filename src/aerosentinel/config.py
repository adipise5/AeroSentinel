from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process environment settings shared by AeroSentinel commands."""

    model_config = SettingsConfigDict(env_prefix="AEROSENTINEL_", hide_input_in_errors=True)

    workspace_dir: Path = Path(".aerosentinel")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    kafka_brokers: str = Field(default="127.0.0.1:19092", min_length=1)
    topic_prefix: str = Field(default="aerosentinel", pattern=r"^[a-zA-Z0-9_-]{1,80}$")

    lake_endpoint: str = "http://127.0.0.1:18333"
    lake_bucket: str = Field(
        default="aerosentinel-lake", pattern=r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$"
    )

    openaq_api_key: SecretStr | None = None

    mlflow_tracking_uri: SecretStr | None = None
    mlflow_artifact_bucket: str = "aerosentinel-models"
    mlflow_experiment: str = "pm25-development"
    mlflow_model: str = Field(default="aerosentinel-pm25", pattern=r"^[a-zA-Z0-9_-]{1,80}$")

    @field_validator("kafka_brokers")
    @classmethod
    def validate_kafka_brokers(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Kafka bootstrap servers must not be blank")
        return value.strip()

    @field_validator("workspace_dir", mode="before")
    @classmethod
    def validate_workspace_dir(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("workspace directory must not be blank")
        return value
