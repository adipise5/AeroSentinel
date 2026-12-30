import csv
import gzip
import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from io import BytesIO, StringIO
from urllib.parse import parse_qs, urlsplit

import polars as pl
import pytest

from aerosentinel.cli import main
from aerosentinel.delhi import data, live
from aerosentinel.delhi.baseline import evaluate
from aerosentinel.delhi.serving import predict


def test_archive_keeps_pinned_sensor_and_invalid_values_out(tmp_path, monkeypatch):
    station = data.STATIONS[0]
    content = StringIO()
    csv.writer(content).writerows(
        [
            ["location_id", "sensors_id", "parameter", "units", "datetime", "value"],
            [station.location, station.sensor, "pm25", "µg/m³", "2026-11-01T05:45+05:30", 19],
            [station.location, station.sensor, "pm25", "µg/m³", "2026-11-01T06:00+05:30", -999],
            [station.location, 1, "pm25", "µg/m³", "2026-11-01T06:00+05:30", 99],
        ]
    )
    packed = gzip.compress(content.getvalue().encode())
    calls = []

    def download(request, *, missing_ok):
        calls.append(request.full_url)
        assert missing_ok
        return packed

    monkeypatch.setattr(data, "get", download)
    day = date(2026, 11, 1)
    result = data.archive_day(tmp_path, station, day)
    assert data.archive_day(tmp_path, station, day) == result
    assert len(calls) == 1
    record, rows, rejected = result
    assert record["sha256"] == sha256(packed).hexdigest()
    assert rows == [(station.location, datetime(2026, 11, 1, 0, 15, tzinfo=UTC), 19)]
    assert rejected == 1


def test_archive_evaluation_excludes_hours_unavailable_at_origin(tmp_path):
    station = data.STATIONS[0].location
    start = datetime(2026, 11, 1, tzinfo=UTC)
    rows = [
        (station, start - timedelta(hours=age, minutes=quarter * 15), float(value))
        for age, value in [(0, 70), (1, 60), (2, 50), (3, 10)]
        for quarter in range(3)
    ]
    buffer = BytesIO()
    pl.DataFrame(rows, schema=data.SCHEMA, orient="row").write_parquet(buffer)
    payload = buffer.getvalue()
    digest = sha256(payload).hexdigest()
    name = f"archive-{digest}.parquet"
    (tmp_path / name).write_bytes(payload)
    data.write_json(
        tmp_path / "backfill.json",
        {
            "parquet": name,
            "parquet_sha256": digest,
            "start_utc": "2026-10-01",
            "end_utc_exclusive": "2026-12-01",
        },
    )
    report = evaluate(tmp_path, start, start + timedelta(hours=1))
    # The origin is target minus one hour. The two-hour availability delay leaves the 10 as input.
    assert report["overall"] == {
        "scored": 1,
        "mae": 60,
        "rmse": 60,
        "usable_labels": 1,
        "possible_hours": 10,
    }
    (tmp_path / name).write_bytes(b"modified")
    with pytest.raises(data.DelhiError, match="checksum"):
        evaluate(tmp_path, start, start + timedelta(hours=1))


def test_measurements_paginates_and_validates_payload(monkeypatch):
    station = data.STATIONS[0]
    end = datetime(2026, 12, 2, tzinfo=UTC)
    start = end - timedelta(days=1)
    pages = []

    def download(request):
        assert request.get_header("X-api-key") == "local-test-value"
        query = parse_qs(urlsplit(request.full_url).query)
        page = int(query["page"][0])
        pages.append(page)
        assert query["datetime_from"] == [start.isoformat()]
        measured = start + timedelta(minutes=15 * page)
        return json.dumps(
            {
                "meta": {"limit": 1, "found": 2},
                "results": [
                    {
                        "parameter": {"name": "pm25", "units": "µg/m³"},
                        "period": {"datetimeTo": {"utc": measured.isoformat()}},
                        "value": 30 if page == 1 else -999,
                    }
                ],
            }
        ).encode()

    monkeypatch.setattr(live, "get", download)
    readings, rejected = live.measurements(station, "local-test-value", start, end)
    assert pages == [1, 2]
    assert readings == [((start + timedelta(minutes=15)).isoformat(), 30)]
    assert rejected == 1


def test_live_poll_is_idempotent_and_retains_first_ingestion_time(tmp_path, monkeypatch):
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    station = data.STATIONS[0]
    monkeypatch.setattr(live, "STATIONS", (station,))
    live_rows = [((end - timedelta(minutes=15)).isoformat(), 25)]
    monkeypatch.setattr(live, "measurements", lambda *_: (live_rows, 0))
    first = live.poll(tmp_path, "local-test-value", end, timedelta(days=1))
    second = live.poll(tmp_path, "local-test-value", end, timedelta(days=1))
    live_rows[0] = (live_rows[0][0], 77)
    third = live.poll(tmp_path, "local-test-value", end, timedelta(days=1))
    assert first["stations"][0]["inserted"] == 1
    assert second["stations"][0]["duplicates"] == 1
    assert third["stations"][0]["conflicting_revisions"] == 1
    with closing(sqlite3.connect(tmp_path / "live.sqlite")) as db:
        row = db.execute("SELECT measured_at, ingested_at, pm25 FROM observations").fetchone()
    assert data.timestamp(row[0]) < data.timestamp(row[1])
    assert row[2] == 25


def test_live_prediction_requires_observations_known_at_issue_time(tmp_path):
    origin = datetime(2026, 12, 1, 8, tzinfo=UTC)
    station = data.STATIONS[0]
    with closing(sqlite3.connect(tmp_path / "live.sqlite")) as db, db:
        db.execute("CREATE TABLE observations (station, sensor, measured_at, ingested_at, pm25)")
        for minute in [0, 15, 30]:
            measured = origin - timedelta(minutes=minute)
            db.execute(
                "INSERT INTO observations VALUES (?, ?, ?, ?, ?)",
                (
                    station.location,
                    station.sensor,
                    measured.isoformat(),
                    (origin + timedelta(minutes=1)).isoformat(),
                    90,
                ),
            )
            prior = measured - timedelta(hours=1)
            db.execute(
                "INSERT INTO observations VALUES (?, ?, ?, ?, ?)",
                (station.location, station.sensor, prior.isoformat(), prior.isoformat(), 40),
            )
    report = predict(tmp_path, origin)
    assert report["stations"][0]["forecast"] == 40
    assert report["stations"][1]["forecast"] is None
    assert report["target_hour_end_utc"] == (origin + timedelta(hours=1)).isoformat()


def test_poll_fails_clearly_without_credentials(monkeypatch):
    monkeypatch.delenv("AEROSENTINEL_OPENAQ_API_KEY", raising=False)
    stderr = StringIO()
    assert main(["delhi", "poll"], stderr=stderr) == 1
    assert "AEROSENTINEL_OPENAQ_API_KEY" in stderr.getvalue()
