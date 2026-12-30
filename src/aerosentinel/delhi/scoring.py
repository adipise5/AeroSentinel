import asyncio
import logging
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from math import sqrt
from pathlib import Path
from sqlite3 import Row, connect

from aerosentinel.delhi.baseline import hourly, live_inputs
from aerosentinel.delhi.data import STATIONS
from aerosentinel.delhi.serving import live_forecasts

LOG = logging.getLogger(__name__)
LEDGER = "forecast-scoring.sqlite"
ISSUE_GRACE = timedelta(minutes=5)
LABEL_DELAY = timedelta(hours=3)
WINDOW = timedelta(days=7)
MIN_PAIRS = 30
HOUR_SECONDS = 3600
SCHEMA = """
CREATE TABLE IF NOT EXISTS forecasts (
    station INTEGER NOT NULL,
    origin INTEGER NOT NULL,
    issued_at INTEGER NOT NULL,
    target_at INTEGER NOT NULL,
    feature_hour_end INTEGER NOT NULL,
    pm25 REAL NOT NULL,
    model TEXT NOT NULL,
    artifact_sha256 TEXT,
    fallback_reason TEXT,
    actual REAL,
    scored_at INTEGER,
    PRIMARY KEY (station, target_at),
    CHECK (target_at = origin + 3600),
    CHECK (issued_at >= origin AND issued_at < target_at),
    CHECK (feature_hour_end <= origin)
)
"""


def utcnow() -> datetime:
    return datetime.now(UTC)


def epoch(value: datetime) -> int:
    return int(value.timestamp())


def as_utc(value: int) -> datetime:
    return datetime.fromtimestamp(value, UTC)


@contextmanager
def reader(directory: Path):
    path = directory / LEDGER
    if not path.is_file():
        yield None
        return
    with closing(connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=3)) as db:
        db.row_factory = Row
        ready = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'forecasts'"
        ).fetchone()
        yield db if ready else None


def issued_for(directory: Path, origin: datetime) -> list[Row]:
    with reader(directory) as db:
        if db is None:
            return []
        return db.execute(
            "SELECT * FROM forecasts WHERE target_at = ? ORDER BY station",
            (epoch(origin) + HOUR_SECONDS,),
        ).fetchall()


def issue(directory: Path, clock: Callable[[], datetime] = utcnow) -> int:
    now = clock()
    origin = now.replace(minute=0, second=0, microsecond=0)
    if now >= origin + ISSUE_GRACE or not (directory / "live.sqlite").is_file():
        return 0
    existing = {row["station"] for row in issued_for(directory, origin)}
    if len(existing) == len(STATIONS):
        return 0
    batch = live_forecasts(directory, origin)
    issued_at = clock()
    if not origin <= issued_at < origin + ISSUE_GRACE:
        return 0
    rows = [
        (
            station,
            epoch(origin),
            epoch(issued_at),
            epoch(origin) + HOUR_SECONDS,
            epoch(row.feature_hour_end),
            row.pm25,
            row.model,
            row.artifact_sha256,
            row.fallback_reason,
        )
        for station, row in batch.stations.items()
        if station not in existing
    ]
    if not rows:
        return 0
    with closing(connect(directory / LEDGER, timeout=5)) as db, db:
        db.execute(SCHEMA)
        return db.executemany(
            """INSERT INTO forecasts(station, origin, issued_at, target_at, feature_hour_end,
                                     pm25, model, artifact_sha256, fallback_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(station, target_at) DO NOTHING""",
            rows,
        ).rowcount


def score(directory: Path, now: datetime) -> int:
    with reader(directory) as db:
        if db is None:
            return 0
        pending = db.execute(
            """SELECT station, target_at FROM forecasts WHERE actual IS NULL
               AND target_at >= ? AND target_at <= ?""",
            (epoch(now - WINDOW), epoch(now - LABEL_DELAY)),
        ).fetchall()
    targets = {(row["station"], row["target_at"]) for row in pending}
    if not targets:
        return 0
    oldest = min(target_at for _, target_at in targets)
    observed = live_inputs(directory, now, now - as_utc(oldest) + timedelta(hours=1))
    labels = [
        (pm25, epoch(now), station, epoch(hour_end))
        for station, hour_end, pm25 in hourly(observed)
        .select("station", "hour_end", "pm25")
        .iter_rows()
        if (station, epoch(hour_end)) in targets
    ]
    if not labels:
        return 0
    with closing(connect(directory / LEDGER, timeout=5)) as db, db:
        return db.executemany(
            """UPDATE forecasts SET actual = ?, scored_at = ?
               WHERE station = ? AND target_at = ? AND actual IS NULL""",
            labels,
        ).rowcount


def recent(directory: Path, now: datetime) -> list[Row]:
    with reader(directory) as db:
        if db is None:
            return []
        return db.execute(
            """SELECT * FROM forecasts WHERE target_at >= ? AND issued_at <= ?
               ORDER BY target_at, station""",
            (epoch(now - WINDOW), epoch(now)),
        ).fetchall()


def metrics(rows: list[Row]) -> list[dict]:
    groups: dict[tuple[str, str | None], list[Row]] = {}
    for row in rows:
        groups.setdefault((row["model"], row["artifact_sha256"]), []).append(row)
    result = []
    for (model, digest), forecasts in sorted(
        groups.items(), key=lambda item: (item[0][0], item[0][1] or "")
    ):
        errors = [row["pm25"] - row["actual"] for row in forecasts if row["actual"] is not None]
        n = len(errors)
        result.append(
            {
                "model": model,
                "artifact_sha256": digest,
                "issued": len(forecasts),
                "scored": n,
                "mae": sum(abs(x) for x in errors) / n if n >= MIN_PAIRS else None,
                "rmse": sqrt(sum(x**2 for x in errors) / n) if n >= MIN_PAIRS else None,
            }
        )
    return result


def tick(directory: Path) -> None:
    issued = issue(directory)
    matched = score(directory, utcnow())
    if issued or matched:
        LOG.info("Delhi live forecast ledger: issued=%d scored=%d", issued, matched)


async def run(directory: Path, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(tick, directory)
        except Exception:
            LOG.exception("Delhi live scoring cycle failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except TimeoutError:
            continue
