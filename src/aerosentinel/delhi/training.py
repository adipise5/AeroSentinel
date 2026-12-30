from datetime import datetime, timedelta
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import joblib
import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from aerosentinel.delhi.baseline import (
    ARCHIVE_DELAY_MINUTES,
    archive_predictions,
    hourly,
    read_archive,
)
from aerosentinel.delhi.data import STATIONS, DelhiError, atomic_write, write_json

BOOSTER = "hist_gradient_boosting"
LAGS = (1, 2, 3, 6, 12, 24, 48)
STATION_FEATURES = tuple(f"station_{station.location}" for station in STATIONS)
FEATURES = (
    "prediction",
    "feature_age",
    "tod_sin",
    "tod_cos",
    "weekday_sin",
    "weekday_cos",
    "daily_delta",
    "has_daily",
    "recent_mean_delta",
    "recent_slope",
    *(f"delta_{lag}h" for lag in LAGS),
    *(f"has_{lag}h" for lag in LAGS),
    *STATION_FEATURES,
)


def features(hours: pl.DataFrame, start: datetime, end: datetime) -> pl.DataFrame:
    rows = archive_predictions(hours, start, end).filter(pl.col("prediction").is_not_null())
    return feature_rows(hours, rows)


def feature_rows(hours: pl.DataFrame, rows: pl.DataFrame) -> pl.DataFrame:
    clock = pl.col("target_hour_end").dt.convert_time_zone("Asia/Kolkata")
    minute = clock.dt.hour().cast(pl.Float64) * 60 + clock.dt.minute()
    weekday = clock.dt.weekday().cast(pl.Float64)
    rows = rows.with_columns(
        (pl.col("origin") - pl.col("feature_hour_end")).dt.total_hours().alias("feature_age"),
        (minute * (2 * np.pi / 1440)).sin().alias("tod_sin"),
        (minute * (2 * np.pi / 1440)).cos().alias("tod_cos"),
        (weekday * (2 * np.pi / 7)).sin().alias("weekday_sin"),
        (weekday * (2 * np.pi / 7)).cos().alias("weekday_cos"),
        *(
            (pl.col("station") == station.location).cast(pl.Float64).alias(name)
            for station, name in zip(STATIONS, STATION_FEATURES, strict=True)
        ),
    )
    for lag in LAGS:
        shifted = hours.select(
            "station",
            (pl.col("hour_end") + pl.duration(hours=lag)).alias("feature_hour_end"),
            pl.col("pm25").alias(f"lag_{lag}"),
        )
        rows = rows.join(shifted, on=["station", "feature_hour_end"], how="left", validate="m:1")
    daily = hours.select(
        "station",
        (pl.col("hour_end") + pl.duration(hours=24)).alias("target_hour_end"),
        pl.col("pm25").alias("daily"),
    )
    rows = rows.join(daily, on=["station", "target_hour_end"], how="left", validate="m:1")
    latest = pl.col("prediction")
    return rows.with_columns(
        (pl.col("daily") - latest).fill_null(0).alias("daily_delta"),
        pl.col("daily").is_not_null().cast(pl.Float64).alias("has_daily"),
        (pl.mean_horizontal("lag_1", "lag_2", "lag_3") - latest)
        .fill_null(0)
        .alias("recent_mean_delta"),
        (latest - pl.col("lag_1")).fill_null(0).alias("recent_slope"),
        *((pl.col(f"lag_{lag}") - latest).fill_null(0).alias(f"delta_{lag}h") for lag in LAGS),
        *(pl.col(f"lag_{lag}").is_not_null().cast(pl.Float64).alias(f"has_{lag}h") for lag in LAGS),
    ).sort("target_hour_end", "station")


def fit_spark(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    try:
        from pyspark.ml.feature import VectorAssembler
        from pyspark.ml.regression import LinearRegression
        from pyspark.sql import SparkSession
    except ImportError:
        raise DelhiError("Install optional PySpark 4.1.2 to use --spark.") from None
    spark = (
        SparkSession.builder.master("local[2]")
        .appName("aerosentinel-delhi-ridge")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.driver.memory", "1g")
        .getOrCreate()
    )
    try:
        with TemporaryDirectory(prefix="aerosentinel-spark-") as cache:
            path = Path(cache) / "features.parquet"
            pl.DataFrame(x, schema=FEATURES, orient="row").with_columns(
                pl.Series("label", y)
            ).write_parquet(path)
            rows = spark.read.parquet(str(path))
            data = VectorAssembler(inputCols=list(FEATURES), outputCol="features").transform(rows)
            model = LinearRegression(
                regParam=1.0, elasticNetParam=0.0, maxIter=50, predictionCol="fitted_residual"
            ).fit(data)
        return model.coefficients.toArray(), float(model.intercept)
    finally:
        spark.stop()


def score(actual: np.ndarray, predicted: np.ndarray) -> dict:
    error = actual - predicted
    if not len(error):
        return {"n": 0, "mae": None, "rmse": None}
    return {
        "n": len(error),
        "mae": float(np.abs(error).mean()),
        "rmse": float(np.sqrt((error**2).mean())),
    }


def audit(rows: pl.DataFrame, predictions: np.ndarray) -> dict:
    actual = rows["actual"].to_numpy()
    stations = rows["station"].to_numpy()
    return {
        "overall": score(actual, predictions),
        "at_least_150": score(actual[actual >= 150], predictions[actual >= 150]),
        "stations": {
            station.name: score(
                actual[stations == station.location], predictions[stations == station.location]
            )
            for station in STATIONS
        },
    }


def train(
    directory: Path,
    validation_start: datetime,
    test_start: datetime,
    end: datetime,
    spark: bool,
    output_dir: Path | None = None,
) -> dict:
    archive = read_archive(directory)
    output_dir = output_dir or directory
    warmup = archive.start + timedelta(hours=55)
    if not warmup < validation_start < test_start < end <= archive.end:
        raise DelhiError("Training, validation, and test must be ordered inside the archive.")
    rows = features(hourly(archive.data), warmup, end)
    delay = timedelta(minutes=ARCHIVE_DELAY_MINUTES)
    target = pl.col("target_hour_end")
    splits = {
        "train": rows.filter(target < validation_start - delay),
        "validation": rows.filter(
            target.is_between(validation_start, test_start - delay, closed="left")
        ),
        "test": rows.filter(target.is_between(test_start, end, closed="left")),
    }
    if min(frame.height for frame in splits.values()) < 50:
        raise DelhiError("Each chronological split must have at least 50 eligible pairs.")
    reference = splits["train"]
    x = reference.select(FEATURES).to_numpy()
    y = (reference["actual"] - reference["prediction"]).to_numpy()
    with threadpool_limits(limits=2):
        ridge = make_pipeline(StandardScaler(), Ridge(alpha=100.0)).fit(x, y)
        trees = HistGradientBoostingRegressor(
            loss="absolute_error",
            max_iter=100,
            max_leaf_nodes=15,
            min_samples_leaf=45,
            l2_regularization=5,
            early_stopping=False,
            random_state=42,
        ).fit(x, y)
        coefficients, intercept = fit_spark(x, y) if spark else (None, None)

        def estimates(frame: pl.DataFrame) -> dict[str, np.ndarray]:
            matrix = frame.select(FEATURES).to_numpy()
            persistence = frame["prediction"].to_numpy()
            predictions = {
                "persistence": persistence,
                "seasonal_naive": persistence + frame["daily_delta"].to_numpy(),
                "autoregressive_ridge": persistence + ridge.predict(matrix),
                "hist_gradient_boosting": persistence + trees.predict(matrix),
            }
            if coefficients is not None:
                predictions["spark_autoregressive_ridge"] = (
                    persistence + matrix @ coefficients + intercept
                )
            return {name: np.maximum(values, 0) for name, values in predictions.items()}

        validation = splits["validation"]
        validation_scores = {
            name: audit(validation, values) for name, values in estimates(validation).items()
        }
        selected = min(
            validation_scores, key=lambda name: validation_scores[name]["overall"]["mae"]
        )
        test = splits["test"]
        test_predictions = estimates(test)
        test_scores = {name: audit(test, values) for name, values in test_predictions.items()}

    output = BytesIO()
    test.select("station", "target_hour_end", "origin", "actual", "feature_hour_end").with_columns(
        *(pl.Series(name, values) for name, values in test_predictions.items())
    ).write_parquet(output)
    payload = output.getvalue()
    digest = sha256(payload).hexdigest()
    predictions_path = f"training-test-{digest}.parquet"
    atomic_write(output_dir / predictions_path, payload)
    fitted = BytesIO()
    joblib.dump(
        {
            "features": FEATURES,
            "autoregressive_ridge": ridge,
            "hist_gradient_boosting": trees,
            "spark_coefficients": coefficients,
            "spark_intercept": intercept,
        },
        fitted,
        compress=3,
    )
    model_payload = fitted.getvalue()
    model_digest = sha256(model_payload).hexdigest()
    models_path = f"training-models-{model_digest}.joblib"
    atomic_write(output_dir / models_path, model_payload)
    report = {
        "schema_version": 1,
        "archive_sha256": archive.digest,
        "manifest_sha256": archive.manifest_digest,
        "horizon_hours": 1,
        "training_targets_from_utc": warmup.isoformat(),
        "validation_start_utc": validation_start.isoformat(),
        "test_start_utc": test_start.isoformat(),
        "test_end_utc_exclusive": end.isoformat(),
        "reporting_delay_minutes": ARCHIVE_DELAY_MINUTES,
        "samples": {name: frame.height for name, frame in splits.items()},
        "features": list(FEATURES),
        "selected_on_validation": selected,
        "validation": validation_scores,
        "test": test_scores,
        "packages": {
            name: version(name)
            for name in ("polars", "scikit-learn", "numpy", *(("pyspark",) if spark else ()))
        },
        "models": models_path,
        "models_sha256": model_digest,
        "predictions": predictions_path,
        "predictions_sha256": digest,
    }
    write_json(output_dir / "training.json", report)
    return report
