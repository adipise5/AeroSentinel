import time
from collections.abc import Sequence

import numpy as np
import optuna
import polars as pl
import shap
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.pipeline import make_pipeline
from xgboost import DMatrix, XGBRegressor

from aerosentinel.forecast.data import BASELINES, ML_FEATURES

MODEL_NAMES = (*BASELINES, "linear", "random_forest", "xgboost")
SEED = 42


def design(frame: pl.DataFrame, stations: Sequence[str]) -> np.ndarray:
    return (
        frame.select(
            *ML_FEATURES,
            *(
                pl.col("station").eq(station).cast(pl.Float64).alias(f"station={station}")
                for station in stations
            ),
        )
        .to_numpy()
        .astype(np.float64, copy=False)
    )


def fit(name: str, frame: pl.DataFrame, stations: Sequence[str], params: dict):
    target = frame["target_pm25"].to_numpy()
    if name in BASELINES:
        return float(np.median(target))
    if name == "linear":
        estimator = LinearRegression()
    elif name == "random_forest":
        estimator = RandomForestRegressor(random_state=SEED, n_jobs=1, **params)
    else:
        estimator = XGBRegressor(
            random_state=SEED, n_jobs=1, tree_method="hist", objective="reg:squarederror", **params
        )
    model = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), estimator)
    return model.fit(design(frame, stations), target)


def predict(name: str, model, frame: pl.DataFrame, stations: Sequence[str]) -> np.ndarray:
    if name in BASELINES:
        recent = frame["pm25_lag_0h"].to_numpy()
        if name == "seasonal_naive":
            seasonal = frame["pm25_seasonal_naive"].to_numpy()
            recent = np.where(np.isfinite(seasonal), seasonal, recent)
        return np.where(np.isfinite(recent), recent, model)
    return np.maximum(0, model.predict(design(frame, stations)))


def errors(y: np.ndarray, prediction: np.ndarray) -> dict:
    return {
        "n": len(y),
        "mae": float(mean_absolute_error(y, prediction)),
        "rmse": float(root_mean_squared_error(y, prediction)),
    }


def walk_scores(name: str, params: dict, folds: list, stations: Sequence[str]) -> list[dict]:
    return [
        errors(
            high["target_pm25"].to_numpy(),
            predict(name, fit(name, low, stations, params), high, stations),
        )
        for low, high in folds
    ]


def tune(name: str, folds: list, stations: Sequence[str], trials: int) -> tuple[dict, list]:
    def objective(trial: optuna.Trial) -> float:
        if name == "random_forest":
            params = {
                "n_estimators": trial.suggest_categorical("n_estimators", [24, 48, 72]),
                "max_depth": trial.suggest_int("max_depth", 4, 12),
                "min_samples_leaf": trial.suggest_int("min_samples_leaf", 2, 16),
                "max_features": trial.suggest_categorical("max_features", [0.5, 0.8, 1.0]),
            }
        else:
            params = {
                "n_estimators": trial.suggest_categorical("n_estimators", [32, 64, 96]),
                "max_depth": trial.suggest_int("max_depth", 2, 6),
                "learning_rate": trial.suggest_float("learning_rate", 0.025, 0.18, log=True),
                "min_child_weight": trial.suggest_int("min_child_weight", 1, 12),
                "reg_lambda": trial.suggest_float("reg_lambda", 0.5, 8.0, log=True),
            }
        scores = walk_scores(name, params, folds, stations)
        trial.set_user_attr("folds", scores)
        return float(np.mean([score["mae"] for score in scores]))

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=SEED))
    study.optimize(objective, n_trials=trials, n_jobs=1)
    return study.best_params, [
        {
            "number": t.number,
            "params": t.params,
            "mean_fold_mae": t.value,
            "folds": t.user_attrs["folds"],
        }
        for t in study.trials
    ]


def shap_analysis(
    model, train: pl.DataFrame, validation: pl.DataFrame, stations: Sequence[str]
) -> dict:
    imputer, estimator = model.steps[0][1], model.steps[1][1]
    sample = imputer.transform(
        design(validation.sample(n=min(96, validation.height), seed=SEED), stations)
    )
    if isinstance(estimator, XGBRegressor):
        contributions = estimator.get_booster().predict(
            DMatrix(sample, nthread=1), pred_contribs=True
        )
        explanation = shap.Explanation(
            values=contributions[:, :-1], base_values=contributions[:, -1], data=sample
        )
    elif isinstance(estimator, LinearRegression):
        background = imputer.transform(
            design(train.sample(n=min(96, train.height), seed=SEED), stations)
        )
        explanation = shap.LinearExplainer(estimator, background)(sample)
    else:
        explanation = shap.TreeExplainer(estimator)(sample)
    importance = np.abs(explanation.values).mean(axis=0)
    names = (*ML_FEATURES, *(f"station={name}" for name in stations))
    return {
        "rows": len(sample),
        "mean_abs_shap": dict(
            sorted(zip(names, importance.tolist(), strict=True), key=lambda pair: -pair[1])
        ),
    }


def latency(name: str, model, frame: pl.DataFrame, stations: Sequence[str]) -> dict:
    sampled = frame.sample(n=min(120, frame.height), seed=SEED)
    rows = [sampled.slice(index, 1) for index in range(sampled.height)]
    for row in rows[:10]:
        predict(name, model, row, stations)
    timings = []
    for row in rows:
        start = time.perf_counter_ns()
        predict(name, model, row, stations)
        timings.append((time.perf_counter_ns() - start) / 1_000_000)
    return {
        "samples": len(timings),
        "p50_ms": float(np.percentile(timings, 50)),
        "p95_ms": float(np.percentile(timings, 95)),
    }
