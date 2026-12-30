import json
import logging
from datetime import datetime, timedelta
from io import StringIO

import pytest

from aerosentinel.logging import JsonFormatter, configure_logging


def test_json_formatter_limits_context_and_encodes_multiline_errors() -> None:
    record = logging.LogRecord(
        "aerosentinel.test", logging.ERROR, __file__, 1, "first\nsecond", (), None
    )
    record.event = "processing.failed"
    record.correlation_id = "run-1"
    record.unrelated = "unlisted context"

    output = JsonFormatter().format(record)
    payload = json.loads(output)

    assert len(output.splitlines()) == 1
    assert datetime.fromisoformat(payload["timestamp"]).utcoffset() == timedelta()
    assert payload["message"] == "first\nsecond"
    assert payload["level"] == "ERROR"
    assert payload["event"] == "processing.failed"
    assert payload["correlation_id"] == "run-1"
    assert "unrelated" not in payload


def test_configure_logging_replaces_its_handler_and_applies_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = logging.getLogger("aerosentinel")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "propagate", logger.propagate)
    prior_level = logger.level
    initial_stream = StringIO()
    current_stream = StringIO()

    try:
        configure_logging(level="INFO", stream=initial_stream)
        configure_logging(level="WARNING", stream=current_stream)
        logger.info("hidden by level")
        try:
            raise ValueError("internal exception detail")
        except ValueError:
            logger.exception("operation failed")
    finally:
        for handler in logger.handlers:
            handler.close()
        logger.setLevel(prior_level)

    assert initial_stream.getvalue() == ""
    assert len(current_stream.getvalue().splitlines()) == 1
    payload = json.loads(current_stream.getvalue())
    assert payload["error_type"] == "ValueError"
    assert "internal exception detail" not in current_stream.getvalue()
