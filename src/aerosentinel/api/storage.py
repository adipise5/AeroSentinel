from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from aerosentinel.api.contracts import ForecastRecord, JobKind, JobState
from aerosentinel.api.settings import APISettings
from aerosentinel.governance.policy import digest
from aerosentinel.observability import capture

SCHEMA = "aerosentinel_ops"
REVISION = "0002_job_trace_context"


class Base(DeclarativeBase):
    metadata = sa.MetaData(schema=SCHEMA)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (sa.UniqueConstraint("model", "submitted_by", "key", name="uq_jobs_key"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    model: Mapped[str]
    submitted_by: Mapped[str]
    key: Mapped[str]
    fingerprint: Mapped[str]
    kind: Mapped[str]
    incident: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSONB)
    trace_context: Mapped[dict] = mapped_column(JSONB)
    state: Mapped[str]
    approved_by: Mapped[str | None]
    recovery_id: Mapped[UUID | None]
    result: Mapped[dict | None] = mapped_column(JSONB)
    error_code: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))


class Forecast(Base):
    __tablename__ = "predictions"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    model: Mapped[str]
    version: Mapped[int]
    station: Mapped[str]
    generated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    record: Mapped[dict] = mapped_column(JSONB)


class Conflict(RuntimeError):
    """The requested mutation conflicts with current state."""


def connect(settings: APISettings) -> sa.Engine:
    return sa.create_engine(
        settings.database_uri.get_secret_value(),
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
        pool_timeout=3,
        connect_args={"connect_timeout": 3, "options": "-c statement_timeout=5000"},
    )


def ready(engine: sa.Engine) -> bool:
    with engine.connect() as connection:
        head = connection.scalar(sa.text(f"SELECT version_num FROM {SCHEMA}.alembic_version"))
    return head == REVISION


def submit(
    db: Session, model: str, subject: str, key: str, kind: JobKind, incident: str, payload: dict
) -> Job:
    fingerprint = digest({"kind": kind, "incident": incident, "payload": payload})
    now = datetime.now(UTC)
    row = insert(Job).values(
        id=uuid4(),
        model=model,
        submitted_by=subject,
        key=key,
        kind=kind,
        incident=incident,
        fingerprint=fingerprint,
        payload=payload,
        trace_context=capture(),
        state=JobState.QUEUED,
        created_at=now,
        updated_at=now,
    )
    db.execute(row.on_conflict_do_nothing(constraint="uq_jobs_key"))
    existing = db.scalars(
        sa.select(Job).where(Job.model == model, Job.submitted_by == subject, Job.key == key)
    ).one()
    if existing.fingerprint != fingerprint:
        raise Conflict("Idempotency key was used with a different request.")
    return existing


def approve(job: Job, subject: str) -> None:
    if job.submitted_by == subject:
        raise Conflict("Approval requires another principal.")
    if job.approved_by == subject:
        return
    if job.state != JobState.AWAITING_APPROVAL or job.approved_by is not None:
        raise Conflict("Job is unavailable for approval.")
    job.approved_by = subject
    job.state = JobState.QUEUED
    job.updated_at = datetime.now(UTC)


def persist(db: Session, item: ForecastRecord) -> None:
    prediction = item.prediction
    db.add(
        Forecast(
            id=UUID(prediction.prediction_id),
            model=prediction.model.name,
            version=prediction.model.version,
            station=prediction.entity_id,
            generated_at=item.generated_at,
            record=item.model_dump(mode="json"),
        )
    )
