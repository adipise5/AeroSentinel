from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from aerosentinel.contracts import (
    Incident,
    IncidentKind,
    ModelMetadata,
    ObservationEvent,
    Prediction,
)

ISSUE_TIME = "2026-12-29T09:00:00Z"
NEXT_HOUR = "2026-12-29T10:00:00Z"
EVENT = {
    "event_id": "observation-1",
    "source": "fixture",
    "entity_id": "station-1",
    "event_time": "2026-12-29T17:00:00+08:00",
    "ingested_at": NEXT_HOUR,
    "measurements": {"pm25": 24.5, "temperature": None},
}
PREDICTION = {
    "prediction_id": "prediction-1",
    "entity_id": "station-1",
    "target": "pm25",
    "issued_at": ISSUE_TIME,
    "target_at": NEXT_HOUR,
    "value": 23.5,
    "model": {"name": "pm25", "version": 1},
}
INCIDENT = {
    "incident_id": "incident-1",
    "kind": "insufficient_evidence",
    "window_start": ISSUE_TIME,
    "window_end": NEXT_HOUR,
    "rule_version": "coverage-v1",
    "evidence_ids": ["report-1"],
}
MODEL = {
    "model": {"name": "pm25", "version": 1},
    "run_id": "run-1",
    "dataset_version": "observations-v1",
    "feature_version": "features-v1",
    "artifact_digest": "sha256:" + "a" * 64,
    "trained_at": ISSUE_TIME,
    "metrics": {"mae": 4.2},
}


@pytest.mark.parametrize(
    ("contract", "payload"),
    [
        (ObservationEvent, EVENT),
        (Prediction, PREDICTION),
        (Incident, INCIDENT),
        (ModelMetadata, MODEL),
    ],
)
def test_contract_round_trip(
    contract: type[ObservationEvent | Prediction | Incident | ModelMetadata],
    payload: dict[str, Any],
) -> None:
    value = contract.model_validate(payload)
    assert contract.model_validate_json(value.model_dump_json()) == value
    assert value.schema_version == 1


def test_event_normalizes_time_and_preserves_missing_data() -> None:
    event = ObservationEvent.model_validate(EVENT)
    assert event.event_time == datetime(2026, 12, 29, 9, tzinfo=UTC)
    assert event.event_time.tzinfo is UTC
    assert event.measurements["temperature"] is None


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"event_time": "2026-12-29T09:00:00"}, "timezone_aware"),
        ({"event_id": " "}, "string_too_short"),
        ({"schema_version": 2}, "literal_error"),
        ({"unknown_field": True}, "extra_forbidden"),
        ({"measurements": {"pm25": float("nan")}}, "finite_number"),
    ],
)
def test_invalid_event(overrides: dict[str, Any], error: str) -> None:
    with pytest.raises(ValidationError) as exc:
        ObservationEvent.model_validate(EVENT | overrides)
    assert exc.value.errors()[0]["type"] == error


def test_prediction_requires_future_target_and_concrete_model() -> None:
    with pytest.raises(ValidationError, match="target_at must be after issued_at"):
        Prediction.model_validate(PREDICTION | {"target_at": ISSUE_TIME})
    with pytest.raises(ValidationError, match="Input should be a valid integer"):
        Prediction.model_validate(PREDICTION | {"model": {"name": "pm25", "version": "champion"}})


def test_incident_retains_evidence_and_rejects_empty_window() -> None:
    incident = Incident.model_validate(INCIDENT)
    assert incident.kind is IncidentKind.INSUFFICIENT_EVIDENCE
    assert incident.evidence_ids == ("report-1",)
    with pytest.raises(ValidationError, match="window_end must be after window_start"):
        Incident.model_validate(INCIDENT | {"window_end": ISSUE_TIME})


def test_model_metadata_requires_sha256_digest() -> None:
    with pytest.raises(ValidationError, match="artifact_digest"):
        ModelMetadata.model_validate(MODEL | {"artifact_digest": "latest"})
