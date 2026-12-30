from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO

import polars as pl
import pytest

from aerosentinel.api.delhi_experiment import comparison
from aerosentinel.api.errors import APIError
from aerosentinel.delhi.data import STATIONS, write_json
from aerosentinel.delhi.training import FEATURES, features

STATION = STATIONS[0].location


def test_training_features_ignore_newer_observations():
    target = datetime(2026, 12, 2, 12, tzinfo=UTC)
    rows = [(STATION, target - timedelta(hours=lag), float(100 - lag)) for lag in range(60)]
    hours = pl.DataFrame(rows, orient="row", schema=["station", "hour_end", "pm25"])
    revised = hours.with_columns(
        pl.when(pl.col("hour_end") > target - timedelta(hours=3))
        .then(pl.col("pm25") + 600)
        .otherwise(pl.col("pm25"))
        .alias("pm25")
    )
    first = features(hours, target, target + timedelta(hours=1))
    second = features(revised, target, target + timedelta(hours=1))
    assert first["prediction"].item() == 97
    assert first["delta_1h"].item() == -1
    assert first["daily_delta"].item() == -21
    assert first["actual"].item() != second["actual"].item()
    assert first.select(FEATURES).equals(second.select(FEATURES))


def test_comparison_reads_only_the_checksummed_holdout(tmp_path):
    target = datetime(2026, 12, 27, 12, tzinfo=UTC)
    frame = pl.DataFrame(
        {
            "station": [STATION],
            "target_hour_end": [target],
            "actual": [45.0],
            "persistence": [80.0],
            "hist_gradient_boosting": [50.0],
        }
    )
    output = BytesIO()
    frame.write_parquet(output)
    payload = output.getvalue()
    digest = sha256(payload).hexdigest()
    path = tmp_path / f"training-test-{digest}.parquet"
    path.write_bytes(payload)
    score = {"n": 1, "mae": 5, "rmse": 5}
    metrics = {"overall": score, "at_least_150": score, "stations": {STATIONS[0].name: score}}
    models = {"hist_gradient_boosting": metrics, "persistence": metrics}
    write_json(
        tmp_path / "training.json",
        {
            "selected_on_validation": "hist_gradient_boosting",
            "validation": models,
            "test": models,
            "test_start_utc": "2026-12-01T00:00:00Z",
            "test_end_utc_exclusive": "2026-12-28T00:00:00Z",
            "reporting_delay_minutes": 120,
            "predictions": path.name,
            "predictions_sha256": digest,
        },
    )
    result = comparison(tmp_path, STATION)
    assert result.series[0].forecast == 50
    assert result.series[0].reference == 80
    assert result.series[0].actual == 45
    path.write_bytes(b"modified")
    with pytest.raises(APIError, match="could not be verified"):
        comparison(tmp_path, STATION)
