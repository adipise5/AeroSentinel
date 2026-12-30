import json
import platform
from io import StringIO
from pathlib import Path

import pytest

from aerosentinel.cli import main


def test_doctor_reports_defaults_without_creating_workspace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("AEROSENTINEL_WORKSPACE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    output = StringIO()

    assert main(["doctor"], stdout=output) == 0
    report = json.loads(output.getvalue())
    assert report["workspace_dir"] == ".aerosentinel"
    assert report["python"] == platform.python_version()
    assert report["architecture"] == platform.machine()
    assert not (tmp_path / ".aerosentinel").exists()


def test_doctor_reports_workspace_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AEROSENTINEL_WORKSPACE_DIR", "var/demo")
    output = StringIO()

    assert main(["doctor"], stdout=output) == 0
    assert json.loads(output.getvalue())["workspace_dir"] == "var/demo"


@pytest.mark.parametrize("value", ["", " "])
def test_doctor_rejects_blank_workspace(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AEROSENTINEL_WORKSPACE_DIR", value)
    output = StringIO()
    errors = StringIO()

    assert main(["doctor"], stdout=output, stderr=errors) == 2
    assert output.getvalue() == ""
    assert "workspace directory must not be blank" in errors.getvalue()


def test_doctor_debug_logging_preserves_stdout_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AEROSENTINEL_WORKSPACE_DIR", raising=False)
    monkeypatch.setenv("AEROSENTINEL_LOG_LEVEL", "DEBUG")
    output = StringIO()
    errors = StringIO()

    assert main(["doctor"], stdout=output, stderr=errors) == 0
    assert json.loads(output.getvalue())["workspace_dir"] == ".aerosentinel"
    assert json.loads(errors.getvalue())["event"] == "doctor.completed"


def test_doctor_rejects_invalid_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AEROSENTINEL_WORKSPACE_DIR", raising=False)
    monkeypatch.setenv("AEROSENTINEL_LOG_LEVEL", "unrecognized-level")
    output = StringIO()
    errors = StringIO()

    assert main(["doctor"], stdout=output, stderr=errors) == 2
    assert output.getvalue() == ""
    payload = json.loads(errors.getvalue())
    assert payload["event"] == "doctor.invalid_config"
    assert "log_level" in payload["message"]
    assert "unrecognized-level" not in payload["message"]
