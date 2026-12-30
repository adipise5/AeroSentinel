import base64
import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import ValidationError

from aerosentinel.contracts import ObservationEvent, VersionedContract
from aerosentinel.ingestion import IngestionError

MAX_PAYLOAD = 64 * 1024
PREVIEW_BYTES = 4 * 1024
LEGACY_RECEIPTS = """
SELECT 'legacy.observations', 0, rowid, CAST(entity_id AS BLOB),
       CAST(payload AS BLOB), ingested_at, 'legacy_observation' FROM observations
UNION ALL
SELECT 'legacy.quarantine', 0, rowid, NULL, CAST(payload AS BLOB), NULL,
       'legacy_rejection' FROM quarantine
"""


class Outcome(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"


class RejectReason(StrEnum):
    INVALID_EVENT = "invalid_event"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    PARTITION_KEY_MISMATCH = "partition_key_mismatch"
    CONFLICTING_DUPLICATE = "conflicting_duplicate"


class DeadLetter(VersionedContract):
    dead_letter_id: str
    reason: RejectReason
    topic: str
    partition: int
    offset: int
    key_preview_b64: str | None
    value_preview_b64: str | None
    value_bytes: int | None
    value_sha256: str | None


@dataclass(frozen=True)
class Record:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes | None


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    event: ObservationEvent | None = None
    dead_letter: DeadLetter | None = None


@contextmanager
def open_store(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=FULL")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS observations (
                source TEXT NOT NULL,
                event_id TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                event_time TEXT NOT NULL,
                ingested_at TEXT NOT NULL,
                payload TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                PRIMARY KEY (source, event_id)
            );
            CREATE INDEX IF NOT EXISTS observations_time ON observations(event_time, entity_id);
            CREATE TABLE IF NOT EXISTS quarantine (
                dead_letter_id TEXT PRIMARY KEY,
                reason TEXT NOT NULL,
                payload TEXT NOT NULL
            );
        """)
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'raw_receipts'"
            ).fetchone()
            if not exists:
                connection.execute("""
                    CREATE TABLE raw_receipts (
                        topic TEXT NOT NULL, partition_id INTEGER NOT NULL,
                        offset_id INTEGER NOT NULL,
                        key BLOB, value BLOB, received_at TEXT, record_kind TEXT NOT NULL,
                        PRIMARY KEY (topic, partition_id, offset_id)
                    )
                """)
                connection.execute(f"INSERT INTO raw_receipts {LEGACY_RECEIPTS}")
        yield connection


def _preview(value: bytes | None) -> str | None:
    return None if value is None else base64.b64encode(value[:PREVIEW_BYTES]).decode("ascii")


def _reject(db: sqlite3.Connection, record: Record, reason: RejectReason) -> Result:
    value = record.value
    dead_letter = DeadLetter(
        dead_letter_id=f"{record.topic}:{record.partition}:{record.offset}",
        reason=reason,
        topic=record.topic,
        partition=record.partition,
        offset=record.offset,
        key_preview_b64=_preview(record.key),
        value_preview_b64=_preview(value),
        value_bytes=None if value is None else len(value),
        value_sha256=None if value is None else hashlib.sha256(value).hexdigest(),
    )
    db.execute(
        "INSERT OR IGNORE INTO quarantine VALUES (?, ?, ?)",
        (dead_letter.dead_letter_id, reason, dead_letter.model_dump_json()),
    )
    return Result(Outcome.REJECTED, dead_letter=dead_letter)


def process(db: sqlite3.Connection, record: Record) -> Result:
    """Commit a canonical event or quarantine entry before returning an outcome."""
    with db:
        receipt = db.execute(
            "INSERT OR IGNORE INTO raw_receipts VALUES (?, ?, ?, ?, ?, ?, 'receipt')",
            (
                record.topic,
                record.partition,
                record.offset,
                record.key,
                record.value,
                datetime.now(UTC).isoformat(),
            ),
        )
        if not receipt.rowcount:
            saved = db.execute(
                "SELECT key, value FROM raw_receipts "
                "WHERE topic = ? AND partition_id = ? AND offset_id = ?",
                (record.topic, record.partition, record.offset),
            ).fetchone()
            if saved != (record.key, record.value):
                raise IngestionError("A previously received topic/partition/offset changed bytes.")
        if record.value is not None and len(record.value) > MAX_PAYLOAD:
            return _reject(db, record, RejectReason.PAYLOAD_TOO_LARGE)
        try:
            event = ObservationEvent.model_validate_json(record.value or b"")
        except ValidationError:
            return _reject(db, record, RejectReason.INVALID_EVENT)
        if record.key != event.entity_id.encode():
            return _reject(db, record, RejectReason.PARTITION_KEY_MISMATCH)

        # Replay updates arrival time without changing the observation's content.
        canonical = json.dumps(
            event.model_dump(mode="json", exclude={"ingested_at"}),
            sort_keys=True,
            separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        identity = (event.source, event.event_id)
        inserted = db.execute(
            "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(source, event_id) DO NOTHING",
            (
                *identity,
                event.entity_id,
                event.event_time.isoformat(),
                event.ingested_at.isoformat(),
                event.model_dump_json(),
                fingerprint,
            ),
        )
        if inserted.rowcount:
            return Result(Outcome.ACCEPTED, event=event)
        (saved_fingerprint,) = db.execute(
            "SELECT fingerprint FROM observations WHERE source = ? AND event_id = ?", identity
        ).fetchone()
        if saved_fingerprint != fingerprint:
            return _reject(db, record, RejectReason.CONFLICTING_DUPLICATE)
        return Result(Outcome.DUPLICATE, event=event)
