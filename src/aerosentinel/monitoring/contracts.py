from typing import Annotated, Literal

from pydantic import Field, model_validator

from aerosentinel.contracts import (
    FiniteNumber,
    Identifier,
    IncidentKind,
    ModelRef,
    ObservationEvent,
    Prediction,
    UtcTimestamp,
    VersionedContract,
)

Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Count = Annotated[int, Field(ge=1)]


class MonitorConfig(VersionedContract):
    stream: Identifier
    model: ModelRef
    stations: Annotated[list[Identifier], Field(min_length=1)]
    features: Annotated[list[Identifier], Field(min_length=1)]
    nonnegative_features: list[Identifier] = []
    horizon_minutes: Count = 60
    window_minutes: Count = 60
    label_lag_minutes: Annotated[int, Field(ge=0)] = 120
    min_samples: Count = 16
    min_label_coverage: Fraction = 0.8
    max_schema_rate: Fraction = 0.0
    max_invalid_rate: Fraction = 0.01
    max_missing_rate: Fraction = 0.2
    ks_alpha: Annotated[float, Field(gt=0, lt=1)] = 0.01
    min_normalized_wasserstein: Positive = 0.3
    scale_floor: Positive = 1.0
    psi_bins: Annotated[int, Field(ge=2, le=30)] = 10
    mae_ratio: Annotated[float, Field(gt=1, allow_inf_nan=False)] = 1.5
    mae_increase: Positive = 4.0
    max_p95_latency_ms: Positive = 100.0
    max_freshness_minutes: Positive = 90.0
    breach_windows: Count = 2
    recovery_windows: Count = 2
    cooldown_minutes: Annotated[int, Field(ge=0)] = 240

    @model_validator(mode="after")
    def unique_dimensions(self):
        if len(self.stations) != len(set(self.stations)) or len(self.features) != len(
            set(self.features)
        ):
            raise ValueError("Stations and features must each be unique.")
        if not set(self.nonnegative_features) <= set(self.features):
            raise ValueError("Nonnegative features must be monitored features.")
        if "global" in self.stations:
            raise ValueError("The station name 'global' is reserved for aggregate signals.")
        return self


class Receipt(VersionedContract):
    received_at: UtcTimestamp
    payload: object


class Telemetry(VersionedContract):
    prediction: Prediction
    features: dict[str, FiniteNumber | None]
    latency_ms: Annotated[FiniteNumber, Field(ge=0)] | None = None


class Label(VersionedContract):
    station: Identifier
    target_at: UtcTimestamp
    available_at: UtcTimestamp
    pm25: Annotated[FiniteNumber, Field(ge=0)]

    @model_validator(mode="after")
    def observed_first(self):
        if self.available_at < self.target_at:
            raise ValueError("Ground truth cannot be available before its target time.")
        return self


class Bundle(VersionedContract):
    predictions: list[Receipt] = []
    labels: list[Label] = []
    observations: list[ObservationEvent] = []


class Signal(VersionedContract):
    rule: str
    scope: str = "global"
    kind: IncidentKind
    status: Literal["breach", "healthy", "unknown"]
    severity: Literal["warning", "critical"]
    evidence: dict
