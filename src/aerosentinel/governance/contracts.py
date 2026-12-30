from enum import StrEnum
from typing import Annotated

from pydantic import Field, model_validator

from aerosentinel.contracts import Identifier, UtcTimestamp, VersionedContract
from aerosentinel.lifecycle.contracts import Digest

Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Version = Annotated[int, Field(strict=True, gt=0)]


class Action(StrEnum):
    NONE = "no_action"
    QUARANTINE = "quarantine"
    REPAIR = "repair"
    RETRAIN = "retrain"
    EVALUATE = "evaluate"
    PROMOTE = "promote"
    REJECT = "reject"
    ROLLBACK = "rollback"


class State(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    RUNNING = "running"
    QUEUED = "queued"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"


HUMAN_ACTIONS = {Action.QUARANTINE, Action.RETRAIN, Action.PROMOTE, Action.ROLLBACK, Action.REJECT}
TRANSITIONS = {
    State.REQUESTED: {State.APPROVED, State.RUNNING, State.REJECTED},
    State.APPROVED: {State.RUNNING, State.REJECTED},
    State.RUNNING: {State.COMPLETED, State.REJECTED, State.FAILED, State.QUEUED},
}


class Policy(VersionedContract):
    stations: Annotated[list[Identifier], Field(min_length=1)]
    min_labels: Annotated[int, Field(ge=1)] = 60
    min_station_labels: Annotated[int, Field(ge=1)] = 16
    min_label_coverage: Fraction = 0.8
    max_quarantine_rate: Fraction = 0.01
    min_mae_improvement: Positive = 1.0
    min_mae_relative: Fraction = 0.05
    max_rmse_relative_regression: Fraction = 0.0
    max_station_mae_increase: Positive = 2.0
    max_station_relative_regression: Fraction = 0.15
    max_p95_latency_ms: Positive = 25.0
    reproducibility_atol: Positive = 1e-9
    retrain_cooldown_minutes: Annotated[int, Field(ge=1)] = 1440

    @model_validator(mode="after")
    def unique_stations(self):
        if len(set(self.stations)) != len(self.stations):
            raise ValueError("Policy station identifiers must be unique.")
        return self


class Window(VersionedContract):
    snapshot: Digest
    start: UtcTimestamp
    end: UtcTimestamp

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end:
            raise ValueError("Release window must have a positive duration.")
        return self


class Target(VersionedContract):
    version: Version
    package_sha256: Digest


class Challenge(VersionedContract):
    candidate: Version
    window: Window
