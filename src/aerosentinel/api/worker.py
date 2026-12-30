import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from time import sleep
from uuid import UUID

import sqlalchemy as sa
from opentelemetry.trace import SpanKind, StatusCode, get_current_span
from sqlalchemy.orm import Session

from aerosentinel.api.contracts import JobKind, JobOutcome, JobState, SimulationInput
from aerosentinel.api.services import Services
from aerosentinel.api.storage import Job
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.contracts import HUMAN_ACTIONS, Action, State
from aerosentinel.investigation.ollama import MODEL
from aerosentinel.observability import span

LOG = logging.getLogger(__name__)


class Worker:
    def __init__(self, engine: sa.Engine, services: Services):
        self.engine = engine
        self.services = services
        self.name = services.model

    @contextmanager
    def exclusive(self) -> Iterator[sa.Connection | None]:
        # One local worker per registry model. PostgreSQL releases this lock on disconnect.
        key = {"key": f"aerosentinel:api:worker:{self.name}"}
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
            acquired = lock.scalar(
                sa.text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"), key
            )
            try:
                yield lock if acquired else None
            finally:
                if acquired and not lock.invalidated:
                    lock.execute(
                        sa.text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), key
                    )

    def recover_interrupted(self) -> None:
        with Session(self.engine) as db, db.begin():
            db.execute(
                sa.update(Job)
                .where(Job.model == self.name, Job.state == JobState.RUNNING)
                .values(
                    state=JobState.FAILED,
                    error_code="worker_interrupted",
                    updated_at=datetime.now(UTC),
                )
            )

    def _claim(self) -> Job | None:
        with Session(self.engine, expire_on_commit=False) as db, db.begin():
            job = db.scalar(
                sa.select(Job)
                .where(Job.model == self.name, Job.state == JobState.QUEUED)
                .order_by(Job.created_at, Job.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is not None:
                job.state = JobState.RUNNING
                job.updated_at = datetime.now(UTC)
            return job

    def _finish(self, job_id: UUID, state: JobState, **values) -> None:
        if state == JobState.FAILED:
            get_current_span().set_status(StatusCode.ERROR)
        with Session(self.engine) as db, db.begin():
            db.execute(
                sa.update(Job)
                .where(Job.id == job_id, Job.model == self.name, Job.state == JobState.RUNNING)
                .values(state=state, updated_at=datetime.now(UTC), **values)
            )

    def _investigate(self, job: Job):
        from aerosentinel.investigation.service import investigate

        report = investigate(
            self.services.monitor_path,
            job.incident,
            job.payload["strategy"],
            os.getenv("AEROSENTINEL_OLLAMA_URL", "http://127.0.0.1:11434"),
            model=MODEL,
        )
        outcome = JobOutcome(
            investigation=report["report"],
            investigation_error=report["error_type"],
        )
        state = JobState.FAILED if outcome.investigation_error else JobState.SUCCEEDED
        self._finish(
            job.id,
            state,
            result=outcome.model_dump(mode="json"),
            error_code="investigation_failed" if outcome.investigation_error else None,
        )

    def _recover(self, job: Job) -> None:
        recovery = self.services.recovery()
        action = Action(job.kind)
        if job.recovery_id is None:
            request = recovery.request(job.incident, action, job.payload)
            recovery_id = UUID(request["id"])
            if action in HUMAN_ACTIONS:
                self._finish(job.id, JobState.AWAITING_APPROVAL, recovery_id=recovery_id)
                return
            # Persist the cross-database reference before executing external work.
            with Session(self.engine) as db, db.begin():
                row = db.get(Job, job.id)
                if row.state != JobState.RUNNING:
                    return
                row.recovery_id = recovery_id
        else:
            recovery_id = job.recovery_id
        if action in HUMAN_ACTIONS:
            if not job.approved_by:
                raise RecoveryError("Authenticated approval is missing.")
            current = recovery.status(str(recovery_id))
            if current["state"] == State.REQUESTED:
                recovery.approve(str(recovery_id), f"api:{job.approved_by}")
        result = recovery.execute(str(recovery_id))
        outcome = JobOutcome(recovery_state=result["state"], recovery_result=result["result"])
        failed = result["state"] in {State.FAILED, State.RUNNING}
        self._finish(
            job.id,
            JobState.FAILED if failed else JobState.SUCCEEDED,
            result=outcome.model_dump(mode="json"),
            error_code="recovery_incomplete" if failed else None,
        )

    def step(self) -> bool:
        job = self._claim()
        if job is None:
            return False
        with span("job.consume", headers=job.trace_context, kind=SpanKind.CONSUMER) as active:
            active.set_attribute("job.kind", job.kind)
            self._process(job)
        return True

    def _process(self, job: Job) -> None:
        try:
            if job.kind == JobKind.INVESTIGATE:
                self._investigate(job)
            elif job.kind == JobKind.SIMULATE:
                from aerosentinel.api.simulation import simulate

                outcome = JobOutcome(
                    simulation=simulate(SimulationInput.model_validate(job.payload))
                )
                self._finish(job.id, JobState.SUCCEEDED, result=outcome.model_dump(mode="json"))
            else:
                self._recover(job)
        except Exception as exc:
            LOG.warning("API job failed id=%s type=%s", job.id, type(exc).__name__)
            code = "recovery_denied" if isinstance(exc, RecoveryError) else "job_failed"
            self._finish(job.id, JobState.FAILED, error_code=code)

    def run(self, *, once: bool = False) -> None:
        with self.exclusive() as lock:
            if lock is None:
                raise RuntimeError("A worker already owns this registry model.")
            self.recover_interrupted()
            while True:
                lock.execute(sa.text("SELECT 1"))
                handled = self.step()
                if once:
                    return
                if not handled:
                    sleep(0.5)
