import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from aerosentinel.lake.storage import LakeError
from aerosentinel.monitoring.contracts import Bundle, MonitorConfig, Signal
from aerosentinel.monitoring.detector import detect
from aerosentinel.monitoring.evidence import (
    available,
    bundle_fingerprint,
    encode,
    evidently_drift,
    fingerprint,
)
from aerosentinel.observability import operation

RULE_VERSION = "monitor-v1"


@contextmanager
def database(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS windows (
                stream TEXT NOT NULL, end_at TEXT NOT NULL, request_sha TEXT NOT NULL,
                policy_sha TEXT NOT NULL, evidence_id TEXT UNIQUE NOT NULL, evidence TEXT NOT NULL,
                PRIMARY KEY (stream, end_at)
            );
            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY, stream TEXT NOT NULL, rule TEXT NOT NULL, scope TEXT NOT NULL,
                kind TEXT NOT NULL, severity TEXT NOT NULL, state TEXT NOT NULL,
                started_at TEXT NOT NULL,
                opened_at TEXT NOT NULL, closed_at TEXT,
                evidence_id TEXT NOT NULL REFERENCES windows(evidence_id)
            );
            CREATE TABLE IF NOT EXISTS rule_state (
                stream TEXT NOT NULL, rule TEXT NOT NULL, scope TEXT NOT NULL,
                bad INTEGER NOT NULL, good INTEGER NOT NULL, last_alert TEXT,
                active TEXT REFERENCES incidents(id),
                PRIMARY KEY (stream, rule, scope)
            );
            CREATE TABLE IF NOT EXISTS transitions (
                id INTEGER PRIMARY KEY, incident_id TEXT NOT NULL REFERENCES incidents(id),
                state TEXT NOT NULL, at TEXT NOT NULL,
                evidence_id TEXT NOT NULL REFERENCES windows(evidence_id)
            );
            CREATE TABLE IF NOT EXISTS alerts (
                incident_id TEXT NOT NULL REFERENCES incidents(id), at TEXT NOT NULL,
                evidence_id TEXT NOT NULL REFERENCES windows(evidence_id),
                PRIMARY KEY (incident_id, at)
            );
        """)
        yield db


def _transition(db, incident: str, state: str, at: str, evidence_id: str) -> None:
    db.execute(
        "INSERT INTO transitions(incident_id,state,at,evidence_id) VALUES (?,?,?,?)",
        (incident, state, at, evidence_id),
    )


def _advance(db, config: MonitorConfig, end: datetime, item: Signal, evidence_id: str, gap: bool):
    key = (config.stream, item.rule, item.scope)
    latest = db.execute(
        "SELECT bad,good,last_alert,active FROM rule_state WHERE stream=? AND rule=? AND scope=?",
        key,
    ).fetchone()
    bad, good, last_alert, active = latest if latest else (0, 0, None, None)
    if gap:
        bad = good = 0
    bad = bad + 1 if item.status == "breach" else 0
    good = good + 1 if item.status == "healthy" else 0
    stamp = end.isoformat()
    if not active and bad >= config.breach_windows:
        active = fingerprint({"key": key, "opened_at": stamp})[:32]
        first = end - timedelta(minutes=config.window_minutes * bad)
        db.execute(
            "INSERT INTO incidents VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                active,
                *key,
                item.kind,
                item.severity,
                "open",
                first.isoformat(),
                stamp,
                None,
                evidence_id,
            ),
        )
        _transition(db, active, "open", stamp, evidence_id)
    if active:
        db.execute("UPDATE incidents SET evidence_id=? WHERE id=?", (evidence_id, active))
        state = db.execute("SELECT state FROM incidents WHERE id=?", (active,)).fetchone()[0]
        if good >= config.recovery_windows:
            db.execute(
                "UPDATE incidents SET state='resolved',closed_at=? WHERE id=?", (stamp, active)
            )
            _transition(db, active, "resolved", stamp, evidence_id)
            active = None
        elif item.status == "breach" and state == "open":
            if not last_alert or end - datetime.fromisoformat(last_alert) >= timedelta(
                minutes=config.cooldown_minutes
            ):
                db.execute("INSERT INTO alerts VALUES (?,?,?)", (active, stamp, evidence_id))
                last_alert = stamp

    db.execute(
        """
        INSERT INTO rule_state VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(stream,rule,scope) DO UPDATE SET
          bad=excluded.bad,good=excluded.good,last_alert=excluded.last_alert,active=excluded.active
        """,
        (*key, bad, good, last_alert, active),
    )


@operation("monitor.window")
def run(
    db,
    config: MonitorConfig,
    reference: Bundle,
    current: Bundle,
    reference_end: datetime,
    end: datetime,
    *,
    include_evidently: bool = True,
) -> dict:
    if reference_end.utcoffset() is None or end.utcoffset() is None:
        raise LakeError("Monitoring cutoffs must be timezone aware.")
    reference_end, end = reference_end.astimezone(UTC), end.astimezone(UTC)
    width = timedelta(minutes=config.window_minutes)
    lag = timedelta(minutes=config.label_lag_minutes)
    if reference_end > end - width - lag:
        raise LakeError("Reference overlaps the monitored cohort. Use an earlier reference cutoff.")
    reference, current = available(reference, reference_end), available(current, end)
    policy = {
        "rules": RULE_VERSION,
        "config": config.model_dump(mode="json"),
        "reference_end": reference_end.isoformat(),
        "reference_sha256": bundle_fingerprint(reference),
    }
    policy_sha = fingerprint(policy)
    current_sha = bundle_fingerprint(current)
    request = fingerprint(
        {"policy": policy_sha, "current": current_sha, "evidently": include_evidently}
    )
    stamp = end.isoformat()

    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT request_sha,evidence_id FROM windows WHERE stream=? AND end_at=?",
            (config.stream, stamp),
        ).fetchone()
        if existing:
            if existing["request_sha"] != request:
                raise LakeError(
                    "This window already has different inputs. Use a new monitor stream."
                )
            return _result(db, existing["evidence_id"], reused=True)
        latest = db.execute(
            "SELECT end_at,policy_sha FROM windows WHERE stream=? ORDER BY end_at DESC LIMIT 1",
            (config.stream,),
        ).fetchone()
        gap = False
        if latest:
            if latest["policy_sha"] != policy_sha:
                raise LakeError("Monitoring policy or reference changed. Use a new monitor stream.")
            elapsed = end - datetime.fromisoformat(latest["end_at"])
            if elapsed < width:
                raise LakeError("Monitoring windows must advance chronologically without overlap.")
            gap = elapsed > width

        signals, prior, fresh = detect(reference, current, reference_end, end, config)
        secondary = {"status": "disabled"}
        if include_evidently:
            try:
                secondary = evidently_drift(prior, fresh, config)
            except Exception as exc:
                secondary = {"status": "failed", "error_type": type(exc).__name__}
        evidence = policy | {
            "current_sha256": current_sha,
            "window_start": (end - width).isoformat(),
            "window_end": stamp,
            "signals": [item.model_dump(mode="json") for item in signals],
            "evidently": secondary,
        }
        evidence_id = fingerprint(evidence)
        db.execute(
            "INSERT INTO windows VALUES (?,?,?,?,?,?)",
            (config.stream, stamp, request, policy_sha, evidence_id, encode(evidence)),
        )
        for item in signals:
            _advance(db, config, end, item, evidence_id, gap)
        return _result(db, evidence_id, reused=False)


def _result(db, evidence_id: str, *, reused: bool):
    return {
        "evidence_id": evidence_id,
        "reused": reused,
        "transitions": [
            dict(row)
            for row in db.execute(
                "SELECT * FROM transitions WHERE evidence_id=? ORDER BY id", (evidence_id,)
            )
        ],
        "alerts": [
            dict(row)
            for row in db.execute(
                "SELECT * FROM alerts WHERE evidence_id=? ORDER BY incident_id", (evidence_id,)
            )
        ],
    }


def acknowledge(db, incident_id: str, at: datetime) -> dict:
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT state,evidence_id FROM incidents WHERE id=?", (incident_id,)
        ).fetchone()
        if not row or row["state"] == "resolved":
            raise LakeError("Acknowledgement requires an active incident.")
        if row["state"] == "open":
            db.execute("UPDATE incidents SET state='acknowledged' WHERE id=?", (incident_id,))
            _transition(db, incident_id, "acknowledged", at.isoformat(), row["evidence_id"])
    return {"incident_id": incident_id, "state": "acknowledged"}


def history(db, stream: str) -> dict:
    incidents = [
        dict(row)
        for row in db.execute(
            "SELECT * FROM incidents WHERE stream=? ORDER BY opened_at,id", (stream,)
        )
    ]
    return {
        "windows": [
            dict(row)
            for row in db.execute(
                "SELECT end_at,evidence_id,policy_sha FROM windows WHERE stream=? ORDER BY end_at",
                (stream,),
            )
        ],
        "incidents": incidents,
        "transitions": [
            dict(row)
            for row in db.execute(
                "SELECT t.* FROM transitions t JOIN incidents i ON t.incident_id=i.id "
                "WHERE i.stream=? ORDER BY t.id",
                (stream,),
            )
        ],
        "alerts": [
            dict(row)
            for row in db.execute(
                "SELECT a.* FROM alerts a JOIN incidents i ON a.incident_id=i.id "
                "WHERE i.stream=? ORDER BY a.at,a.incident_id",
                (stream,),
            )
        ],
    }


def read_evidence(db, evidence_id: str) -> dict:
    row = db.execute("SELECT evidence FROM windows WHERE evidence_id=?", (evidence_id,)).fetchone()
    if not row:
        raise LakeError("Monitoring evidence was not found.")
    try:
        evidence = json.loads(row[0])
    except json.JSONDecodeError as exc:
        raise LakeError("Monitoring evidence checksum mismatch.") from exc
    if fingerprint(evidence) != evidence_id:
        raise LakeError("Monitoring evidence checksum mismatch.")
    return evidence
