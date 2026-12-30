from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from aerosentinel.contracts import ModelMetadata, UtcTimestamp, VersionedContract

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class TrainingConfig(VersionedContract):
    snapshot: Digest
    train_until: UtcTimestamp
    validation_until: UtcTimestamp
    trials: Annotated[int, Field(strict=True, ge=1, le=12)] = 6

    @model_validator(mode="after")
    def chronological(self):
        if self.train_until >= self.validation_until:
            raise ValueError("Train cutoff must precede validation cutoff.")
        return self


class RegisteredForecast(VersionedContract):
    metadata: ModelMetadata
    configuration_sha256: Digest
    algorithm: Literal["persistence", "seasonal_naive", "linear", "random_forest", "xgboost"]
    horizon_hours: Annotated[int, Field(gt=0)]
    metric_period: Literal["validation"] = "validation"
    dagster_run_id: str
