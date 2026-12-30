import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO

import joblib
import numpy as np
import pytest
from sklearn.ensemble import HistGradientBoostingRegressor

from aerosentinel.api.delhi import view
from aerosentinel.delhi.baseline import MODEL
from aerosentinel.delhi.data import STATIONS, DelhiError, write_json
from aerosentinel.delhi.release import BOOSTED_MODEL, Release, activate, current, record
from aerosentinel.delhi.scoring import issue
from aerosentinel.delhi.serving import live_forecasts
from aerosentinel.delhi.training import BOOSTER, FEATURES

ORIGIN = datetime(2026, 12, 30, 12, tzinfo=UTC)


@pytest.fixture
def candidate(tmp_path):
    models = tmp_path / "training"
    models.mkdir()
    n = len(FEATURES)
    model = HistGradientBoostingRegressor(max_iter=1).fit(np.ones((60, n)), np.full(60, 10.0))
    buffer = BytesIO()
    joblib.dump({"features": FEATURES, BOOSTER: model}, buffer)
    payload = buffer.getvalue()
    digest = sha256(payload).hexdigest()
    artifact = models / f"training-models-{digest}.joblib"
    artifact.write_bytes(payload)

    def scores(mae):
        score = {"n": 60, "mae": mae, "rmse": mae + 5}
        return {"overall": score | {"n": 600}, "stations": {s.name: score for s in STATIONS}}

    report = {
        "schema_version": 1,
        "selected_on_validation": BOOSTER,
        "horizon_hours": 1,
        "reporting_delay_minutes": 120,
        "features": list(FEATURES),
        "models": artifact.name,
        "models_sha256": digest,
        "packages": {"scikit-learn": version("scikit-learn")},
        "validation": {"persistence": scores(45), BOOSTER: scores(35)},
    }
    write_json(models / "training.json", report)
    return digest, artifact, report


def create_readings(tmp_path):
    with closing(sqlite3.connect(tmp_path / "live.sqlite")) as db, db:
        db.execute("CREATE TABLE observations(station, sensor, measured_at, ingested_at, pm25)")
        rows = [
            # Anand Vihar has a model-compatible hour, a more recent hour, and a late row set.
            (STATIONS[0], 2, 100, -1),
            (STATIONS[0], 1, 70, -1),
            (STATIONS[0], 0, 900, 1),
            # R K Puram can run persistence alone. Punjabi Bagh has only stale data.
            (STATIONS[1], 1, 40, -1),
            (STATIONS[2], 7, 500, -1),
        ]
        for station, age, value, receipt in rows:
            for quarter in (0, 15, 30):
                measured = ORIGIN - timedelta(hours=age, minutes=quarter)
                db.execute(
                    "INSERT INTO observations VALUES (?, ?, ?, ?, ?)",
                    (
                        station.location,
                        station.sensor,
                        measured.isoformat(),
                        (ORIGIN + timedelta(minutes=receipt)).isoformat(),
                        value,
                    ),
                )


def test_activate_booster_and_serve_station_specific_fallback(tmp_path, candidate):
    digest, artifact, _ = candidate
    create_readings(tmp_path)
    approval = activate(tmp_path, digest, "local-operator")
    assert approval["active"]["model"] == BOOSTED_MODEL
    assert approval["evidence"]["candidate"]["mae"] == 35
    assert activate(tmp_path, digest, "local-operator")["changed"] is False

    batch = live_forecasts(tmp_path, ORIGIN)
    trained = batch.stations[STATIONS[0].location]
    assert (trained.pm25, trained.model, trained.artifact_sha256) == (110, BOOSTED_MODEL, digest)
    backup = batch.stations[STATIONS[1].location]
    assert (backup.pm25, backup.model, backup.fallback_reason) == (
        40,
        MODEL,
        "missing_model_inputs",
    )
    assert STATIONS[2].location not in batch.stations
    assert issue(tmp_path, lambda: ORIGIN) == 2
    dashboard = view(tmp_path, STATIONS[0].location, "live", ORIGIN)
    assert dashboard.stations[0].forecast.model == BOOSTED_MODEL
    assert dashboard.stations[0].forecast.pm25 == 110
    assert dashboard.model == BOOSTED_MODEL

    artifact.write_bytes(b"corrupt")
    fallback = live_forecasts(tmp_path, ORIGIN).stations[STATIONS[0].location]
    assert (fallback.pm25, fallback.model, fallback.fallback_reason) == (
        70,
        MODEL,
        "model_unavailable",
    )
    record(tmp_path, Release(model=MODEL), "local-operator", {})
    assert current(tmp_path).model == MODEL
    assert live_forecasts(tmp_path, ORIGIN).stations[STATIONS[0].location].fallback_reason is None


def test_bad_validation_and_artifact_do_not_activate(tmp_path, candidate):
    digest, artifact, report = candidate
    report["validation"][BOOSTER]["stations"][STATIONS[0].name]["mae"] = 60
    manifest = artifact.parent / "training.json"
    write_json(manifest, report)
    with pytest.raises(DelhiError, match="validation gate for"):
        activate(tmp_path, digest, "local-operator")
    assert current(tmp_path).model == MODEL
    report["validation"][BOOSTER]["stations"][STATIONS[0].name]["mae"] = 35
    write_json(manifest, report)
    artifact.write_bytes(b"corrupt")
    with pytest.raises(DelhiError, match="checksum"):
        activate(tmp_path, digest, "local-operator")
    assert current(tmp_path).model == MODEL


def test_concurrent_repeated_approval_records_one_generation(tmp_path):
    release = Release(model=MODEL)
    with ThreadPoolExecutor(max_workers=4) as pool:
        approvals = list(
            pool.map(lambda _: record(tmp_path, release, "local-operator", {}), range(8))
        )
    assert {row["generation"] for row in approvals} == {1}
    assert sum(row["changed"] for row in approvals) == 1
