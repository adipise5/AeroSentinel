import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from aerosentinel.api.app import create_app
from aerosentinel.api.contracts import Principal, Role
from aerosentinel.api.migrate import upgrade
from aerosentinel.api.services import Services
from aerosentinel.api.settings import APISettings
from aerosentinel.api.storage import Forecast, Job, connect, ready
from aerosentinel.api.worker import Worker
from aerosentinel.config import Settings
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.backend import RegistryBackend
from aerosentinel.governance.contracts import State
from aerosentinel.governance.engine import Engine
from aerosentinel.investigation.benchmark import fixture as monitor_fixture
from aerosentinel.lifecycle.tracking import Lifecycle
from aerosentinel.monitoring.scenarios import REFERENCE_END, START, configuration, make_bundle
from aerosentinel.monitoring.store import database, history, run

pytestmark = pytest.mark.api_integration
BASE = "http://127.0.0.1"
STATIC_HASH = "a" * 64
CONFIG = {
    "snapshot": STATIC_HASH,
    "train_until": "2014-02-24T00:00:00Z",
    "validation_until": "2014-03-14T00:00:00Z",
    "trials": 1,
}


def token(role):
    return f"test-token-{role}"


def headers(role=Role.VIEWER, key=None):
    return {"X-API-Key": token(role)} | ({"Idempotency-Key": key} if key else {})


@pytest.fixture
def ops():
    uri = os.getenv("AEROSENTINEL_TEST_API_URI")
    if not uri:
        pytest.skip("Set AEROSENTINEL_TEST_API_URI to the dedicated test PostgreSQL database.")
    api = APISettings(database_uri=uri)
    engine = connect(api)
    with engine.connect() as db:
        assert db.scalar(sa.text("SELECT current_database()")) == "aerosentinel_ops_test"
    upgrade(engine)
    upgrade(engine)
    assert ready(engine)
    try:
        yield api, engine
    finally:
        engine.dispose()


def identities():
    return [
        Principal(
            name=f"test-{role}", role=role, sha256=hashlib.sha256(token(role).encode()).hexdigest()
        )
        for role in Role
    ]


class RecoveryProbe:
    def __init__(self):
        self.requests = {}
        self.executions = []
        self.approvers = []

    def request(self, incident, action, body):
        if incident == "wrong-incident":
            raise RecoveryError("private detail")
        request_id = str(uuid4())
        row = {"id": request_id, "state": State.REQUESTED, "result": None}
        self.requests[request_id] = row
        return row

    def status(self, request_id):
        return self.requests[request_id]

    def approve(self, request_id, actor):
        self.approvers.append(actor)
        self.requests[request_id]["state"] = State.APPROVED

    def execute(self, request_id):
        self.executions.append(request_id)
        self.requests[request_id]["state"] = State.COMPLETED
        return self.requests[request_id]


class TestServices(Services):
    __test__ = False

    def __init__(self, settings, api):
        super().__init__(settings, api)
        self.probe = RecoveryProbe()

    def recovery(self):
        return self.probe

    def check_ready(self):
        return None


@pytest.fixture
def application(ops, tmp_path):
    api, engine = ops
    api = api.model_copy(update={"monitor_database": tmp_path / "monitor.sqlite"})
    settings = Settings(mlflow_model=f"test-api-{uuid4().hex[:12]}")
    services = TestServices(settings, api)
    web = create_app(api, settings, engine=engine, services=services, principals=identities())
    with TestClient(web, base_url=BASE) as client:
        yield client, engine, services


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["request_id"] == response.headers["x-request-id"]
    assert response.headers["cache-control"] == "no-store"
    return error


def test_authentication_openapi_filter_and_readiness(application, monkeypatch):
    client, _, services = application
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json() == {"status": "ready"}
    assert_error(client.get("/openapi.json"), 401, "unauthenticated")
    assert_error(client.get("/v1/jobs", headers={"X-API-Key": "unknown"}), 401, "unauthenticated")
    response = client.get("/openapi.json", headers=headers())
    assert response.status_code == 200
    assert response.json()["paths"]["/v1/jobs"]["get"]["security"]
    assert "/v1/incidents/{incident}/promotions" in response.json()["paths"]
    assert_error(client.get("/v1/jobs?limit=101", headers=headers()), 422, "invalid_request")
    assert_error(client.get("/v1/jobs/not-a-uuid", headers=headers()), 422, "invalid_request")
    assert_error(client.get("/v1/jobs", headers={"host": "example.com"}), 400, "invalid_host")

    def failed():
        raise RecoveryError("password=private details")

    monkeypatch.setattr(services, "check_ready", failed)
    error = assert_error(client.get("/ready"), 503, "dependency_unavailable")
    assert "password" not in error["message"]


def test_idempotency_role_separation_and_job_states(application):
    client, engine, services = application
    url = "/v1/incidents/incident-01/retraining"
    request_headers = headers(Role.OPERATOR, "stable-key-01") | {"X-Request-ID": "retry-example"}
    assert_error(client.post(url, json=CONFIG), 401, "unauthenticated")
    assert_error(
        client.post(url, headers=headers(Role.VIEWER, "viewer-123"), json=CONFIG), 403, "forbidden"
    )
    assert_error(
        client.post(url, headers=headers(Role.OPERATOR), json=CONFIG), 422, "invalid_request"
    )

    def submit(_):
        return client.post(url, headers=request_headers, json=CONFIG)

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(submit, range(8)))
    assert {resp.status_code for resp in responses} == {202}
    ids = {resp.json()["id"] for resp in responses}
    assert len(ids) == 1
    (job_id,) = ids
    assert responses[0].headers["location"] == f"/v1/jobs/{job_id}"
    assert responses[0].headers["x-request-id"] == "retry-example"
    with Session(engine) as db:
        from uuid import UUID

        assert db.get(Job, UUID(job_id)).trace_context["x-request-id"] == "retry-example"

    assert_error(
        client.post(url, headers=request_headers, json=CONFIG | {"trials": 2}), 409, "conflict"
    )
    assert services.probe.executions == []
    worker = Worker(engine, services)
    with worker.exclusive() as acquired:
        assert acquired
        with worker.exclusive() as second:
            assert not second
    worker.run(once=True)
    status_path = f"/v1/jobs/{job_id}"
    row = client.get(status_path, headers=headers()).json()
    assert row["state"] == "awaiting_approval"
    assert row["recovery_id"] and not services.probe.executions
    assert_error(
        client.post(
            status_path + "/approve", headers=headers(Role.OPERATOR), json={"confirm": True}
        ),
        403,
        "forbidden",
    )
    assert_error(
        client.post(
            status_path + "/approve", headers=headers(Role.APPROVER), json={"confirm": False}
        ),
        422,
        "invalid_request",
    )
    for _ in range(2):
        response = client.post(
            status_path + "/approve", headers=headers(Role.APPROVER), json={"confirm": True}
        )
        assert response.status_code == 202
    worker.run(once=True)
    row = client.get(status_path, headers=headers()).json()
    assert row["state"] == "succeeded" and row["result"]["recovery_state"] == "completed"
    assert services.probe.approvers == ["api:test-approver"]
    assert services.probe.executions == [row["recovery_id"]]
    results = client.get("/v1/training-jobs?state=succeeded&limit=1", headers=headers()).json()
    assert results["items"][0]["id"] == job_id
    assert not results["next_offset"]


def test_worker_failures_and_interrupted_jobs(application):
    client, engine, services = application
    headers_ = headers(Role.OPERATOR, "rollback-wrong")
    response = client.post("/v1/incidents/wrong-incident/rollbacks", headers=headers_)
    assert response.status_code == 202
    worker = Worker(engine, services)
    worker.run(once=True)
    case = client.get(response.headers["location"], headers=headers()).json()
    assert case["state"] == "failed" and case["error_code"] == "recovery_denied"
    assert "private detail" not in str(case)

    queued = client.post(
        "/v1/incidents/interrupted/rollbacks", headers=headers(Role.OPERATOR, "rollback-stuck")
    )
    with worker.exclusive():
        assert worker._claim().state == "running"
    worker.run(once=True)
    case = client.get(queued.headers["location"], headers=headers()).json()
    assert case["state"] == "failed" and case["error_code"] == "worker_interrupted"
    assert not services.probe.executions

    results = client.get("/v1/rollback-requests?limit=1&state=failed", headers=headers()).json()
    assert results["next_offset"] == 1
    second = client.get("/v1/rollback-requests?limit=1&offset=1", headers=headers()).json()
    assert second["items"][0]["id"] != results["items"][0]["id"]


def test_read_only_monitoring_and_async_investigation(application):
    client, engine, services = application
    incident = monitor_fixture(services.monitor_path, "feature")
    rows = client.get("/v1/incidents?stream=investigation-feature&state=open", headers=headers())
    assert rows.status_code == 200, rows.text
    fixture_incident = next(row for row in rows.json()["items"] if row["id"] == incident)
    evidence_id = fixture_incident["evidence_id"]
    path = f"/v1/incidents/{incident}/evidence"
    chronology = client.get(f"/v1/incidents/{incident}/history", headers=headers()).json()
    assert chronology["items"][0]["state"] == "open"
    response = client.get(path, headers=headers())
    assert response.status_code == 200, response.text
    assert response.json()["evidence_id"] == evidence_id
    assert_error(client.get(f"{path}/{STATIC_HASH}", headers=headers()), 404, "evidence_not_found")
    for endpoint in ("monitoring/metrics", "data-quality"):
        data = client.get(f"/v1/{endpoint}?stream=investigation-feature&limit=1", headers=headers())
        assert data.status_code == 200, data.text
        assert len(data.json()["items"]) == 1 and data.json()["next_offset"] == 1

    response = client.post(
        f"/v1/incidents/{incident}/investigations",
        headers=headers(Role.OPERATOR, "rules-fixture-01"),
        json={"strategy": "rules"},
    )
    assert response.status_code == 202
    Worker(engine, services).run(once=True)
    result = client.get(response.headers["location"], headers=headers()).json()
    assert result["state"] == "succeeded", result
    assert result["result"]["investigation"]["authorization_status"] == "advisory_only"
    with database(services.monitor_path) as db, db:
        db.execute("UPDATE windows SET evidence='{}' WHERE evidence_id=?", (evidence_id,))
    assert_error(client.get(path, headers=headers()), 503, "dependency_unavailable")


def test_live_forecast_and_deterministic_governance(ops, tmp_path):
    api, engine = ops
    name = os.getenv("AEROSENTINEL_TEST_API_MODEL")
    snapshot = os.getenv("AEROSENTINEL_TEST_RELEASE_SNAPSHOT")
    if not name or not snapshot:
        pytest.skip(
            "Set the isolated MLflow model name and April release snapshot for the live test."
        )
    settings = Settings(mlflow_model=name)
    api = api.model_copy(update={"monitor_database": tmp_path / "live.sqlite"})
    services = Services(settings, api)
    registry = RegistryBackend(Lifecycle(settings))
    governed = Engine(registry.lifecycle.uri, name, registry, lambda _: None)
    active = governed.active()["active"]["version"]

    # Use actual model-bound Layer 5 evidence for a drift-only denial.
    stream = f"test-{uuid4().hex[:12]}"
    config = configuration(stream)
    ref = config.model.model_copy(update={"name": name, "version": active})
    config = config.model_copy(update={"model": ref})
    prior = make_bundle("stable", 300, reference=True)
    current = make_bundle("feature", 100)
    for bundle in (prior, current):
        for receipt in bundle.predictions:
            receipt.payload["prediction"]["model"] = ref.model_dump(mode="json")
    with database(api.monitor_database) as db:
        for hour in (5, 6):
            run(
                db,
                config,
                prior,
                current,
                REFERENCE_END,
                START + timedelta(hours=hour),
                include_evidently=False,
            )
        incident = next(
            row["id"] for row in history(db, stream)["incidents"] if row["rule"] == "feature_drift"
        )

    app = create_app(api, settings, services=services, principals=identities(), engine=engine)
    with TestClient(app, base_url=BASE) as client:
        assert client.get("/ready").status_code == 200
        versions = client.get("/v1/models?limit=1", headers=headers())
        assert versions.status_code == 200, versions.text
        cursor = versions.json()["next_cursor"]
        if cursor:
            page = client.get(
                "/v1/models", params={"cursor": cursor, "limit": 1}, headers=headers()
            )
            assert page.status_code == 200 and page.json()["items"] != versions.json()["items"]
        quality = client.get(f"/v1/data-quality/snapshots/{snapshot}", headers=headers())
        assert quality.status_code == 200 and quality.json()["quarantine_rows"] == 0
        response = client.post(
            "/v1/predictions",
            headers=headers(),
            json={
                "station": "aotizhongxin",
                "origin": "2014-04-01T12:00:00Z",
                "snapshot": snapshot,
            },
        )
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["prediction"]["model"] == {"name": name, "version": active}
        assert data["prediction"]["target_at"] == "2014-04-01T13:00:00Z"
        assert data["model_package_sha256"] == governed.active()["active"]["package_sha256"]
        with Session(engine) as db:
            assert db.scalar(sa.select(Forecast).where(Forecast.model == name)) is not None

        summary = client.get("/v1/dashboard/overview", headers=headers())
        assert summary.status_code == 200, summary.text
        assert summary.json()["predictions_24h"] >= 1
        assert sum(summary.json()["prediction_buckets"]) == summary.json()["predictions_24h"]
        assert summary.json()["monitor_configured"]
        evaluation = client.get(
            "/v1/dashboard/model-health?station=aotizhongxin", headers=headers()
        )
        assert evaluation.status_code == 200, evaluation.text
        assert evaluation.json()["total"]["matched"] >= 1
        assert evaluation.json()["rows"][-1]["actual"] is not None
        experiment = client.get(f"/v1/models/{active}/experiment", headers=headers())
        assert experiment.status_code == 200 and experiment.json()["model"]["metadata"]["run_id"]
        assert client.get("/v1/dashboard/releases", headers=headers()).status_code == 200

        queued = client.post(
            f"/v1/incidents/{incident}/retraining",
            json=CONFIG,
            headers=headers(Role.OPERATOR, f"api-live-{uuid4().hex}"),
        )
        assert queued.status_code == 202
        worker = Worker(engine, services)
        worker.run(once=True)
        failed = client.get(queued.headers["location"], headers=headers()).json()
        assert failed["state"] == "failed" and failed["error_code"] == "recovery_denied"
        assert governed.active()["active"]["version"] == active
        with Session(engine) as db:
            row = db.scalar(sa.select(Job).where(Job.model == name, Job.incident == incident))
            assert row.recovery_id is None


def test_http_approval_reaches_real_promotion_and_rollback(application, tmp_path):
    from test_governance import POLICY, WINDOW, ControlledBackend

    client, db_engine, services = application
    backend = ControlledBackend(tmp_path)
    name = services.model
    incidents = {
        incident: {
            "rule": "performance",
            "scope": "global",
            "state": "open",
            "opening_evidence": "e" * 64,
            "model": {"name": name, "version": version},
        }
        for incident, version in (("degraded", 1), ("after-release", 2))
    }
    governed = Engine(
        db_engine.url.render_as_string(hide_password=False), name, backend, incidents.__getitem__
    )
    governed.initialize(POLICY, None, "test-bootstrap")
    services.probe = governed
    worker = Worker(db_engine, services)

    def submit(path, key, payload=None):
        reply = client.post(
            f"/v1/incidents/{path}", json=payload, headers=headers(Role.OPERATOR, key)
        )
        assert reply.status_code == 202, reply.text
        return reply.headers["location"]

    def status(location):
        return client.get(location, headers=headers()).json()

    def approve(location):
        return client.post(
            location + "/approve", json={"confirm": True}, headers=headers(Role.APPROVER)
        )

    evaluation = submit("degraded/evaluations", "evaluate-001", {"candidate": 2, "window": WINDOW})
    worker.run(once=True)
    scored = status(evaluation)
    assert scored["result"]["recovery_result"]["passed"]
    promotion = submit(
        "degraded/promotions", "promotion-001", {"evaluation_id": scored["recovery_id"]}
    )
    assert_error(approve(promotion), 409, "conflict")
    worker.run(once=True)
    assert status(promotion)["state"] == "awaiting_approval"
    assert governed.active()["active"]["version"] == 1
    assert approve(promotion).status_code == 202
    worker.run(once=True)
    release = status(promotion)
    assert release["result"]["recovery_state"] == "completed"
    assert governed.status(release["recovery_id"])["approval"]["operator"] == "api:test-approver"
    assert client.get("/v1/champion", headers=headers()).json()["active"]["version"] == 2

    rollback = submit("after-release/rollbacks", "rollback-001")
    worker.run(once=True)
    assert approve(rollback).status_code == 202
    worker.run(once=True)
    assert status(rollback)["result"]["recovery_state"] == "completed"
    assert client.get("/v1/champion", headers=headers()).json()["active"]["version"] == 1


def test_simulation_does_not_enter_operational_history(application):
    client, engine, services = application
    normal_id = monitor_fixture(services.monitor_path, "feature")
    before = client.get("/v1/incidents", headers=headers()).json()
    request = {"scenario": "performance", "seed": 2}
    assert_error(client.post("/v1/simulations", json=request), 401, "unauthenticated")
    assert_error(
        client.post("/v1/simulations", json=request, headers=headers(Role.VIEWER, "fixture-123")),
        403,
        "forbidden",
    )
    response = client.post(
        "/v1/simulations",
        json=request,
        headers=headers(Role.OPERATOR, "simulate-123"),
    )
    assert response.status_code == 202, response.text
    Worker(engine, services).run(once=True)
    status = client.get(response.headers["location"], headers=headers()).json()
    report = status["result"]["simulation"]
    assert status["state"] == "succeeded" and report["simulated"]
    assert report["windows"] == 15
    assert any(row["rule"] == "performance" for row in report["incidents"])
    assert all(row["id"] != normal_id for row in report["incidents"])
    assert client.get("/v1/incidents", headers=headers()).json() == before
    assert client.get("/v1/jobs", headers=headers()).json()["items"] == []
    assert client.get("/v1/simulations", headers=headers()).json()["items"][0]["id"] == status["id"]
    assert services.probe.executions == []


def test_local_ingestion_measures_actual_counter_deltas(monkeypatch):
    import aerosentinel.api.dashboard as dashboard

    totals = iter([0, 5, 1])
    times = iter([1.0, 3.0, 5.0])

    class Exporter:
        status = 200

        def __init__(self, hostname, port, *, timeout):
            assert hostname == "127.0.0.1" and port == 19090 and timeout == 1

        def request(self, method, path):
            assert (method, path) == ("GET", "/metrics")

        def getresponse(self):
            return self

        def read(self, _):
            return (
                'aerosentinel_ingestion_records_total{outcome="accepted"} '
                + str(next(totals))
                + '\naerosentinel_ingestion_records_total{outcome="rejected"} 0'
                + '\naerosentinel_ingestion_records_total{outcome="duplicate"} 0\n'
            ).encode()

        def close(self):
            pass

    monkeypatch.setattr(dashboard, "HTTPConnection", Exporter)
    monkeypatch.setattr(dashboard, "monotonic", lambda: next(times))
    source = dashboard.LocalIngestion(19090)
    assert source.read().rate_per_second is None
    assert source.read().rate_per_second == 2.5
    assert source.read().rate_per_second is None
    assert dashboard.LocalIngestion(None).read().status == "unconfigured"
