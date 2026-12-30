from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from aerosentinel.contracts import Identifier, ModelRef, Prediction, UtcTimestamp, VersionedContract
from aerosentinel.governance.contracts import Target
from aerosentinel.investigation.contracts import IncidentReport
from aerosentinel.lifecycle.contracts import Digest
from aerosentinel.monitoring.contracts import MonitorConfig, Signal

Slug = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:-]{1,100}$")]
Limit = Annotated[int, Field(ge=1, le=100)]
Offset = Annotated[int, Field(ge=0, le=100_000)]


class Role(StrEnum):
    VIEWER = "viewer"
    OPERATOR = "operator"
    APPROVER = "approver"


class Principal(VersionedContract):
    name: Slug
    role: Role
    sha256: Digest


class JobKind(StrEnum):
    INVESTIGATE = "investigate"
    RETRAIN = "retrain"
    EVALUATE = "evaluate"
    PROMOTE = "promote"
    ROLLBACK = "rollback"
    SIMULATE = "simulate"


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Page[T](BaseModel):
    items: list[T]
    limit: int
    offset: int
    next_offset: int | None


class RegistryVersion(BaseModel):
    model: ModelRef
    status: str
    verified: bool
    created_at: UtcTimestamp
    package_sha256: Digest | None


class RegistryPage(BaseModel):
    items: list[RegistryVersion]
    next_cursor: str | None


class JobOutcome(BaseModel):
    recovery_state: str | None = None
    recovery_result: dict | None = None
    investigation: IncidentReport | None = None
    investigation_error: str | None = None
    simulation: SimulationReport | None = None


class JobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: JobKind
    state: JobState
    incident: Slug
    submitted_by: Slug
    approved_by: Slug | None
    recovery_id: UUID | None
    payload: dict
    result: JobOutcome | None
    error_code: str | None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class Health(BaseModel):
    status: Literal["ok", "ready"]


class Error(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorEnvelope(BaseModel):
    error: Error


class Champion(BaseModel):
    model: Slug
    active: Target
    previous: Target | None
    generation: int
    synced_generation: int


class ForecastInput(VersionedContract):
    snapshot: Digest
    station: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
    origin: UtcTimestamp

    @field_validator("origin")
    @classmethod
    def exact_hour(cls, value: datetime) -> datetime:
        if value != value.replace(minute=0, second=0, microsecond=0):
            raise ValueError("Forecast origin must be an exact UTC hour.")
        if value > datetime.now(UTC):
            raise ValueError("Forecast origin cannot be in the future.")
        return value


class ForecastRecord(VersionedContract):
    prediction: Prediction
    generation: int
    snapshot: Digest
    model_package_sha256: Digest
    generated_at: UtcTimestamp
    availability: Literal["actual", "historical-replay"]


class Approval(VersionedContract):
    confirm: Literal[True]


class InvestigationInput(VersionedContract):
    strategy: Literal["rules", "single", "multi"] = "rules"


class PromotionInput(VersionedContract):
    evaluation_id: UUID


class IncidentSummary(BaseModel):
    id: Slug
    stream: Identifier
    rule: Slug
    scope: Identifier
    kind: str
    severity: Literal["warning", "critical"]
    state: Literal["open", "acknowledged", "resolved"]
    started_at: UtcTimestamp
    opened_at: UtcTimestamp
    closed_at: UtcTimestamp | None
    evidence_id: Digest


class Evidence(BaseModel):
    evidence_id: Digest
    config: MonitorConfig
    rules: str
    reference_end: UtcTimestamp
    reference_sha256: Digest
    current_sha256: Digest
    window_start: UtcTimestamp
    window_end: UtcTimestamp
    signals: list[Signal]
    evidently: dict


class MetricWindow(BaseModel):
    evidence_id: Digest
    stream: Identifier
    window_start: UtcTimestamp
    window_end: UtcTimestamp
    model: ModelRef
    signals: list[Signal]


class IncidentTransition(BaseModel):
    state: Literal["open", "acknowledged", "resolved"]
    at: UtcTimestamp
    evidence_id: Digest


class DataQualityReport(BaseModel):
    snapshot: Digest
    bronze_rows: int
    silver_rows: int
    duplicate_deliveries: int
    quarantine_rows: int
    rejections: dict[str, int]
    missing: dict[str, int]
    arrival_over_one_hour_rows: int
    feature_rows: int
    missing_targets: int


Scenario = Literal["missing", "schema", "performance", "feature", "concept"]


class SimulationInput(VersionedContract):
    scenario: Scenario
    seed: Annotated[int, Field(strict=True, ge=0, le=9)] = 0


class SimulationReport(BaseModel):
    simulated: Literal[True]
    scenario: Scenario
    seed: int
    windows: int
    expected_rules: list[str]
    incidents: list[IncidentSummary]


JobOutcome.model_rebuild()
