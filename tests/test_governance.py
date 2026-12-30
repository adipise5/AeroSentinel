import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest

from aerosentinel.governance import RecoveryError
from aerosentinel.governance.artifacts import package_digest, verify_package
from aerosentinel.governance.backend import RegistryBackend, validate_window
from aerosentinel.governance.contracts import Action, Challenge, Policy, State, Target
from aerosentinel.governance.engine import Engine
from aerosentinel.governance.policy import decision, incident_at
from aerosentinel.investigation.benchmark import fixture
from aerosentinel.investigation.contracts import Action as AdvisoryAction
from aerosentinel.investigation.contracts import Cause, IncidentReport
from aerosentinel.lake.storage import LakeError, Manifest
from aerosentinel.monitoring.store import acknowledge, database

POLICY = Policy(stations=["station-a", "station-b", "station-c"])
CONFIG = {
    "snapshot": "a" * 64,
    "train_until": "2014-02-24T00:00:00Z",
    "validation_until": "2014-03-14T00:00:00Z",
    "trials": 1,
}
WINDOW = {"snapshot": "b" * 64, "start": "2014-04-01T00:00:00Z", "end": "2014-04-08T00:00:00Z"}


def scored(errors, **overrides):
    station = np.repeat(POLICY.stations, 40)
    fields = {
        "actual": np.full(len(station), 50),
        "champion": np.full(len(station), 60),
        "challenger": 50 + np.repeat(errors, 40),
        "station": station,
        "eligible_counts": dict.fromkeys(POLICY.stations, 40),
        "quarantine_rate": 0.002,
        "latency_ms": 3.0,
        "reproducible": True,
    }
    return decision(POLICY, **(fields | overrides))


@pytest.mark.parametrize(
    "errors,changes,failed_gate",
    [
        ([6, 6, 6], {}, None),
        ([9.1, 9.1, 9.1], {}, "mae_improvement"),
        ([9, 9, 9], {}, None),
        ([13, 1, 1], {}, "every_station"),
        ([1, 1, 6], {"quarantine_rate": 0.011}, "quality"),
        ([1, 1, 6], {"latency_ms": 25.1}, "latency"),
        ([1, 1, 6], {"reproducible": False}, "reproducibility"),
        ([1, 1, 6], {"eligible_counts": dict.fromkeys(POLICY.stations, 60)}, "label_coverage"),
        ([17.5, 1, 1], {}, "rmse"),
    ],
)
def test_release_policy(errors, changes, failed_gate):
    result = scored(errors, **changes)
    assert result["passed"] is (failed_gate is None)
    if failed_gate:
        assert result["gates"][failed_gate] is False


def test_relative_improvement_margin():
    policy = POLICY.model_copy(update={"min_mae_relative": 0.1})
    result = decision(
        policy,
        actual=np.full(120, 10),
        champion=np.full(120, 50),
        challenger=np.full(120, 47),
        station=np.repeat(POLICY.stations, 40),
        eligible_counts=dict.fromkeys(POLICY.stations, 40),
        quarantine_rate=0,
        latency_ms=0,
        reproducible=True,
    )
    assert result["required_mae_improvement"] == 4
    assert result["gates"]["mae_improvement"] is False


def test_window_rejects_reserved_test_overlap_and_other_horizons():
    manifest = Manifest(
        schemas={"gold": 2},
        selection={
            "start": WINDOW["start"],
            "end_exclusive": WINDOW["end"],
            "as_of": WINDOW["end"],
            "availability": "historical-replay",
            "horizon_hours": 1,
            "stations": POLICY.stations,
        },
        quality={},
        artifacts=[],
    )
    training = manifest.model_copy(
        update={
            "selection": manifest.selection
            | {"start": "2014-01-01T00:00:00Z", "end_exclusive": WINDOW["start"]}
        }
    )
    challenge = Challenge(candidate=2, window=WINDOW)
    validate_window(manifest, challenge, [training, training])
    with pytest.raises(RecoveryError, match="reserved test period"):
        validate_window(manifest, challenge, [training, manifest])
    other_horizon = training.model_copy(
        update={"selection": training.selection | {"horizon_hours": 2}}
    )
    with pytest.raises(RecoveryError, match="horizon"):
        validate_window(manifest, challenge, [training, other_horizon])


def test_quarantine_window_covers_feature_lookback_and_targets(monkeypatch):
    manifest = Manifest(
        schemas={},
        selection={
            "start": WINDOW["start"],
            "end_exclusive": WINDOW["end"],
            "stations": POLICY.stations,
            "horizon_hours": 2,
        },
        quality={},
        artifacts=[],
    )
    monkeypatch.setattr("aerosentinel.governance.backend.read_manifest", lambda *_: manifest)
    backend = RegistryBackend(SimpleNamespace(store=object()))
    assert backend.quarantine_window(WINDOW["snapshot"]) == (
        datetime(2014, 3, 31, tzinfo=UTC),
        datetime(2014, 4, 8, 2, tzinfo=UTC),
        POLICY.stations,
    )


def test_package_checksums_cover_code_before_loading(tmp_path):
    (tmp_path / "MLmodel").write_text("manifest")
    code = tmp_path / "model.py"
    code.write_text("approved python")
    digest = package_digest(tmp_path)
    verify_package(tmp_path, digest)
    code.write_text("corrupted python")
    with pytest.raises(RecoveryError, match="checksum"):
        verify_package(tmp_path, digest)
    (tmp_path / "alias").symlink_to(code)
    with pytest.raises(RecoveryError, match="symbolic link"):
        package_digest(tmp_path)


def test_monitoring_evidence_is_read_only_and_checksum_linked(tmp_path):
    path = tmp_path / "monitor.sqlite"
    incident = fixture(path, "station")
    fact = incident_at(path, incident)
    assert fact["rule"] == "station_performance"
    assert fact["state"] == "open"
    with database(path) as db:
        acknowledge(db, incident, datetime.now(UTC))
    assert incident_at(path, incident)["state"] == "acknowledged"
    with database(path) as db, db:
        db.execute(
            "UPDATE windows SET evidence='{}' WHERE evidence_id=?", (fact["opening_evidence"],)
        )
    with pytest.raises(LakeError, match="checksum"):
        incident_at(path, incident)


class ControlledBackend:
    def __init__(self, root: Path):
        self.packages = {}
        self.errors = {2: [6, 6, 6], 3: [5, 5, 5]}
        self.load_failure = False
        self.alias_failure = False
        self.verify_barrier = None
        self.retrain_failure = False
        self.retrain_count = 0
        self.alias = 1
        self.targets = {}
        for version in (1, 2, 3):
            package = root / str(version)
            package.mkdir()
            (package / "MLmodel").write_text(f"package-{version}")
            self.packages[version] = package
            self.targets[version] = Target(version=version, package_sha256=package_digest(package))

    def initial(self, _):
        return self.targets[1]

    def quarantine_window(self, _):
        return (datetime(2014, 4, 1, tzinfo=UTC), datetime(2014, 4, 8, tzinfo=UTC), POLICY.stations)

    def verify(self, target):
        if self.verify_barrier:
            self.verify_barrier.wait(timeout=10)
        verify_package(self.packages[target.version], target.package_sha256)
        if self.load_failure:
            raise RecoveryError("Injected model loading error.")

    def shadow(self, active, challenge, policy):
        candidate = self.targets[challenge.candidate]
        self.verify(candidate)
        return scored(self.errors[challenge.candidate]) | {"candidate": candidate.model_dump()}

    def retrain(self, config, policy):
        self.retrain_count += 1
        if self.retrain_failure:
            raise RecoveryError("Injected training failure.")
        return {"candidate": 2}

    def check_candidate(self, version):
        if version not in self.targets:
            raise RecoveryError("Unknown candidate.")

    def mirror(self, target):
        if self.alias_failure:
            raise RecoveryError("Injected alias failure.")
        self.alias = target.version


@pytest.fixture
def governed(tmp_path):
    uri = os.getenv("AEROSENTINEL_TEST_GOVERNANCE_URI")
    if not uri:
        pytest.skip("Set AEROSENTINEL_TEST_GOVERNANCE_URI for the recovery ledger tests.")
    name = f"test-recovery-{uuid4().hex[:12]}"
    backend = ControlledBackend(tmp_path)
    incidents = {}

    def add(incident, rule="performance", version=1, state="open"):
        incidents[incident] = {
            "rule": rule,
            "scope": "global",
            "opening_evidence": "e" * 64,
            "state": state,
            "model": {"name": name, "version": version},
            "started_at": WINDOW["start"],
            "window_end": (datetime(2014, 4, 1, tzinfo=UTC) + timedelta(hours=2)).isoformat(),
        }

    add("primary")
    engine = Engine(uri, name, backend, incidents.__getitem__)
    engine.initialize(POLICY, None, "tester")
    return engine, backend, add


def evaluate(engine, incident="primary", version=2):
    request = engine.request(incident, Action.EVALUATE, {"candidate": version, "window": WINDOW})
    return engine.execute(request["id"])


def approved_promotion(engine, evidence, incident="primary"):
    request = engine.request(incident, Action.PROMOTE, {"evaluation_id": evidence["id"]})
    with pytest.raises(RecoveryError, match="operator must approve"):
        engine.execute(request["id"])
    engine.approve(request["id"], "tester")
    return request["id"]


def timed(record_property, name, thunk):
    started = perf_counter_ns()
    result = thunk()
    record_property(name, round((perf_counter_ns() - started) / 1_000_000, 4))
    return result


@pytest.mark.governance_integration
@pytest.mark.parametrize(
    "scenario,expected",
    [
        ("better", State.COMPLETED),
        ("worse", State.REJECTED),
        ("station_regression", State.REJECTED),
        ("corrupted_artifact", State.FAILED),
        ("loading_failure", State.FAILED),
    ],
)
def test_promotion_decision(governed, record_property, scenario, expected):
    engine, backend, _ = governed
    if scenario == "worse":
        backend.errors[2] = [12, 12, 12]
    elif scenario == "station_regression":
        backend.errors[2] = [13, 1, 1]
    shadow = timed(record_property, "shadow_ms", lambda: evaluate(engine))
    request_id = approved_promotion(engine, shadow)
    if scenario == "corrupted_artifact":
        (backend.packages[2] / "MLmodel").write_text("changed bytes after approval")
    elif scenario == "loading_failure":
        backend.load_failure = True
    final = timed(record_property, "promotion_ms", lambda: engine.execute(request_id))
    assert final["state"] == expected
    assert engine.active()["active"]["version"] == (2 if scenario == "better" else 1)
    assert [item["event"] for item in engine.status(request_id)["audit"]][:2] == [
        "requested",
        "approved",
    ]
    record_property("expected_decision_met", "true")


@pytest.mark.governance_integration
def test_rollback_and_retryable_alias_reconciliation(governed, record_property):
    engine, backend, add = governed
    assert engine.execute(approved_promotion(engine, evaluate(engine)))["state"] == State.COMPLETED
    assert engine.active()["previous"] == backend.targets[1].model_dump()
    backend.alias_failure = True
    assert engine.reconcile()["synced"] is False
    assert backend.alias == 1
    assert engine.active()["active"]["version"] == 2
    assert engine.active()["synced_generation"] == 0
    backend.alias_failure = False
    assert engine.reconcile()["active"]["version"] == backend.alias == 2

    add("regression", version=2)
    request_id = engine.request("regression", Action.ROLLBACK, {})["id"]
    engine.approve(request_id, "tester")
    rollback = timed(record_property, "rollback_ms", lambda: engine.execute(request_id))
    assert rollback["state"] == State.COMPLETED
    assert engine.active()["active"]["version"] == 1
    assert engine.active()["previous"] is None
    assert engine.active()["generation"] == 2
    assert engine.reconcile()["active"]["version"] == backend.alias == 1


@pytest.mark.governance_integration
def test_training_failure_repeated_incidents_and_operator_abandon(governed, record_property):
    engine, backend, add = governed
    backend.retrain_failure = True
    req = engine.request("primary", Action.RETRAIN, CONFIG)
    engine.approve(req["id"], "tester")
    outcome = timed(record_property, "failed_training_ms", lambda: engine.execute(req["id"]))
    assert outcome["state"] == State.FAILED
    assert engine.request("primary", Action.RETRAIN, CONFIG)["id"] == req["id"]
    assert engine.execute(req["id"])["state"] == State.FAILED
    add("repeat")
    repeated = engine.request("repeat", Action.RETRAIN, CONFIG)
    engine.approve(repeated["id"], "tester")
    assert engine.execute(repeated["id"])["result"]["reason"] == "retrain_cooldown"
    assert backend.retrain_count == 1
    assert engine.active()["active"]["version"] == 1

    interrupted = engine.request("primary", Action.EVALUATE, {"candidate": 2, "window": WINDOW})
    engine._claim(interrupted["id"])
    with engine._execution_lock(interrupted["id"]):
        with pytest.raises(RecoveryError, match="still executing"):
            engine.abandon(interrupted["id"], "tester")
    assert engine.abandon(interrupted["id"], "tester")["state"] == State.FAILED
    assert engine.execute(interrupted["id"])["state"] == State.FAILED


@pytest.mark.governance_integration
def test_concurrent_duplicates_and_conflicting_approved_promotions(governed, record_property):
    engine, backend, add = governed
    add("secondary")
    with ThreadPoolExecutor(max_workers=6) as pool:
        requests = list(pool.map(lambda _: engine.request("primary", Action.NONE, {}), range(12)))
        assert len({row["id"] for row in requests}) == 1
        results = list(pool.map(lambda _: engine.execute(requests[0]["id"]), range(12)))
        assert engine.status(requests[0]["id"])["state"] == State.COMPLETED
        assert {row["state"] for row in results} <= {
            State.REQUESTED,
            State.RUNNING,
            State.COMPLETED,
        }

        first = approved_promotion(engine, evaluate(engine), "primary")
        second = approved_promotion(engine, evaluate(engine, "secondary", 3), "secondary")
        backend.verify_barrier = Barrier(2)
        result = timed(
            record_property,
            "promotion_race_ms",
            lambda: list(pool.map(engine.execute, [first, second])),
        )
    assert sorted(row["state"] for row in result) == [State.COMPLETED, State.REJECTED]
    winner = next(
        row["result"]["active"]["version"] for row in result if row["state"] == State.COMPLETED
    )
    assert engine.active()["active"]["version"] == winner
    assert engine.active()["generation"] == 1
    assert engine.active()["previous"]["version"] == 1


@pytest.mark.governance_integration
def test_wrong_advice_quarantine_repair_and_rejection(governed):
    engine, _, add = governed
    add("feature", "feature_drift")
    advice = IncidentReport(
        incident_id="feature",
        suspected_cause=Cause.PERFORMANCE,
        evidence_refs=[],
        affected_models=[],
        affected_stations=[],
        confidence="high",
        recommended_action=AdvisoryAction.PERFORMANCE,
        missing_evidence=[],
    )
    no_action = engine.request("feature", Action.NONE, {}, advice)
    assert no_action["advice"]["authorization_status"] == "advisory_only"
    assert engine.execute(no_action["id"])["state"] == State.COMPLETED
    for action, payload in (
        (Action.RETRAIN, CONFIG),
        (Action.PROMOTE, {"evaluation_id": str(uuid4())}),
    ):
        with pytest.raises(RecoveryError, match="Deterministic policy"):
            engine.request("feature", action, payload, advice)
    shadow = evaluate(engine)
    promotion = approved_promotion(engine, shadow)
    add("quality", "schema")
    repair = engine.request("quality", Action.REPAIR, {})
    assert engine.execute(repair["id"])["state"] == State.QUEUED
    quarantine = engine.request("quality", Action.QUARANTINE, {})
    engine.approve(quarantine["id"], "tester")
    assert engine.execute(quarantine["id"])["state"] == State.COMPLETED
    assert engine.execute(promotion)["result"]["reason"] == "quarantined_evaluation_data"
    assert evaluate(engine, "feature")["state"] == State.FAILED
    reject = engine.request("feature", Action.REJECT, {"candidate": 2})
    engine.approve(reject["id"], "tester")
    assert engine.execute(reject["id"])["result"]["rejected_version"] == 2
    assert engine.active()["active"]["version"] == 1
