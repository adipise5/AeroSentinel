import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from aerosentinel.delhi import scoring
from aerosentinel.delhi.baseline import MODEL
from aerosentinel.delhi.data import STATIONS
from aerosentinel.delhi.release import BOOSTED_MODEL
from aerosentinel.delhi.serving import Forecast, ForecastBatch

ORIGIN = datetime(2026, 12, 30, 13, tzinfo=UTC)
TARGET = ORIGIN + timedelta(hours=1)


def add_reading(directory, station, measured, received, value):
    with closing(sqlite3.connect(directory / "live.sqlite")) as db, db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS observations
               (station INTEGER, sensor INTEGER, measured_at TEXT, ingested_at TEXT, pm25 REAL)"""
        )
        db.execute(
            "INSERT INTO observations VALUES (?, ?, ?, ?, ?)",
            (station.location, station.sensor, measured.isoformat(), received.isoformat(), value),
        )


def test_issue_grace_and_concurrent_retries_keep_first_forecast(tmp_path, monkeypatch):
    (tmp_path / "live.sqlite").touch()
    station = STATIONS[0].location
    forecast = Forecast(ORIGIN - timedelta(hours=2), 123, BOOSTED_MODEL, "demo-artifact")
    monkeypatch.setattr(
        scoring,
        "live_forecasts",
        lambda *_: ForecastBatch(BOOSTED_MODEL, {station: forecast}),
    )
    assert scoring.issue(tmp_path, lambda: ORIGIN + timedelta(minutes=5)) == 0
    assert scoring.issued_for(tmp_path, ORIGIN) == []
    assigned = ORIGIN + timedelta(seconds=30)
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda _: scoring.issue(tmp_path, lambda: assigned), range(4)))
    assert sum(counts) == 1
    forecast = Forecast(ORIGIN - timedelta(hours=2), 999, MODEL)
    assert scoring.issue(tmp_path, lambda: assigned + timedelta(seconds=10)) == 0
    (row,) = scoring.issued_for(tmp_path, ORIGIN)
    assert row["pm25"] == 123
    assert row["issued_at"] == scoring.epoch(assigned)
    assert row["artifact_sha256"] == "demo-artifact"


def test_matches_station_and_closed_hour_after_arrival_and_freezes_labels(tmp_path, monkeypatch):
    station, other, *_ = STATIONS
    add_reading(tmp_path, station, ORIGIN, ORIGIN, 10)
    monkeypatch.setattr(
        scoring,
        "live_forecasts",
        lambda *_: ForecastBatch(MODEL, {station.location: Forecast(ORIGIN, 20)}),
    )
    assert scoring.issue(tmp_path, lambda: ORIGIN) == 1
    early_label = TARGET + timedelta(hours=1)
    maturity = TARGET + scoring.LABEL_DELAY
    for minute, pm25 in [(0, 40), (15, 30)]:
        when = TARGET - timedelta(minutes=minute)
        add_reading(tmp_path, station, when, early_label, pm25)
    for minute in (0, 15, 30):
        add_reading(tmp_path, other, TARGET - timedelta(minutes=minute), early_label, 900)
        add_reading(
            tmp_path,
            station,
            TARGET + timedelta(hours=1, minutes=-minute),
            maturity,
            800,
        )
    add_reading(
        tmp_path, station, TARGET - timedelta(minutes=30), maturity + timedelta(minutes=3), 20
    )
    assert scoring.score(tmp_path, maturity - timedelta(seconds=1)) == 0
    assert scoring.score(tmp_path, maturity) == 0
    assert scoring.score(tmp_path, maturity + timedelta(minutes=3)) == 1
    add_reading(
        tmp_path, station, TARGET - timedelta(minutes=45), maturity + timedelta(minutes=4), 500
    )
    assert scoring.score(tmp_path, maturity + timedelta(minutes=5)) == 0
    (row,) = scoring.issued_for(tmp_path, ORIGIN)
    assert row["actual"] == 30
    assert row["scored_at"] == scoring.epoch(maturity + timedelta(minutes=3))


def test_accuracy_threshold_and_model_artifact_groups():
    gradient = {"model": BOOSTED_MODEL, "artifact_sha256": "first", "pm25": 14, "actual": 10}
    errors = [gradient] * 29 + [gradient | {"pm25": 18}]
    rows = errors + [
        gradient | {"actual": None},
        gradient | {"artifact_sha256": "second"},
        gradient | {"model": MODEL, "artifact_sha256": None},
    ]
    measured, second, persistence = scoring.metrics(rows)
    assert measured["issued"] == 31
    assert measured["scored"] == 30
    assert measured["mae"] == pytest.approx((29 * 4 + 8) / 30)
    assert measured["rmse"] == pytest.approx(((29 * 16 + 64) / 30) ** 0.5)
    for pending in (second, persistence):
        assert pending["scored"] == 1
        assert pending["mae"] is None
        assert pending["rmse"] is None
