import json
import re
from contextlib import closing
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from sqlite3 import connect
from time import perf_counter
from typing import Literal

import joblib
import numpy as np
from pydantic import BaseModel, FiniteFloat
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits

from aerosentinel.delhi.baseline import ARCHIVE_DELAY_MINUTES, MODEL
from aerosentinel.delhi.data import STATIONS, DelhiError
from aerosentinel.delhi.training import BOOSTER, FEATURES

BOOSTED_MODEL = "delhi-openaq-gradient-boosting-v1"
MIN_MATCHED = 50
MIN_MAE_IMPROVEMENT = 0.05
MAX_SMOKE_LATENCY_MS = 100
SHA256 = re.compile(r"[0-9a-f]{64}")


class Score(BaseModel):
    n: int
    mae: FiniteFloat
    rmse: FiniteFloat


class ModelValidation(BaseModel):
    overall: Score
    stations: dict[str, Score]


class ValidationReport(BaseModel):
    schema_version: Literal[1]
    selected_on_validation: Literal["hist_gradient_boosting"]
    horizon_hours: Literal[1]
    reporting_delay_minutes: Literal[120]
    features: list[str]
    models: str
    models_sha256: str
    packages: dict[str, str]
    validation: dict[str, ModelValidation]


class Release(BaseModel):
    model: Literal["delhi-openaq-gradient-boosting-v1", "delhi-openaq-persistence-v1"]
    artifact_sha256: str | None = None
    report_sha256: str | None = None
    sklearn_version: str | None = None


def check_validation(report: ValidationReport) -> dict:
    baseline = report.validation.get("persistence")
    candidate = report.validation.get(BOOSTER)
    if baseline is None or candidate is None or tuple(report.features) != FEATURES:
        raise DelhiError("Required validation metrics or feature schema are missing.")
    before, after = baseline.overall, candidate.overall
    if (
        min(before.mae, before.rmse, after.mae, after.rmse) < 0
        or before.n != after.n
        or before.n < MIN_MATCHED
        or before.mae <= 0
        or after.mae > before.mae * (1 - MIN_MAE_IMPROVEMENT)
        or after.rmse > before.rmse
    ):
        raise DelhiError("Candidate failed the matched validation improvement gate.")
    for station in STATIONS:
        a, b = baseline.stations.get(station.name), candidate.stations.get(station.name)
        if (
            a is None
            or b is None
            or a.n != b.n
            or a.n < MIN_MATCHED
            or min(a.mae, b.mae, a.rmse, b.rmse) < 0
            or b.mae > a.mae
        ):
            raise DelhiError(f"Candidate failed the validation gate for {station.name}.")
    return {"persistence": before.model_dump(), "candidate": after.model_dump()}


@lru_cache(maxsize=2)
def deserialize(payload: bytes) -> HistGradientBoostingRegressor:
    # Only a locally trained, checksummed artifact pinned by the operator enters this loader.
    bundle = joblib.load(BytesIO(payload))
    estimator = bundle[BOOSTER]
    if (
        tuple(bundle["features"]) != FEATURES
        or type(estimator) is not HistGradientBoostingRegressor
        or estimator.n_features_in_ != len(FEATURES)
    ):
        raise DelhiError("Activated model bundle has an incompatible feature schema.")
    return estimator


def read_estimator(directory: Path, release: Release) -> HistGradientBoostingRegressor:
    digest = release.artifact_sha256
    if digest is None or SHA256.fullmatch(digest) is None:
        raise DelhiError("Activated model digest is invalid.")
    if release.sklearn_version != version("scikit-learn"):
        raise DelhiError("Activated model requires a different scikit-learn version.")
    payload = (directory / "training" / f"training-models-{digest}.joblib").read_bytes()
    if sha256(payload).hexdigest() != digest:
        raise DelhiError("Activated model artifact checksum mismatch.")
    try:
        return deserialize(payload)
    except DelhiError:
        raise
    except Exception as exc:
        raise DelhiError(f"Activated model could not be loaded ({type(exc).__name__}).") from None


def current(directory: Path) -> Release:
    path = directory / "release.sqlite"
    if not path.is_file():
        return Release(model=MODEL)
    with closing(connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=3)) as db:
        latest = db.execute(
            "SELECT release FROM releases ORDER BY generation DESC LIMIT 1"
        ).fetchone()
    return Release.model_validate_json(latest[0]) if latest is not None else Release(model=MODEL)


def record(directory: Path, release: Release, operator: str, evidence: dict) -> dict:
    if not operator or len(operator) > 100:
        raise DelhiError("Supply a local operator name between 1 and 100 characters.")
    directory.mkdir(parents=True, exist_ok=True)
    with closing(connect(directory / "release.sqlite", timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """CREATE TABLE IF NOT EXISTS releases (
                generation INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, operator TEXT NOT NULL,
                release TEXT NOT NULL, evidence TEXT NOT NULL
            )"""
        )
        latest = db.execute(
            "SELECT generation, release FROM releases ORDER BY generation DESC LIMIT 1"
        ).fetchone()
        if latest is not None and Release.model_validate_json(latest[1]) == release:
            return {"generation": latest[0], "active": release.model_dump(), "changed": False}
        cursor = db.execute(
            "INSERT INTO releases(recorded_at, operator, release, evidence) VALUES (?, ?, ?, ?)",
            (
                datetime.now(UTC).isoformat(),
                operator,
                release.model_dump_json(),
                json.dumps(evidence),
            ),
        )
        return {
            "generation": cursor.lastrowid,
            "active": release.model_dump(),
            "changed": True,
            "evidence": evidence,
        }


def activate(directory: Path, digest: str, operator: str) -> dict:
    report_data = (directory / "training" / "training.json").read_bytes()
    report = ValidationReport.model_validate_json(report_data)
    if (
        SHA256.fullmatch(digest) is None
        or report.models_sha256 != digest
        or report.models != f"training-models-{digest}.joblib"
        or report.reporting_delay_minutes != ARCHIVE_DELAY_MINUTES
    ):
        raise DelhiError("Requested digest and feature timing must match the training report.")
    evidence = check_validation(report)
    release = Release(
        model=BOOSTED_MODEL,
        artifact_sha256=digest,
        report_sha256=sha256(report_data).hexdigest(),
        sklearn_version=report.packages.get("scikit-learn"),
    )
    estimator = read_estimator(directory, release)
    with threadpool_limits(limits=1):
        features = np.zeros((len(STATIONS), len(FEATURES)))
        features[:, 0] = 100
        features[:, 1] = ARCHIVE_DELAY_MINUTES / 60
        features[:, -len(STATIONS) :] = np.eye(len(STATIONS))
        started = perf_counter()
        values = estimator.predict(features)
        milliseconds = (perf_counter() - started) * 1000
    if not np.isfinite(values).all() or milliseconds > MAX_SMOKE_LATENCY_MS:
        raise DelhiError("Candidate failed the finite-output or latency smoke check.")
    return record(directory, release, operator, evidence | {"smoke_ms": milliseconds})
