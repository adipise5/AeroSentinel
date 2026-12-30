import hashlib
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from io import BytesIO

import polars as pl
import sqlalchemy as sa
from fastapi.testclient import TestClient

from aerosentinel.api.app import create_app
from aerosentinel.api.contracts import Principal, Role
from aerosentinel.api.delhi import view
from aerosentinel.api.settings import APISettings
from aerosentinel.config import Settings
from aerosentinel.delhi.data import SCHEMA, STATIONS, write_json
from aerosentinel.delhi.scoring import issue

STATION = STATIONS[0].location
BASE = "http://127.0.0.1"
PATH = "/v1/delhi/dashboard"
KEY = "test-delhi-viewer"


def test_dashboard_auth_and_empty_source_selection(tmp_path):
    app = create_app(
        APISettings(database_uri="postgresql://unused@127.0.0.1/unused"),
        Settings(workspace_dir=tmp_path),
        engine=sa.create_engine("sqlite://"),
        principals=[
            Principal(
                name="delhi-test",
                role=Role.VIEWER,
                sha256=hashlib.sha256(KEY.encode()).hexdigest(),
            )
        ],
    )
    with TestClient(app, base_url=BASE) as client:
        assert client.get(PATH).status_code == 401
        headers = {"X-API-Key": KEY}
        archive = client.get(PATH, headers=headers)
        assert archive.status_code == 200
        assert archive.json()["mode"] == "archive"
        assert len(archive.json()["stations"]) == 10
        assert archive.json()["series"] == []
        live = client.get(PATH, params={"source": "live"}, headers=headers)
        assert live.json()["mode"] == "live"
        assert live.json()["series"] == []
        assert client.get(PATH, params={"station": 100}, headers=headers).status_code == 404
        assert client.get(PATH, params={"source": "other"}, headers=headers).status_code == 422
        (tmp_path / "delhi").mkdir()
        (tmp_path / "delhi" / "backfill.json").write_text("{}")
        assert client.get(PATH, headers=headers).json()["error"]["code"] == "delhi_data_unavailable"


def test_archive_dashboard_pairs_and_present_benchmark_require_matching_snapshot(tmp_path):
    now = datetime(2026, 11, 30, 12, tzinfo=UTC)
    rows = [
        (STATION, now - timedelta(hours=age, minutes=quarter * 15), float(value))
        for age, value in [(0, 70), (1, 60), (2, 50), (3, 10)]
        for quarter in range(3)
    ]
    dataset = pl.DataFrame(rows, schema=SCHEMA, orient="row")
    buffer = BytesIO()
    dataset.write_parquet(buffer)
    payload = buffer.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    name = f"archive-{digest}.parquet"
    (tmp_path / name).write_bytes(payload)
    write_json(
        tmp_path / "backfill.json",
        {
            "parquet": name,
            "parquet_sha256": digest,
            "start_utc": "2026-10-01",
            "end_utc_exclusive": "2026-12-01",
        },
    )
    report = {
        "model": "delhi-openaq-persistence-v1",
        "simulated_archive_delay_minutes": 120,
        "target_start_utc": "2026-11-01T00:00:00Z",
        "target_end_utc_exclusive": "2026-12-01T00:00:00Z",
        "archive_sha256": digest,
        "overall": {"scored": 1, "usable_labels": 4, "mae": 60, "rmse": 60},
        "stations": [],
    }
    write_json(tmp_path / "baseline.json", report | {"manifest_sha256": "from-another-run"})
    result = view(tmp_path, STATION, "archive", now + timedelta(days=2))
    assert result.benchmark is None
    assert result.stations[0].latest.pm25 == 70
    assert result.stations[0].forecast.pm25 == 10
    assert result.series[-1].actual == 70
    assert result.series[-1].forecast == 10
    manifest = hashlib.sha256((tmp_path / "backfill.json").read_bytes()).hexdigest()
    write_json(tmp_path / "baseline.json", report | {"manifest_sha256": manifest})
    assert view(tmp_path, STATION, "archive", now).benchmark.overall.scored == 1


def test_live_dashboard_uses_received_observations_and_keeps_archive_separate(tmp_path):
    origin = datetime(2026, 12, 15, 8, tzinfo=UTC)
    station = STATIONS[0]
    with closing(sqlite3.connect(tmp_path / "live.sqlite")) as db, db:
        db.execute("CREATE TABLE observations (station, sensor, measured_at, ingested_at, pm25)")
        for minute in [0, 15, 30]:
            recent = origin - timedelta(minutes=minute)
            prior = recent - timedelta(hours=1)
            db.executemany(
                "INSERT INTO observations VALUES (?, ?, ?, ?, ?)",
                [
                    (station.location, station.sensor, prior.isoformat(), prior.isoformat(), 40),
                    (
                        station.location,
                        station.sensor,
                        recent.isoformat(),
                        (origin + timedelta(minutes=1)).isoformat(),
                        90,
                    ),
                ],
            )
    write_json(
        tmp_path / "last-poll.json",
        {
            "end_utc_exclusive": (origin + timedelta(minutes=1)).isoformat(),
            "failed_stations": 0,
        },
    )
    now = origin + timedelta(minutes=2)
    assert issue(tmp_path, lambda: now) == 1
    live = view(tmp_path, STATION, "auto", now)
    assert live.mode == "live"
    assert live.readings[0].pm25 == 90
    assert live.series[-1].target_at == origin + timedelta(hours=1)
    assert live.series[-1].forecast == 40
    assert live.series[-1].actual is None
    assert live.live_accuracy.models[0].issued == 1
    assert live.live_accuracy.models[0].scored == 0
    assert live.stations[1].forecast is None
    assert view(tmp_path, STATION, "archive", now).readings == []
