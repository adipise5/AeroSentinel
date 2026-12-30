from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from aerosentinel.contracts import IncidentKind
from aerosentinel.lake.storage import LakeError
from aerosentinel.monitoring.detector import detect
from aerosentinel.monitoring.scenarios import HOUR, REFERENCE_END, START, configuration, make_bundle
from aerosentinel.monitoring.statistics import distribution
from aerosentinel.monitoring.store import acknowledge, database, history, read_evidence, run


@pytest.fixture
def reference():
    return make_bundle("stable", 300, reference=True)


def test_statistical_methods_report_stable_and_shifted_distributions() -> None:
    config = configuration("statistics")
    refs = list(range(40))
    healthy = distribution(refs, refs, config, 3)
    shifted = distribution(refs, [value + 30 for value in refs], config, 3)
    assert healthy["breach"] is False and healthy["psi"] == 0
    assert shifted["breach"] is True and shifted["psi"] > 0
    assert shifted["ks_p"] < shifted["alpha"]
    assert distribution(refs, [None, 2], config, 3)["breach"] is None


@pytest.mark.parametrize("case", ["feature", "prediction"])
def test_drift_is_independent_from_measured_performance(reference, case) -> None:
    signals, _, _ = detect(
        reference, make_bundle(case, 100), REFERENCE_END, START + 8 * HOUR, configuration("drift")
    )
    breached = {item.kind for item in signals if item.status == "breach"}
    assert breached == {
        IncidentKind.FEATURE_DRIFT if case == "feature" else IncidentKind.PREDICTION_DRIFT
    }


def test_missing_ground_truth_makes_performance_unknown(reference) -> None:
    signals, _, _ = detect(
        reference,
        make_bundle("labels", 100),
        REFERENCE_END,
        START + 8 * HOUR,
        configuration("delayed"),
    )
    global_signals = {sig.rule: sig for sig in signals if sig.scope == "global"}
    assert global_signals["label_coverage"].status == "breach"
    assert global_signals["performance"].status == "unknown"
    assert global_signals["performance"].evidence["current"]["mae"] is None


def test_station_harm_does_not_require_global_degradation(reference) -> None:
    signals, _, _ = detect(
        reference,
        make_bundle("station", 100),
        REFERENCE_END,
        START + 8 * HOUR,
        configuration("station"),
    )
    assert [(s.rule, s.scope) for s in signals if s.status == "breach"] == [
        ("station_performance", "station-a")
    ]


def test_state_dedup_cooldown_acknowledgement_and_recovery(tmp_path: Path, reference) -> None:
    config = configuration("states").model_copy(update={"breach_windows": 1})
    current = make_bundle("feature", 100)
    with database(tmp_path / "history.sqlite") as db:

        def evaluate(hour):
            return run(
                db,
                config,
                reference,
                current,
                REFERENCE_END,
                START + hour * HOUR,
                include_evidently=False,
            )

        first = evaluate(5)
        assert len(first["alerts"]) == len(first["transitions"]) == 1
        assert evaluate(5)["reused"]
        assert not evaluate(6)["alerts"]
        incident = first["transitions"][0]["incident_id"]
        ack_time = START + 6 * HOUR
        acknowledge(db, incident, ack_time)
        acknowledge(db, incident, ack_time)
        for hour in range(7, 11):
            assert not evaluate(hour)["alerts"]
        last = evaluate(11)
        assert last["transitions"][0]["state"] == "resolved"
        stored = history(db, config.stream)
        assert len(stored["incidents"]) == 1
        assert [entry["state"] for entry in stored["transitions"]] == [
            "open",
            "acknowledged",
            "resolved",
        ]
        assert read_evidence(db, first["evidence_id"])["rules"] == "monitor-v1"
        with pytest.raises(LakeError, match="without overlap"):
            evaluate(4)


def test_evidence_ignores_future_inputs_and_checksummed_report(tmp_path: Path, reference) -> None:
    config = configuration("evidence")
    current = make_bundle("feature", 100)
    end = START + 5 * HOUR
    with database(tmp_path / "history.sqlite") as db:
        first = run(db, config, reference, current, REFERENCE_END, end)
        evidence = read_evidence(db, first["evidence_id"])
        assert evidence["evidently"]["status"] == "ok"
        metrics = evidence["evidently"]["report"]["metrics"]
        assert len(metrics) == 2
        assert all("wasserstein" in metric["metric_name"] for metric in metrics)
        future = max(current.labels, key=lambda label: label.available_at)
        without_future = current.model_copy(
            update={"labels": [label for label in current.labels if label != future]}
        )
        assert run(db, config, reference, without_future, REFERENCE_END, end)["reused"]
        with pytest.raises(LakeError, match="different inputs"):
            run(db, config, reference, make_bundle("stable", 123), REFERENCE_END, end)
        with db:
            db.execute("UPDATE windows SET evidence='{}'")
        with pytest.raises(LakeError, match="checksum"):
            read_evidence(db, first["evidence_id"])


def test_evidently_failure_does_not_block_deterministic_incident(
    tmp_path: Path,
    reference,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args):
        raise OSError("injected adapter failure")

    monkeypatch.setattr("aerosentinel.monitoring.store.evidently_drift", fail)
    config = configuration("secondary-failure").model_copy(update={"breach_windows": 1})
    with database(tmp_path / "history.sqlite") as db:
        result = run(
            db,
            config,
            reference,
            make_bundle("feature", 100),
            REFERENCE_END,
            START + timedelta(hours=5),
        )
        assert result["alerts"]
        evidence = read_evidence(db, result["evidence_id"])
        assert evidence["evidently"] == {"status": "failed", "error_type": "OSError"}
        assert history(db, config.stream)["incidents"][0]["kind"] == "feature_drift"


def test_run_rejects_naive_cutoffs(tmp_path: Path, reference):
    with database(tmp_path / "history.sqlite") as db:
        with pytest.raises(LakeError, match="timezone"):
            run(
                db,
                configuration("naive"),
                reference,
                reference,
                REFERENCE_END,
                datetime(2025, 1, 2).replace(tzinfo=UTC).replace(tzinfo=None),
            )
