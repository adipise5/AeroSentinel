from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from aerosentinel.contracts import FiniteNumber, ModelRef, VersionedContract

Safe = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:-]{1,100}$")]
Reference = Annotated[str, StringConstraints(pattern=r"^(e[0-9]{1,3}|x[1-9])$")]
SHA = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Cause(StrEnum):
    SCHEMA = "schema_violation"
    INVALID = "invalid_measurements"
    MISSING = "missing_values"
    FEATURE = "feature_distribution_shift"
    PREDICTION = "prediction_distribution_shift"
    PERFORMANCE = "measured_error_increase"
    LATENCY = "prediction_latency"
    FRESHNESS = "stale_observations"
    COVERAGE = "insufficient_ground_truth"
    UNKNOWN = "undetermined"


class Action(StrEnum):
    SCHEMA = "review_producer_schema"
    INVALID = "inspect_observation_integrity"
    MISSING = "trace_missing_measurements"
    FEATURE = "compare_feature_source_and_windows"
    PREDICTION = "inspect_prediction_distribution_and_inputs"
    PERFORMANCE = "review_residuals_and_evaluate_challenger"
    LATENCY = "profile_prediction_path"
    FRESHNESS = "inspect_station_data_delivery"
    COVERAGE = "verify_and_wait_for_ground_truth"
    UNKNOWN = "collect_more_evidence"


class Missing(StrEnum):
    PRIMARY = "primary_incident_evidence"
    LABELS = "mature_ground_truth"
    HISTORY = "verified_training_history"
    ATTRIBUTION = "registered_model_feature_analysis"
    MODEL = "registered_model_metadata"
    SERVICE = "investigation_service_availability"


ACTION_FOR = {cause: Action[cause.name] for cause in Cause}
RULE_CAUSE = {
    "schema": Cause.SCHEMA,
    "data_quality": Cause.INVALID,
    "missing": Cause.MISSING,
    "feature_drift": Cause.FEATURE,
    "prediction_drift": Cause.PREDICTION,
    "performance": Cause.PERFORMANCE,
    "station_performance": Cause.PERFORMANCE,
    "latency": Cause.LATENCY,
    "freshness": Cause.FRESHNESS,
    "label_coverage": Cause.COVERAGE,
}
TOOL_RULES = {
    "get_data_quality_report": {"schema", "data_quality", "missing", "freshness"},
    "get_drift_report": {"feature_drift", "prediction_drift"},
    "get_prediction_metrics": {"performance", "prediction_drift", "label_coverage", "latency"},
    "get_station_metrics": {"station_performance", "freshness", "label_coverage"},
    "get_feature_analysis": set(),
    "get_training_history": set(),
    "get_model_metadata": set(),
    "get_incident_evidence": set(),
}
Confidence = Literal["low", "moderate", "high"]


class Fact(VersionedContract):
    ref: Reference
    rule: Safe
    scope: Safe
    status: Literal["breach", "healthy", "unknown", "context"]
    cause: Cause
    primary: bool = False
    value: FiniteNumber | None = None
    limit: FiniteNumber | None = None


class Context(VersionedContract):
    incident_id: Safe
    snapshot: SHA
    model: ModelRef
    station: Safe | None = None
    primary_rule: Safe
    missing: list[Missing] = []


class ToolEvidence(VersionedContract):
    context: Context
    facts: Annotated[list[Fact], Field(max_length=12)] = []
    unavailable: list[Missing] = []


class Proposal(VersionedContract):
    suspected_cause: Cause
    evidence_refs: Annotated[list[Reference], Field(max_length=5)]
    confidence: Confidence
    recommended_action: Action
    missing_evidence: Annotated[list[Missing], Field(max_length=6)]


class EvidenceReference(VersionedContract):
    snapshot: SHA
    fact: Reference
    rule: Safe
    scope: Safe


class IncidentReport(VersionedContract):
    incident_id: Safe
    suspected_cause: Cause
    evidence_refs: list[EvidenceReference]
    affected_models: list[ModelRef]
    affected_stations: list[Safe]
    confidence: Confidence
    recommended_action: Action
    missing_evidence: list[Missing]
    authorization_status: Literal["advisory_only"] = "advisory_only"
