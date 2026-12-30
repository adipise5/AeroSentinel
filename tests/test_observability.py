import json
import logging

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from prometheus_client import CollectorRegistry, generate_latest

from aerosentinel import observability as obs
from aerosentinel.api.monitor_metrics import MonitorMetrics
from aerosentinel.api.services import Services
from aerosentinel.api.settings import APISettings
from aerosentinel.config import Settings
from aerosentinel.investigation.benchmark import fixture
from aerosentinel.logging import JsonFormatter


def test_trace_headers_propagate_without_credentials_and_log_context(monkeypatch):
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(obs, "provider", provider)

    with obs.span("publish", headers={"x-request-id": "demo-request", "cookie": "ignored"}):
        carrier = obs.capture()
        assert "cookie" not in carrier
    with obs.span("consume", headers=carrier, kind=SpanKind.CONSUMER):
        record = logging.LogRecord("aerosentinel", logging.INFO, "test", 20, "completed", (), None)
        log = json.loads(JsonFormatter().format(record))
        assert log["correlation_id"] == "demo-request"
    parent, child = exporter.get_finished_spans()
    assert child.parent.span_id == parent.context.span_id
    assert child.context.trace_id == parent.context.trace_id
    assert log["trace_id"] == f"{child.context.trace_id:032x}"
    assert obs.correlation_id.get() is None
    assert not obs.validate_carrier({"x-request-id": "invalid\nline", "authorization": "token"})


def test_failed_operation_exports_type_without_exception_text(monkeypatch):
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(obs, "provider", provider)

    @obs.operation("test_failure")
    def operation():
        raise ValueError("credential-content")

    with pytest.raises(ValueError):
        operation()
    (record,) = exporter.get_finished_spans()
    assert record.status.status_code == StatusCode.ERROR
    assert record.attributes["error.type"] == "ValueError"
    assert not record.events
    assert "credential-content" not in record.to_json()


def test_monitor_metrics_project_readonly_observed_evidence(tmp_path):
    path = tmp_path / "monitor.sqlite"
    data = Services(Settings(), APISettings(database_uri="postgresql://", monitor_database=path))
    registry = CollectorRegistry()
    registry.register(MonitorMetrics(data))
    assert b"aerosentinel_monitor_available 0.0" in generate_latest(registry)

    fixture(path, "station")
    before = path.read_bytes()
    metrics = generate_latest(registry)
    assert b"aerosentinel_monitor_available 1.0" in metrics
    assert b'aerosentinel_monitor_pm25_error{statistic="mae"}' in metrics
    assert b'aerosentinel_monitor_validation_failures{rule="schema"}' in metrics
    assert b'aerosentinel_monitor_incidents_total{severity="critical"}' in metrics
    assert path.read_bytes() == before


def test_native_ollama_bridge_requires_both_flags_and_a_fixed_local_host(monkeypatch):
    from aerosentinel.investigation import InvestigationError
    from aerosentinel.investigation.ollama import NativeOllama

    endpoint = "http://host.docker.internal:11434"
    monkeypatch.setenv("AEROSENTINEL_CONTAINER_NETWORK", "1")
    monkeypatch.delenv("AEROSENTINEL_ALLOW_HOST_OLLAMA", raising=False)
    with pytest.raises(InvestigationError, match="loopback"):
        NativeOllama(endpoint)
    monkeypatch.setenv("AEROSENTINEL_ALLOW_HOST_OLLAMA", "1")
    assert NativeOllama(endpoint).host == "host.docker.internal"
    with pytest.raises(InvestigationError, match="loopback"):
        NativeOllama("http://example.org:11434")
