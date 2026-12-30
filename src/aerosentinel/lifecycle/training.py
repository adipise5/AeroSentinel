import json
import math
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

import joblib
import mlflow.pyfunc
import numpy as np
import pandas as pd
from mlflow.models import ModelSignature
from mlflow.types import ColSpec, Schema
from threadpoolctl import threadpool_limits

from aerosentinel.forecast.data import ML_FEATURES, eligible, load_rows, read_manifest
from aerosentinel.forecast.experiment import diagnostics, nonempty, select
from aerosentinel.forecast.models import fit, predict
from aerosentinel.governance.artifacts import package_digest
from aerosentinel.lake.storage import LakeError, ObjectStore, sha256
from aerosentinel.lifecycle.contracts import TrainingConfig
from aerosentinel.lifecycle.flavor import ForecastModel


def train(store: ObjectStore, config: TrainingConfig, output: Path) -> dict:
    select(
        store, config.snapshot, config.train_until, config.validation_until, config.trials, output
    )
    return json.loads((output / "selection.json").read_text())


def package_candidate(store: ObjectStore, config: TrainingConfig, output: Path, plan: dict) -> dict:
    algorithm = plan["selected"]
    manifest = read_manifest(store, config.snapshot)
    start = datetime.fromisoformat(manifest.selection["start"])
    rows = load_rows(store, manifest, start, config.validation_until)
    training = nonempty(eligible(rows, start, config.train_until, config.train_until), "training")
    validation = nonempty(
        eligible(rows, config.train_until, config.validation_until, config.validation_until),
        "validation",
    )
    raw_model = output / f"{algorithm}.joblib"
    artifact_sha = sha256(raw_model.read_bytes())
    if artifact_sha != plan["model_sha256"][algorithm]:
        raise LakeError("Frozen candidate estimator does not match the selection digest.")
    with threadpool_limits(limits=1):
        validation_model = fit(
            algorithm, training, plan["stations"], plan["models"][algorithm]["params"]
        )
        metrics = diagnostics(algorithm, validation_model, validation, plan["stations"])
        estimator = joblib.load(raw_model)
        example = validation.select("station", *ML_FEATURES).head(3)
        expected = predict(algorithm, estimator, example, plan["stations"]).tolist()
    for name in ("mae", "rmse"):
        if not math.isclose(
            metrics[name], plan["models"][algorithm]["validation"][name], abs_tol=1e-9
        ):
            raise LakeError(f"Reproduced validation metric differs: {name}")

    columns = [ColSpec("string", "station"), *(ColSpec("double", name) for name in ML_FEATURES)]
    signature = ModelSignature(inputs=Schema(columns), outputs=Schema([ColSpec("double")]))
    payload = pd.DataFrame(example.to_dict(as_series=False))
    payload[list(ML_FEATURES)] = payload[list(ML_FEATURES)].astype(float)
    mlflow.pyfunc.save_model(
        path=str(output / "model"),
        python_model=ForecastModel(algorithm, plan["stations"]),
        artifacts={"estimator": str(raw_model)},
        pip_requirements=[
            *(
                f"{name}=={plan['dependencies'][name]}"
                for name in ("numpy", "polars", "scikit-learn", "xgboost")
            ),
            f"mlflow=={version('mlflow')}",
            "joblib==1.6.0",
            "pandas==2.3.3",
        ],
        signature=signature,
        input_example=payload,
    )
    example_rows = example.to_dicts()
    model = mlflow.pyfunc.load_model(str(output / "model"))
    verify_predictions(model, example_rows, expected)
    return {
        "algorithm": algorithm,
        "artifact_sha256": artifact_sha,
        "package_sha256": package_digest(output / "model"),
        "validation": metrics,
        "smoke": {"rows": example_rows, "expected": expected},
        "horizon_hours": plan["horizon_hours"],
    }


def verify_predictions(model, rows: list[dict], expected: list[float]) -> None:
    frame = pd.DataFrame(rows)
    frame[list(ML_FEATURES)] = frame[list(ML_FEATURES)].astype(float)
    with threadpool_limits(limits=1):
        prediction = model.predict(frame)
    if not np.allclose(prediction, expected, rtol=1e-9, atol=1e-9):
        raise LakeError("Loaded MLflow model failed its prediction smoke check.")
