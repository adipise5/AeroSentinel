"""Small, bounded local telemetry contract shared by CLI processes and the API."""

import logging
import os
import re
import sys
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from uuid import uuid4

import psutil
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import REGISTRY, Histogram, start_http_server
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

from aerosentinel.logging import configure_logging

LOG = logging.getLogger(__name__)
correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
TRACE_HEADERS = ("traceparent", "tracestate", "x-request-id")
TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
PROPAGATOR = TraceContextTextMapPropagator()
provider: TracerProvider | None = None

HTTP_DURATION = Histogram(
    "aerosentinel_http_request_seconds",
    "Time spent handling an HTTP request through the response setup.",
    ("method", "route", "status"),
)
OPERATION_DURATION = Histogram(
    "aerosentinel_operation_seconds",
    "Elapsed time in an application operation, excluding queue wait.",
    ("operation", "outcome"),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 30, 60, 120, 300, 900),
)


INVESTIGATION_DURATION = Histogram(
    "aerosentinel_investigation_seconds",
    "Elapsed execution time by diagnosis strategy.",
    ("strategy", "outcome"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 15, 30, 60, 120, 300),
)


def validate_carrier(source: Mapping[str, str]) -> dict[str, str]:
    return {
        key: value
        for key in TRACE_HEADERS
        if isinstance((value := source.get(key)), str)
        and len(value) <= 512
        and value.isascii()
        and (key != "x-request-id" or TOKEN.fullmatch(value))
    }


def capture() -> dict[str, str]:
    headers: dict[str, str] = {}
    PROPAGATOR.inject(headers)
    if value := correlation_id.get():
        headers["x-request-id"] = value
    return validate_carrier(headers)


@contextmanager
def span(name: str, *, headers=None, kind=trace.SpanKind.INTERNAL):
    carrier = validate_carrier(headers) if headers is not None else None
    parent = PROPAGATOR.extract(carrier) if carrier else None
    cid = (carrier or {}).get("x-request-id") or correlation_id.get() or uuid4().hex
    token = correlation_id.set(cid)
    tracer = provider.get_tracer("aerosentinel") if provider else trace.NoOpTracer()
    try:
        with tracer.start_as_current_span(
            name,
            context=parent,
            kind=kind,
            record_exception=False,
            set_status_on_exception=False,
        ) as active:
            active.set_attribute("aerosentinel.correlation_id", cid)
            try:
                yield active
            except Exception as exc:
                # Error text can contain connection details. Export the type only.
                active.set_status(trace.StatusCode.ERROR)
                active.set_attribute("error.type", type(exc).__name__)
                raise
    finally:
        correlation_id.reset(token)


def operation(name: str):
    def decorate(func):
        @wraps(func)
        def measured(*args, **kwargs):
            with span(name) as active:
                start = perf_counter()
                outcome = "completed"
                try:
                    result = func(*args, **kwargs)
                    if isinstance(result, dict):
                        if result.get("error_type") or result.get("state") == "failed":
                            outcome = "failed"
                        elif result.get("state") == "rejected":
                            outcome = "rejected"
                    return result
                except Exception:
                    outcome = "failed"
                    raise
                finally:
                    OPERATION_DURATION.labels(name, outcome).observe(perf_counter() - start)
                    if outcome == "failed":
                        active.set_status(trace.StatusCode.ERROR)
                    LOG.info("%s %s", name, outcome, extra={"event": "operation.complete"})

        return measured

    return decorate


class ProcessStats:
    def __init__(self):
        self.process = psutil.Process()

    def collect(self):
        cpu = self.process.cpu_times()
        yield CounterMetricFamily(
            "aerosentinel_process_cpu_seconds",
            "User and system CPU seconds.",
            value=cpu.user + cpu.system,
        )
        yield GaugeMetricFamily(
            "aerosentinel_process_resident_bytes",
            "Resident bytes of this process.",
            value=self.process.memory_info().rss,
        )


def initialize(service: str, level: str = "INFO") -> None:
    global provider
    configure_logging(level=level, stream=sys.stderr)
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if endpoint and provider is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider = TracerProvider(resource=Resource.create({"service.name": service}))
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=endpoint, timeout=2),
                max_queue_size=512,
                max_export_batch_size=64,
                schedule_delay_millis=1000,
            )
        )


def serve_metrics(*, collector=None, registry=REGISTRY, port: int | None = None) -> None:
    port = port or int(os.getenv("AEROSENTINEL_METRICS_PORT", "0"))
    if not port:
        return
    registry.register(ProcessStats())
    if collector is not None:
        registry.register(collector)
    addr = "0.0.0.0" if os.getenv("AEROSENTINEL_CONTAINER_NETWORK") == "1" else "127.0.0.1"
    start_http_server(port, addr=addr, registry=registry)
