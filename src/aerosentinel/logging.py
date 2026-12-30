"""Structured JSON logging for the application logger."""

import json
import logging
from datetime import UTC, datetime
from typing import TextIO


class JsonFormatter(logging.Formatter):
    """Emit one JSON record per line with only the supported context fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("event", "correlation_id"):
            value = getattr(record, field, None)
            if isinstance(value, str) and value:
                payload[field] = value
        for field in ("route", "status", "duration_ms"):
            value = getattr(record, field, None)
            if isinstance(value, (str, int, float)):
                payload[field] = value
        from opentelemetry.trace import get_current_span

        from aerosentinel.observability import correlation_id

        if value := correlation_id.get():
            payload.setdefault("correlation_id", value)
        context = get_current_span().get_span_context()
        if context.is_valid:
            payload["trace_id"] = f"{context.trace_id:032x}"
            payload["span_id"] = f"{context.span_id:016x}"
        if record.exc_info and record.exc_info[0]:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(*, level: str, stream: TextIO) -> logging.Logger:
    """Configure the application namespace once at the process boundary."""
    logger = logging.getLogger("aerosentinel")
    logger.setLevel(level)
    logger.propagate = False
    for handler in logger.handlers[:]:
        if isinstance(handler.formatter, JsonFormatter):
            logger.removeHandler(handler)
            handler.close()

    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    return logger
