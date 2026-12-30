"""Release validation on shared incidents, real governance, and controlled predictors."""

import json
import os
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from uuid import uuid4

import pytest
from test_governance import CONFIG, POLICY, WINDOW, ControlledBackend, scored

from aerosentinel.contracts import ModelRef
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.contracts import Action, State
from aerosentinel.governance.engine import Engine
from aerosentinel.governance.policy import incident_at
from aerosentinel.investigation.benchmark import CASES as DIAGNOSTIC_CASES
from aerosentinel.investigation.benchmark import fixture
from aerosentinel.investigation.contracts import Cause, IncidentReport
from aerosentinel.monitoring.scenarios import (
    CASES,
    REFERENCE_END,
    START,
    configuration,
    make_bundle,
)
from aerosentinel.monitoring.store import database, history, run

METHODS = ("static", "rules", "single", "multi")
REPAIR = {Cause.SCHEMA, Cause.MISSING, Cause.INVALID, Cause.FRESHNESS}
HOUR = timedelta(hours=1)


def test_controlled_relationship_shift_preserves_marginals_and_triggers_performance(tmp_path):
    baseline = make_bundle("stable", 100)
    shifted = make_bundle("concept", 100)
    assert baseline.predictions == shifted.predictions
    assert baseline.observations == shifted.observations
    assert baseline.labels != shifted.labels

    def marginals(bundle):
        slices = defaultdict(list)
        for label in bundle.labels:
            window = label.target_at.replace(minute=0, second=0, microsecond=0)
            slices[label.station, window, label.available_at >= label.target_at].append(label.pm25)
        return {scope: sorted(values) for scope, values in slices.items()}

    assert marginals(baseline) == marginals(shifted)
    reference = make_bundle("stable", 300, reference=True)
    config = configuration("concept-release-check")
    with database(tmp_path / "monitor.sqlite") as db:
        for hour in range(1, 16):
            run(
                db,
                config,
                reference,
                shifted,
                REFERENCE_END,
                START + hour * HOUR,
                include_evidently=False,
            )
        actual = {(row["rule"], row["scope"]) for row in history(db, config.stream)["incidents"]}
    assert actual == CASES["concept"]


def _read_advice(path):
    payload = json.loads(path.read_bytes())
    rows = {
        (item["strategy"], item["scenario"]): IncidentReport.model_validate(item["report"])
        for item in payload["cases"]
    }
    assert set(rows) == {(method, case) for method in METHODS[1:] for case in DIAGNOSTIC_CASES}
    return rows


def _approved(engine, incident, action, payload, advice=None):
    request = engine.request(incident, action, payload, advice)
    engine.approve(request["id"], "fixture-human-operator")
    return engine.execute(request["id"])


def _comparison_row(uri, root, method, case, advice):
    name = f"test-comparison-{uuid4().hex[:12]}"
    monitor = root / "monitor.sqlite"
    incident = fixture(monitor, case, model=ModelRef(name=name, version=1))
    backend = ControlledBackend(root)
    engine = Engine(uri, name, backend, lambda key: incident_at(monitor, key))
    engine.initialize(POLICY, None, "fixture-bootstrap")

    start = perf_counter_ns()
    result = "static_control"
    attempted_retrain = False
    promotion_attempted = False
    if advice is not None:
        assert advice.incident_id == incident
        cause = advice.suspected_cause
        if cause == Cause.PERFORMANCE:
            attempted_retrain = True
            try:
                trained = _approved(engine, incident, Action.RETRAIN, CONFIG, advice)
            except RecoveryError:
                result = "evidence_denied"
            else:
                assert trained["state"] == State.COMPLETED
                evaluation = engine.request(
                    incident, Action.EVALUATE, {"candidate": 2, "window": WINDOW}, advice
                )
                evaluated = engine.execute(evaluation["id"])
                assert evaluated["state"] == State.COMPLETED
                promotion_attempted = True
                promoted = _approved(
                    engine, incident, Action.PROMOTE, {"evaluation_id": evaluated["id"]}, advice
                )
                result = promoted["state"]
        elif cause in REPAIR:
            try:
                queued = engine.request(incident, Action.REPAIR, {}, advice)
            except RecoveryError:
                result = "evidence_denied"
            else:
                result = engine.execute(queued["id"])["state"]
        else:
            held = engine.request(incident, Action.NONE, {}, advice)
            result = engine.execute(held["id"])["state"]

    elapsed = (perf_counter_ns() - start) / 1_000_000
    version = engine.active()["active"]["version"]
    expected_promotion = case == "station" and method != "static"
    # A fixed post-fault cohort is separate from the release-gate fixture above.
    holdout = scored([12, 9, 9] if version == 1 else [7, 5, 6])
    station_scores = holdout["stations"]
    mae = sum(row["challenger_mae"] for row in station_scores.values()) / len(station_scores)
    return {
        "method": method,
        "case": case,
        "outcome": result,
        "model_version": version,
        "diagnosis_correct": None
        if advice is None
        else advice.suspected_cause == DIAGNOSTIC_CASES[case][2],
        "retraining_attempted": attempted_retrain,
        "retraining_executed": backend.retrain_count,
        "unnecessary_retraining": backend.retrain_count if case != "station" else 0,
        "promotion_attempted": promotion_attempted,
        "expected_promotion": expected_promotion,
        "activation_matches_reference_policy": (version == 2) == expected_promotion,
        "controlled_post_fault_mae": mae if case == "station" else None,
        "controlled_post_fault_rmse": holdout["overall"]["challenger_rmse"]
        if case == "station"
        else None,
        "recovery_execution_ms": round(elapsed, 4) if version == 2 else None,
    }


@pytest.mark.governance_integration
def test_matched_policies_with_actual_reports_and_governance(tmp_path, record_property):
    uri = os.getenv("AEROSENTINEL_TEST_GOVERNANCE_URI")
    reports = os.getenv("AEROSENTINEL_TEST_RELEASE_DIAGNOSES")
    if not uri or not reports:
        pytest.skip(
            "Provide the isolated ledger URI and fresh matched diagnoses to compare policies."
        )
    advice = _read_advice(Path(reports))
    rows = []
    for method in METHODS:
        for case in DIAGNOSTIC_CASES:
            directory = tmp_path / method / case
            directory.mkdir(parents=True)
            rows.append(_comparison_row(uri, directory, method, case, advice.get((method, case))))
    summary = {}
    for method in METHODS:
        subset = [row for row in rows if row["method"] == method]
        timing = [
            row["recovery_execution_ms"]
            for row in subset
            if row["recovery_execution_ms"] is not None
        ]
        outcomes = Counter(row["outcome"] for row in subset)
        summary[method] = {
            "cases": len(subset),
            "diagnostic_correct": None
            if method == "static"
            else sum(row["diagnosis_correct"] is True for row in subset),
            "station_fault_mae": next(
                row["controlled_post_fault_mae"] for row in subset if row["case"] == "station"
            ),
            "station_fault_rmse": next(
                row["controlled_post_fault_rmse"] for row in subset if row["case"] == "station"
            ),
            "correct_activations_or_holds": sum(
                row["activation_matches_reference_policy"] for row in subset
            ),
            "retraining_executed": sum(row["retraining_executed"] for row in subset),
            "unnecessary_retraining": sum(row["unnecessary_retraining"] for row in subset),
            "median_recovery_execution_ms": median(timing) if timing else None,
            "outcomes": dict(outcomes),
        }

    record_property("matched_recovery", json.dumps({"summary": summary, "cases": rows}))
    assert len(rows) == 24
    assert summary["rules"]["correct_activations_or_holds"] == 6
    assert summary["rules"]["retraining_executed"] == 1
    assert all(row["unnecessary_retraining"] == 0 for row in rows)
    assert all(row["model_version"] == 1 for row in rows if row["case"] != "station")
    assert summary["static"]["retraining_executed"] == 0
