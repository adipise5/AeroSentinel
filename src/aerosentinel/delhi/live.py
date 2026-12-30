import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from sqlite3 import connect
from urllib.parse import urlencode
from urllib.request import Request

from aerosentinel.delhi.data import (
    STATIONS,
    UNITS,
    DelhiError,
    Station,
    concentration,
    get,
    timestamp,
)

API = "https://api.openaq.org/v3"
PAGE_SIZE = 1000
MAX_PAGES = 10


def measurements(
    station: Station, api_key: str, start: datetime, end: datetime
) -> tuple[list[tuple[str, float]], int]:
    readings = []
    rejected = 0
    for page in range(1, MAX_PAGES + 1):
        query = urlencode(
            {
                "datetime_from": start.isoformat(),
                "datetime_to": end.isoformat(),
                "page": page,
                "limit": PAGE_SIZE,
            }
        )
        payload = get(
            Request(
                f"{API}/sensors/{station.sensor}/measurements?{query}",
                headers={"X-API-Key": api_key, "Accept": "application/json"},
            )
        )
        try:
            response = json.loads(payload or b"")
            results = response["results"]
            limit = response["meta"]["limit"]
            found = response["meta"].get("found")
            if not isinstance(results, list) or type(limit) is not int or limit < 1:
                raise ValueError("Invalid page.")
        except (TypeError, KeyError, ValueError, UnicodeError):
            raise DelhiError("Invalid OpenAQ measurements response.") from None
        for row in results:
            try:
                if row["parameter"]["name"] != "pm25" or row["parameter"]["units"] not in UNITS:
                    raise ValueError("Unexpected pollutant or units.")
                measured = timestamp(row["period"]["datetimeTo"]["utc"])
                value = concentration(row["value"])
            except (AttributeError, TypeError, KeyError, ValueError):
                rejected += 1
                continue
            if start <= measured < end:
                readings.append((measured.isoformat(), value))
        if len(results) < limit or (type(found) is int and page * limit >= found):
            return readings, rejected
    raise DelhiError("OpenAQ pagination limit exceeded for one station. Shorten the lookback.")


def poll(directory: Path, key: str, end: datetime, lookback: timedelta) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    start = end - lookback
    reports = []
    with closing(connect(directory / "live.sqlite", timeout=15)) as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS observations (
                station INTEGER NOT NULL,
                sensor INTEGER NOT NULL,
                measured_at TEXT NOT NULL,
                ingested_at TEXT NOT NULL,
                pm25 REAL NOT NULL,
                PRIMARY KEY (station, sensor, measured_at)
            )"""
        )
        for station in STATIONS:
            report = {"station": station.location, "sensor": station.sensor}
            try:
                rows, rejected = measurements(station, key, start, end)
            except DelhiError as exc:
                reports.append(report | {"error": str(exc)})
                if str(exc) in {"OpenAQ returned HTTP 401.", "OpenAQ returned HTTP 403."}:
                    raise DelhiError("OpenAQ rejected the configured API key.") from None
                continue
            seen = datetime.now(UTC).isoformat()
            inserted = duplicates = conflicts = 0
            with db:
                for measured_at, value in rows:
                    params = (station.location, station.sensor, measured_at)
                    cursor = db.execute(
                        """INSERT INTO observations VALUES (?, ?, ?, ?, ?)
                           ON CONFLICT(station, sensor, measured_at) DO NOTHING""",
                        (*params, seen, value),
                    )
                    if cursor.rowcount:
                        inserted += 1
                        continue
                    prior = db.execute(
                        """SELECT pm25 FROM observations
                           WHERE station = ? AND sensor = ? AND measured_at = ?""",
                        params,
                    ).fetchone()[0]
                    duplicates += int(prior == value)
                    conflicts += int(prior != value)
            reports.append(
                report
                | {
                    "inserted": inserted,
                    "duplicates": duplicates,
                    "conflicting_revisions": conflicts,
                    "rejected": rejected,
                    "latest_measurement": max((row[0] for row in rows), default=None),
                }
            )
    return {
        "source": "OpenAQ API v3 · CPCB",
        "start_utc": start.isoformat(),
        "end_utc_exclusive": end.isoformat(),
        "stations": reports,
        "failed_stations": sum("error" in report for report in reports),
    }
