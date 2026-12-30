import asyncio
import hashlib
import logging
import secrets
import sqlite3
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Annotated
from uuid import UUID

import sqlalchemy as sa
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response, Security
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from mlflow.exceptions import MlflowException
from opentelemetry.trace import SpanKind, StatusCode
from psycopg2 import Error as PostgresError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from aerosentinel.api import dashboard, delhi, storage
from aerosentinel.api.contracts import (
    Approval,
    Champion,
    DataQualityReport,
    Error,
    ErrorEnvelope,
    Evidence,
    ForecastInput,
    ForecastRecord,
    Health,
    IncidentSummary,
    IncidentTransition,
    InvestigationInput,
    JobKind,
    JobState,
    JobView,
    Limit,
    MetricWindow,
    Offset,
    Page,
    Principal,
    PromotionInput,
    RegistryPage,
    Role,
    SimulationInput,
    Slug,
)
from aerosentinel.api.errors import APIError
from aerosentinel.api.services import QUALITY_RULES, Services
from aerosentinel.api.settings import APISettings
from aerosentinel.config import Settings
from aerosentinel.contracts import Identifier
from aerosentinel.delhi import scoring
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.contracts import Challenge
from aerosentinel.lake.storage import LakeError
from aerosentinel.lifecycle.contracts import Digest, TrainingConfig
from aerosentinel.observability import HTTP_DURATION, correlation_id, span

LOG = logging.getLogger(__name__)
AUTH = APIKeyHeader(name="X-API-Key", auto_error=False)
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[a-zA-Z0-9_.:-]{8,128}$")]
Token = Annotated[str | None, Security(AUTH)]
ERRORS = {
    code: {"model": ErrorEnvelope, "description": message}
    for code, message in (
        (401, "Authentication required"),
        (403, "Role denied"),
        (404, "Resource missing"),
        (409, "Request conflict"),
        (422, "Invalid request"),
        (503, "Service unavailable"),
    )
}


def _error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    trace = request.state.request_id
    value = ErrorEnvelope(error=Error(code=code, message=message, request_id=trace))
    return JSONResponse(
        value.model_dump(), status, headers={"X-Request-ID": trace, "Cache-Control": "no-store"}
    )


def _page[T](items: list[T], limit: int, offset: int) -> Page[T]:
    return Page(
        items=items[:limit],
        limit=limit,
        offset=offset,
        next_offset=offset + limit if len(items) > limit else None,
    )


def create_app(
    api: APISettings,
    settings: Settings,
    *,
    services: Services | None = None,
    principals: list[Principal] | None = None,
    engine: sa.Engine | None = None,
    schedule_delhi: bool = False,
) -> FastAPI:
    identities = api.principals() if principals is None else principals
    data = services or Services(settings, api)
    engine = engine or storage.connect(api)
    model = settings.mlflow_model

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = asyncio.Event()
        scheduler = (
            asyncio.create_task(scoring.run(settings.workspace_dir / "delhi", stop))
            if schedule_delhi
            else None
        )
        try:
            yield
        finally:
            stop.set()
            try:
                if scheduler is not None:
                    await scheduler
            finally:
                engine.dispose()

    app = FastAPI(
        title="AeroSentinel operational API",
        version="0.8.0",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        with span("http.request", headers=request.headers, kind=SpanKind.SERVER) as active:
            request.state.request_id = correlation_id.get()
            method = (
                request.method if request.method in {"GET", "POST", "HEAD", "OPTIONS"} else "OTHER"
            )
            started = perf_counter()
            hosts = {"localhost", "127.0.0.1", "::1"}
            if api.container_network:
                hosts.add("api")
            if request.url.hostname not in hosts:
                response = _error(request, 400, "invalid_host", "Use the loopback API address.")
            else:
                try:
                    response = await call_next(request)
                except Exception as exc:
                    response = await unexpected(request, exc)
            route = getattr(request.scope.get("route"), "path", "<unmatched>")
            code = response.status_code
            duration = perf_counter() - started
            active.update_name(f"{method} {route}")
            active.set_attribute("http.request.method", method)
            active.set_attribute("http.route", route)
            active.set_attribute("http.response.status_code", code)
            if code >= 500:
                active.set_status(StatusCode.ERROR)
            HTTP_DURATION.labels(method, route, str(code)).observe(duration)
            if route not in {"/health", "/ready"}:
                LOG.info(
                    "HTTP request completed",
                    extra={
                        "event": "http.complete",
                        "route": route,
                        "status": code,
                        "duration_ms": round(duration * 1000, 3),
                    },
                )
            response.headers["X-Request-ID"] = request.state.request_id
            response.headers["Cache-Control"] = "no-store"
            return response

    async def domain_error(request: Request, exc: APIError):
        return _error(request, exc.status, exc.code, exc.message)

    async def http_error(request: Request, exc: HTTPException):
        return _error(request, exc.status_code, "http_error", "HTTP request could not be routed.")

    async def validation_error(request: Request, exc: RequestValidationError):
        return _error(request, 422, "invalid_request", "Request parameters or body are invalid.")

    async def conflict_error(request: Request, exc: storage.Conflict):
        return _error(request, 409, "conflict", str(exc))

    async def upstream_error(request: Request, exc: Exception):
        LOG.warning(
            "API dependency failed request=%s type=%s", request.state.request_id, type(exc).__name__
        )
        return _error(request, 503, "dependency_unavailable", "An operational dependency failed.")

    async def unexpected(request: Request, exc: Exception):
        LOG.error(
            "API request failed request=%s type=%s", request.state.request_id, type(exc).__name__
        )
        return _error(request, 500, "internal_error", "An unexpected error occurred.")

    for error, handler in (
        (APIError, domain_error),
        (HTTPException, http_error),
        (RequestValidationError, validation_error),
        (storage.Conflict, conflict_error),
        (ResponseValidationError, unexpected),
        (Exception, unexpected),
    ):
        app.add_exception_handler(error, handler)
    for error in (
        sa.exc.SQLAlchemyError,
        PostgresError,
        sqlite3.Error,
        RecoveryError,
        LakeError,
        BotoCoreError,
        ClientError,
        MlflowException,
        OSError,
    ):
        app.add_exception_handler(error, upstream_error)

    def authenticate(token: Token) -> Principal:
        if token and len(token) <= 256:
            supplied = hashlib.sha256(token.encode()).hexdigest()
            principal = None
            for identity in identities:
                if secrets.compare_digest(supplied, identity.sha256):
                    principal = identity
            if principal is not None:
                return principal
        raise APIError(401, "unauthenticated", "A valid API key is required.")

    def operate(who: Annotated[Principal, Depends(authenticate)]) -> Principal:
        if who.role != Role.OPERATOR:
            raise APIError(403, "forbidden", "The operator role is required.")
        return who

    def authorize(who: Annotated[Principal, Depends(authenticate)]) -> Principal:
        if who.role != Role.APPROVER:
            raise APIError(403, "forbidden", "The approver role is required.")
        return who

    @app.get("/health", responses=ERRORS)
    def health() -> Health:
        return Health(status="ok")

    @app.get("/ready", responses=ERRORS)
    def readiness() -> Health:
        if not storage.ready(engine):
            raise APIError(503, "not_ready", "Service is unavailable.")
        data.check_ready()
        return Health(status="ready")

    @app.get("/openapi.json", include_in_schema=False, dependencies=[Depends(authenticate)])
    def openapi():
        return app.openapi()

    router = APIRouter(
        prefix="/v1",
        dependencies=[Depends(authenticate)],
        responses=ERRORS,
    )

    @router.get("/champion")
    def champion() -> Champion:
        return data.champion()

    @router.get("/models")
    def models(
        limit: Limit = 25,
        cursor: Annotated[str | None, Query(max_length=512)] = None,
        version: Annotated[int | None, Query(gt=0)] = None,
    ) -> RegistryPage:
        if version is not None and cursor is not None:
            raise APIError(422, "invalid_filter", "Send a version or a cursor.")
        try:
            return data.versions(limit, cursor, version)
        except MlflowException as exc:
            if cursor and exc.error_code == "INVALID_PARAMETER_VALUE":
                raise APIError(422, "invalid_cursor", "Registry cursor is invalid.") from exc
            raise

    @router.post("/predictions", status_code=201)
    def predict(body: ForecastInput) -> ForecastRecord:
        result = data.forecast(body)
        with Session(engine) as db, db.begin():
            storage.persist(db, result)
        return result

    @router.get("/predictions")
    def forecasts(
        station: Slug | None = None,
        version: Annotated[int | None, Query(gt=0)] = None,
        limit: Limit = 25,
        offset: Offset = 0,
    ) -> Page[ForecastRecord]:
        row = storage.Forecast
        query = sa.select(row.record).where(row.model == model)
        if station is not None:
            query = query.where(row.station == station)
        if version is not None:
            query = query.where(row.version == version)
        statement = query.order_by(row.generated_at.desc(), row.id.desc()).offset(offset)
        with Session(engine) as db:
            entries = [
                ForecastRecord.model_validate(item)
                for item in db.scalars(statement.limit(limit + 1))
            ]
        return _page(entries, limit, offset)

    @router.get("/incidents")
    def incidents(
        stream: Identifier | None = None,
        severity: Slug | None = None,
        state: Slug | None = None,
        limit: Limit = 25,
        offset: Offset = 0,
    ) -> Page[IncidentSummary]:
        if severity not in {None, "warning", "critical"} or state not in {
            None,
            "open",
            "acknowledged",
            "resolved",
        }:
            raise APIError(422, "invalid_filter", "Incident severity or state is invalid.")
        values = [
            (key, value)
            for key, value in (
                ("stream", stream),
                ("severity", severity),
                ("state", state),
            )
            if value is not None
        ]
        predicate = " AND ".join(f"{key}=?" for key, _ in values) or "1=1"
        with data.monitoring() as source:
            rows = (
                []
                if source is None
                else source.execute(
                    f"""SELECT * FROM incidents WHERE {predicate}
                    ORDER BY opened_at DESC,id DESC LIMIT ? OFFSET ?""",
                    (*(value for _, value in values), limit + 1, offset),
                ).fetchall()
            )
        return _page([IncidentSummary.model_validate(dict(row)) for row in rows], limit, offset)

    @router.get("/incidents/{incident}")
    def incident_summary(incident: Slug) -> IncidentSummary:
        with data.monitoring() as source:
            if source is not None:
                row = source.execute("SELECT * FROM incidents WHERE id=?", (incident,)).fetchone()
                if row:
                    return IncidentSummary.model_validate(dict(row))
        raise APIError(404, "incident_not_found", "Incident does not exist.")

    @router.get("/incidents/{incident}/history")
    def incident_history(
        incident: Slug,
        limit: Limit = 25,
        offset: Offset = 0,
    ) -> Page[IncidentTransition]:
        with data.monitoring() as source:
            if (
                source is not None
                and source.execute("SELECT 1 FROM incidents WHERE id=?", (incident,)).fetchone()
            ):
                rows = source.execute(
                    """SELECT state,at,evidence_id FROM transitions WHERE incident_id=?
                       ORDER BY id LIMIT ? OFFSET ?""",
                    (incident, limit + 1, offset),
                )
                items = [IncidentTransition.model_validate(dict(row)) for row in rows]
                return _page(items, limit, offset)
        raise APIError(404, "incident_not_found", "Incident does not exist.")

    @router.get("/incidents/{incident}/evidence")
    @router.get("/incidents/{incident}/evidence/{evidence_id}")
    def incident_evidence(incident: Slug, evidence_id: Digest | None = None) -> Evidence:
        with data.monitoring() as source:
            if source is not None:
                linked = source.execute(
                    """SELECT i.evidence_id FROM incidents i WHERE i.id=? AND
                       (? IS NULL OR i.evidence_id=? OR EXISTS(
                       SELECT 1 FROM transitions t WHERE t.incident_id=i.id AND t.evidence_id=?
                       ))""",
                    (incident, evidence_id, evidence_id, evidence_id),
                ).fetchone()
                if linked:
                    return data.evidence(source, evidence_id or linked["evidence_id"])
        raise APIError(404, "evidence_not_found", "No matching incident evidence.")

    def windows(stream: str | None, limit: int, offset: int, quality: bool) -> Page[MetricWindow]:
        with data.monitoring() as source:
            rows = (
                []
                if source is None
                else source.execute(
                    """SELECT evidence_id,stream FROM windows
                   WHERE (? IS NULL OR stream=?)
                   ORDER BY end_at DESC,stream DESC LIMIT ? OFFSET ?""",
                    (stream, stream, limit + 1, offset),
                ).fetchall()
            )
            items = []
            for row in rows[:limit]:
                evidence = data.evidence(source, row["evidence_id"])
                signals = [s for s in evidence.signals if not quality or s.rule in QUALITY_RULES]
                items.append(
                    MetricWindow(
                        evidence_id=evidence.evidence_id,
                        stream=row["stream"],
                        window_start=evidence.window_start,
                        window_end=evidence.window_end,
                        model=evidence.config.model,
                        signals=signals,
                    )
                )
        result = _page(items, limit, offset)
        result.next_offset = offset + limit if len(rows) > limit else None
        return result

    @router.get("/monitoring/metrics")
    def metrics(
        stream: Identifier | None = None, limit: Limit = 25, offset: Offset = 0
    ) -> Page[MetricWindow]:
        return windows(stream, limit, offset, False)

    @router.get("/data-quality")
    def quality(
        stream: Identifier | None = None, limit: Limit = 25, offset: Offset = 0
    ) -> Page[MetricWindow]:
        return windows(stream, limit, offset, True)

    @router.get("/data-quality/snapshots/{snapshot}")
    def snapshot_quality(snapshot: Digest) -> DataQualityReport:
        return data.data_quality(snapshot)

    def jobs(kind, state, incident, limit, offset) -> Page[JobView]:
        job = storage.Job
        query = sa.select(job).where(job.model == model)
        if kind is None:
            query = query.where(job.kind != JobKind.SIMULATE)
        for column, value in ((job.kind, kind), (job.state, state), (job.incident, incident)):
            if value is not None:
                query = query.where(column == value)
        query = query.order_by(job.created_at.desc(), job.id.desc()).offset(offset).limit(limit + 1)
        with Session(engine) as db:
            return _page([JobView.model_validate(row) for row in db.scalars(query)], limit, offset)

    @router.get("/jobs")
    def job_list(
        kind: JobKind | None = None,
        state: JobState | None = None,
        incident: Slug | None = None,
        limit: Limit = 25,
        offset: Offset = 0,
    ) -> Page[JobView]:
        return jobs(kind, state, incident, limit, offset)

    def find_job(db, job_id, *, lock=False):
        query = sa.select(storage.Job).where(storage.Job.id == job_id, storage.Job.model == model)
        row = db.scalar(query.with_for_update() if lock else query)
        if row is None:
            raise APIError(404, "job_not_found", "Job does not exist.")
        return row

    @router.get("/jobs/{job_id}")
    def job_status(job_id: UUID) -> JobView:
        with Session(engine) as db:
            return JobView.model_validate(find_job(db, job_id))

    @router.post("/jobs/{job_id}/approve", status_code=202)
    def approve_job(
        job_id: UUID, body: Approval, operator: Annotated[Principal, Depends(authorize)]
    ) -> JobView:
        with Session(engine) as db, db.begin():
            row = find_job(db, job_id, lock=True)
            storage.approve(row, operator.name)
            return JobView.model_validate(row)

    def enqueue(incident, kind, payload, who, key, response):
        with Session(engine) as db, db.begin():
            row = storage.submit(db, model, who.name, key, kind, incident, payload)
            result = JobView.model_validate(row)
        response.headers["Location"] = f"/v1/jobs/{result.id}"
        return result

    @router.post("/incidents/{incident}/investigations", status_code=202)
    def investigate(
        incident: Slug,
        body: InvestigationInput,
        response: Response,
        key: Key,
        who: Annotated[Principal, Depends(operate)],
    ) -> JobView:
        return enqueue(
            incident, JobKind.INVESTIGATE, body.model_dump(mode="json"), who, key, response
        )

    @router.post("/incidents/{incident}/retraining", status_code=202)
    def retrain(
        incident: Slug,
        body: TrainingConfig,
        response: Response,
        key: Key,
        who: Annotated[Principal, Depends(operate)],
    ) -> JobView:
        return enqueue(incident, JobKind.RETRAIN, body.model_dump(mode="json"), who, key, response)

    @router.post("/incidents/{incident}/evaluations", status_code=202)
    def evaluate(
        incident: Slug,
        body: Challenge,
        response: Response,
        key: Key,
        who: Annotated[Principal, Depends(operate)],
    ) -> JobView:
        return enqueue(incident, JobKind.EVALUATE, body.model_dump(mode="json"), who, key, response)

    @router.post("/incidents/{incident}/promotions", status_code=202)
    def promote(
        incident: Slug,
        body: PromotionInput,
        response: Response,
        key: Key,
        who: Annotated[Principal, Depends(operate)],
    ) -> JobView:
        return enqueue(
            incident,
            JobKind.PROMOTE,
            body.model_dump(mode="json", exclude={"schema_version"}),
            who,
            key,
            response,
        )

    @router.post("/incidents/{incident}/rollbacks", status_code=202)
    def rollback(
        incident: Slug, response: Response, key: Key, who: Annotated[Principal, Depends(operate)]
    ) -> JobView:
        return enqueue(incident, JobKind.ROLLBACK, {}, who, key, response)

    @router.post("/simulations", status_code=202)
    def submit_simulation(
        body: SimulationInput,
        response: Response,
        key: Key,
        who: Annotated[Principal, Depends(operate)],
    ) -> JobView:
        return enqueue(
            "simulation", JobKind.SIMULATE, body.model_dump(mode="json"), who, key, response
        )

    def typed_history(kind: JobKind):
        def read(
            state: JobState | None = None,
            incident: Slug | None = None,
            limit: Limit = 25,
            offset: Offset = 0,
        ) -> Page[JobView]:
            return jobs(kind, state, incident, limit, offset)

        return read

    for path, kind in (
        ("investigations", JobKind.INVESTIGATE),
        ("simulations", JobKind.SIMULATE),
        ("training-jobs", JobKind.RETRAIN),
        ("promotion-decisions", JobKind.PROMOTE),
        ("rollback-requests", JobKind.ROLLBACK),
        ("retraining-requests", JobKind.RETRAIN),
    ):
        router.add_api_route(f"/{path}", typed_history(kind), methods=["GET"], name=path)

    dashboard.attach(
        router, data, engine, api.ingestion_metrics_port, container_network=api.container_network
    )
    delhi.attach(router, settings.workspace_dir / "delhi")
    app.include_router(router)
    return app
