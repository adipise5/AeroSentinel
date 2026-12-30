import io
import json
import platform
import re
from datetime import datetime, timedelta
from importlib.metadata import version
from pathlib import Path

import joblib
import numpy as np
import optuna
import polars as pl
from threadpoolctl import threadpool_limits

from aerosentinel.forecast.data import BASELINES, eligible, load_rows, read_manifest
from aerosentinel.forecast.models import (
    MODEL_NAMES,
    SEED,
    errors,
    fit,
    latency,
    predict,
    shap_analysis,
    tune,
    walk_scores,
)
from aerosentinel.lake.storage import LakeError, ObjectStore, sha256


def encode(data: dict) -> bytes:
    return (json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def nonempty(frame: pl.DataFrame, name: str) -> pl.DataFrame:
    if not frame.height:
        raise LakeError(f"No usable labels for {name}. Check the cutoffs and Gold snapshot.")
    return frame


def expanding(rows: pl.DataFrame, start: datetime, end: datetime) -> tuple[list, list]:
    hours = int((end - start).total_seconds() // 3600)
    if hours < 8:
        raise LakeError("Training period needs at least eight hours for walk-forward validation.")
    bounds = [start + timedelta(hours=hours * index // 4) for index in range(5)]
    folds, windows = [], []
    for index in range(1, 4):
        split, upper = bounds[index : index + 2]
        folds.append(
            (
                nonempty(eligible(rows, start, split, split), f"fold {index} train"),
                nonempty(eligible(rows, split, upper, upper), f"fold {index} validation"),
            )
        )
        windows.append(
            {
                "train_until": split.isoformat(),
                "validate_until": upper.isoformat(),
                "train_rows": folds[-1][0].height,
                "validation_rows": folds[-1][1].height,
            }
        )
    return folds, windows


def diagnostics(name: str, model, frame: pl.DataFrame, stations: list[str]) -> dict:
    y = frame["target_pm25"].to_numpy()
    predictions = predict(name, model, frame, stations)
    residual = y - predictions
    station_column = frame["station"].to_numpy()
    ranges = {
        "under_35": y < 35,
        "35_to_under_75": (y >= 35) & (y < 75),
        "75_to_under_150": (y >= 75) & (y < 150),
        "150_plus": y >= 150,
    }
    report = {
        **errors(y, predictions),
        "station": {
            station: errors(y[mask], predictions[mask])
            for station in sorted(set(station_column))
            if (mask := station_column == station).any()
        },
        "pollution_range": {
            label: errors(y[mask], predictions[mask]) if mask.any() else {"n": 0}
            for label, mask in ranges.items()
        },
        "residual": {
            "mean_actual_minus_prediction": float(residual.mean()),
            "p05": float(np.percentile(residual, 5)),
            "median": float(np.median(residual)),
            "p95": float(np.percentile(residual, 95)),
        },
    }
    if name in BASELINES:
        primary = "pm25_lag_0h" if name == "persistence" else "pm25_seasonal_naive"
        primary_missing = ~np.isfinite(frame[primary].to_numpy())
        median_fallback = primary_missing & ~np.isfinite(frame["pm25_lag_0h"].to_numpy())
        report["fallback"] = {
            "primary_missing": int(primary_missing.sum()),
            "used_train_median": int(median_fallback.sum()),
        }
    return report


def select(
    store: ObjectStore,
    snapshot: str,
    train_until: datetime,
    validation_until: datetime,
    trials: int,
    output: Path,
) -> dict:
    if output.exists():
        raise LakeError("Choose a fresh run directory.")
    if not re.fullmatch(r"[0-9a-f]{64}", snapshot):
        raise LakeError("Expected the Gold manifest SHA-256.")
    manifest = read_manifest(store, snapshot)
    start = datetime.fromisoformat(manifest.selection["start"])
    end = datetime.fromisoformat(manifest.selection["end_exclusive"])
    if not start < train_until < validation_until < end:
        raise LakeError("Require snapshot start < train cutoff < validation cutoff < snapshot end.")
    stations = list(manifest.selection["stations"])
    data = load_rows(store, manifest, start, validation_until)
    train = nonempty(eligible(data, start, train_until, train_until), "training")
    validation = nonempty(
        eligible(data, train_until, validation_until, validation_until), "validation"
    )
    refit = nonempty(eligible(data, start, validation_until, validation_until), "development refit")
    folds, windows = expanding(data, start, train_until)
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    reports, model_bytes = {}, {}
    with threadpool_limits(limits=1):
        for name in MODEL_NAMES:
            params, history = (
                tune(name, folds, stations, trials) if name in MODEL_NAMES[-2:] else ({}, [])
            )
            model = fit(name, train, stations, params)
            report = {
                "params": params,
                "optuna_trials": history,
                "walk_forward": walk_scores(name, params, folds, stations),
                "validation": diagnostics(name, model, validation, stations),
            }
            if name not in BASELINES:
                report["shap_validation"] = shap_analysis(model, train, validation, stations)
            reports[name] = report
        selected = min(
            MODEL_NAMES,
            key=lambda name: (
                reports[name]["validation"]["mae"],
                reports[name]["validation"]["rmse"],
            ),
        )
        for name in MODEL_NAMES:
            buffer = io.BytesIO()
            joblib.dump(fit(name, refit, stations, reports[name]["params"]), buffer, compress=3)
            model_bytes[name] = buffer.getvalue()

    plan = {
        "schema_version": 1,
        "snapshot": snapshot,
        "availability": manifest.selection["availability"],
        "horizon_hours": manifest.selection["horizon_hours"],
        "seed": SEED,
        "train_until": train_until.isoformat(),
        "validation_until": validation_until.isoformat(),
        "start": start.isoformat(),
        "end_exclusive": end.isoformat(),
        "eligibility": {
            "train": train.height,
            "validation": validation.height,
            "refit": refit.height,
        },
        "stations": stations,
        "trials_per_tree_model": trials,
        "threads": 1,
        "folds": windows,
        "selected": selected,
        "models": reports,
        "model_sha256": {name: sha256(data) for name, data in model_bytes.items()},
        "platform": platform.platform(),
        "dependencies": {
            name: version(name)
            for name in ("numpy", "polars", "scikit-learn", "xgboost", "optuna", "shap")
        },
    }
    output.mkdir(parents=True, exist_ok=False)
    for name, content in model_bytes.items():
        (output / f"{name}.joblib").write_bytes(content)
    (output / "selection.json").write_bytes(encode(plan))
    return {
        "selected": selected,
        "validation": {name: report["validation"]["mae"] for name, report in reports.items()},
        "run": str(output),
    }


def evaluate(store: ObjectStore, directory: Path) -> dict:
    report_path = directory / "test.json"
    if report_path.exists():
        raise LakeError("This frozen run already has its final test report.")
    selection_bytes = (directory / "selection.json").read_bytes()
    plan = json.loads(selection_bytes)
    manifest = read_manifest(store, plan["snapshot"])
    start = datetime.fromisoformat(plan["validation_until"])
    end = datetime.fromisoformat(plan["end_exclusive"])
    as_of = datetime.fromisoformat(manifest.selection["as_of"])
    frame = nonempty(eligible(load_rows(store, manifest, start, end), start, end, as_of), "test")
    reports = {}
    with threadpool_limits(limits=1):
        for name in MODEL_NAMES:
            artifact = (directory / f"{name}.joblib").read_bytes()
            if sha256(artifact) != plan["model_sha256"][name]:
                raise LakeError(f"Frozen model checksum mismatch: {name}.")
            model = joblib.load(io.BytesIO(artifact))
            reports[name] = diagnostics(name, model, frame, plan["stations"])
            reports[name]["latency"] = latency(name, model, frame, plan["stations"])
    result = {
        "snapshot": plan["snapshot"],
        "selection_sha256": sha256(selection_bytes),
        "selected_by_validation": plan["selected"],
        "horizon_hours": plan["horizon_hours"],
        "start": start.isoformat(),
        "end_exclusive": end.isoformat(),
        "label_as_of": as_of.isoformat(),
        "models": reports,
    }
    with report_path.open("xb") as file:
        file.write(encode(result))
    return result
