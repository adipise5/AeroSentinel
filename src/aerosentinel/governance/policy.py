import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np

from aerosentinel.contracts import ModelRef
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.contracts import Action, Policy
from aerosentinel.monitoring.store import read_evidence

PERFORMANCE = {"performance", "station_performance"}
DRIFT = {"feature_drift", "prediction_drift"}
QUALITY = {"schema", "data_quality", "missing"}
ALLOWED = {
    Action.NONE: QUALITY | DRIFT | PERFORMANCE | {"latency", "freshness", "label_coverage"},
    Action.QUARANTINE: QUALITY,
    Action.REPAIR: QUALITY | {"freshness", "latency"},
    Action.RETRAIN: PERFORMANCE,
    Action.EVALUATE: PERFORMANCE | DRIFT,
    Action.PROMOTE: PERFORMANCE,
    Action.REJECT: PERFORMANCE | DRIFT,
    Action.ROLLBACK: PERFORMANCE | {"latency"},
}


def digest(data: dict) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def incident_at(database: Path, incident: str) -> dict:
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        row = db.execute(
            """SELECT i.*, t.evidence_id AS opening_evidence
            FROM incidents i JOIN transitions t ON t.incident_id=i.id AND t.state='open'
            WHERE i.id=?""",
            (incident,),
        ).fetchone()
        if not row:
            raise RecoveryError("Incident has no opening evidence.")
        data = read_evidence(db, row["opening_evidence"])
        signal = next(
            (s for s in data["signals"] if (s["rule"], s["scope"]) == (row["rule"], row["scope"])),
            None,
        )
        if not signal or signal["status"] != "breach":
            raise RecoveryError("Incident opening signal is not a verified breach.")
        return dict(row) | {
            "model": ModelRef.model_validate(data["config"]["model"]).model_dump(),
            "window_end": data["window_end"],
        }


def permits(action: Action, fact: dict, expected_model: str, active_version: int) -> None:
    if fact["rule"] not in ALLOWED[action]:
        raise RecoveryError("Deterministic policy denies this action for the incident signal.")
    if fact["model"]["name"] != expected_model:
        raise RecoveryError("Incident belongs to a different model.")
    if action != Action.NONE and fact["state"] not in {"open", "acknowledged"}:
        raise RecoveryError("Recovery requires an active incident.")
    if action in {Action.RETRAIN, Action.EVALUATE, Action.PROMOTE, Action.ROLLBACK} and (
        fact["model"]["version"] != active_version
    ):
        raise RecoveryError("Incident concerns a stale model version.")


def decision(
    policy: Policy,
    *,
    actual,
    champion,
    challenger,
    station,
    eligible_counts: dict[str, int],
    quarantine_rate: float,
    latency_ms: float,
    reproducible: bool,
) -> dict:
    y, old, new = map(np.asarray, (actual, champion, challenger))
    station = np.asarray(station)
    if not (y.ndim == 1 and y.shape == old.shape == new.shape == station.shape):
        raise RecoveryError("Shadow predictions do not match the evaluation rows.")
    if not len(y) or not all(np.isfinite(x).all() and np.all(x >= 0) for x in (y, old, new)):
        raise RecoveryError(
            "Shadow evaluation requires finite, nonnegative predictions and labels."
        )

    def scores(mask):
        a, b = y[mask] - old[mask], y[mask] - new[mask]
        return {
            "n": len(a),
            "champion_mae": float(np.abs(a).mean()),
            "challenger_mae": float(np.abs(b).mean()),
            "champion_rmse": float(np.sqrt(np.square(a).mean())),
            "challenger_rmse": float(np.sqrt(np.square(b).mean())),
        }

    summary = scores(np.ones(len(y), dtype=bool))
    minimum = max(policy.min_mae_improvement, summary["champion_mae"] * policy.min_mae_relative)
    total = sum(eligible_counts.values())
    counts_valid = set(eligible_counts) == set(policy.stations) and set(station) <= set(
        policy.stations
    )
    gates = {
        "label_coverage": counts_valid
        and len(y) >= policy.min_labels
        and total > 0
        and policy.min_label_coverage <= len(y) / total <= 1,
        "quality": 0 <= quarantine_rate <= policy.max_quarantine_rate,
        "mae_improvement": summary["champion_mae"] - summary["challenger_mae"] >= minimum,
        "rmse": summary["challenger_rmse"]
        <= summary["champion_rmse"] * (1 + policy.max_rmse_relative_regression),
        "latency": 0 <= latency_ms <= policy.max_p95_latency_ms,
        "reproducibility": bool(reproducible),
    }
    stations = {}
    for name in policy.stations:
        mask = station == name
        count = int(mask.sum())
        available = eligible_counts.get(name, 0)
        adequate = (
            count >= policy.min_station_labels
            and available > 0
            and (policy.min_label_coverage <= count / available <= 1)
        )
        result = scores(mask) if count else {"n": 0}
        cap = max(
            policy.max_station_mae_increase,
            result.get("champion_mae", 0) * policy.max_station_relative_regression,
        )
        good = adequate and result["challenger_mae"] <= result["champion_mae"] + cap
        stations[name] = result | {"eligible": available, "max_mae_increase": cap, "passed": good}
    gates["every_station"] = all(item["passed"] for item in stations.values())
    return {
        "passed": all(gates.values()),
        "gates": gates,
        "overall": summary,
        "stations": stations,
        "latency_p95_ms": latency_ms,
        "quarantine_rate": quarantine_rate,
        "required_mae_improvement": minimum,
    }
