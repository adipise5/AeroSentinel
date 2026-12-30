"""Versioned wire contracts shared across AeroSentinel process boundaries."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]
ArtifactDigest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcTimestamp = Annotated[AwareDatetime, AfterValidator(_to_utc)]


class ModelRef(BaseModel):
    """Registry name plus a concrete positive revision."""

    model_config = ConfigDict(extra="forbid")

    name: Identifier
    version: Annotated[int, Field(strict=True, gt=0)]


class VersionedContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1


class ObservationEvent(VersionedContract):
    """Event IDs are unique within a source and stable across retries."""

    event_id: Identifier
    source: Identifier
    entity_id: Identifier
    event_time: UtcTimestamp
    ingested_at: UtcTimestamp
    measurements: Annotated[dict[Identifier, FiniteNumber | None], Field(min_length=1)]


class Prediction(VersionedContract):
    prediction_id: Identifier
    entity_id: Identifier
    target: Identifier
    issued_at: UtcTimestamp
    target_at: UtcTimestamp
    value: FiniteNumber
    model: ModelRef

    @model_validator(mode="after")
    def validate_horizon(self) -> Self:
        if self.target_at <= self.issued_at:
            raise ValueError("target_at must be after issued_at")
        return self


class IncidentKind(StrEnum):
    DATA_QUALITY_FAILURE = "data_quality_failure"
    FEATURE_DRIFT = "feature_drift"
    PREDICTION_DRIFT = "prediction_drift"
    PERFORMANCE_DEGRADATION = "performance_degradation"
    SUSPECTED_CONCEPT_DRIFT = "suspected_concept_drift"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class Incident(VersionedContract):
    """An incident's evidence window is half-open: [window_start, window_end)."""

    incident_id: Identifier
    kind: IncidentKind
    window_start: UtcTimestamp
    window_end: UtcTimestamp
    rule_version: Identifier
    evidence_ids: tuple[Identifier, ...]

    @model_validator(mode="after")
    def validate_window(self) -> Self:
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be after window_start")
        return self


class ModelMetadata(VersionedContract):
    model: ModelRef
    run_id: Identifier
    dataset_version: Identifier
    feature_version: Identifier
    artifact_digest: ArtifactDigest
    trained_at: UtcTimestamp
    metrics: Annotated[dict[Identifier, FiniteNumber], Field(min_length=1)]
