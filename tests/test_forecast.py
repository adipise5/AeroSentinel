from datetime import UTC, datetime, timedelta

import numpy as np
import polars as pl
import pytest

from aerosentinel.forecast.data import ML_FEATURES, eligible
from aerosentinel.forecast.experiment import expanding
from aerosentinel.forecast.models import design, fit, predict
from aerosentinel.ingestion.dataset import SOURCE
from aerosentinel.lake.transform import gold

START = datetime(2014, 1, 1, tzinfo=UTC)


def test_eligible_labels_are_known_before_split_boundary() -> None:
    boundary = START + timedelta(hours=4)
    rows = pl.DataFrame(
        {
            "origin": [START + timedelta(hours=h) for h in (0, 1, 3, 4)],
            "target_time": [START + timedelta(hours=h) for h in (1, 2, 4, 5)],
            "target_available_at": [START + timedelta(hours=h) for h in (1, 5, 4, 5)],
            "target_pm25": [1.0, 2.0, 3.0, 4.0],
        }
    )
    assert eligible(rows, START, boundary, boundary)["target_pm25"].to_list() == [1.0]


def test_walk_forward_uses_expanding_chronological_training_windows() -> None:
    hours = [START + timedelta(hours=h) for h in range(24)]
    targets = [value + timedelta(hours=1) for value in hours]
    rows = pl.DataFrame(
        {
            "origin": hours,
            "target_time": targets,
            "target_available_at": targets,
            "target_pm25": list(range(24)),
        }
    )
    folds, _ = expanding(rows, START, START + timedelta(hours=24))
    assert [train.height for train, _ in folds] == [5, 11, 17]
    for train, validation in folds:
        assert train["target_available_at"].max() < validation["origin"].min()


def test_model_design_and_imputation_see_training_values_only() -> None:
    train = pl.DataFrame({name: [1.0, 3.0, 5.0] for name in ML_FEATURES}).with_columns(
        pl.Series("station", ["a", "b", "a"]), pl.Series("target_pm25", [2.0, 6.0, 10.0])
    )
    model = fit("linear", train, ["a", "b"], {})
    evaluation = train.with_columns(
        pl.lit(10000.0).alias(ML_FEATURES[0]), pl.lit(-999.0).alias("target_pm25")
    )
    predict("linear", model, evaluation, ["a", "b"])
    assert model.steps[0][1].statistics_[0] == 3.0
    assert design(train, ["a", "b"]).shape[1] == len(ML_FEATURES) + 2
    assert np.array_equal(
        design(train, ["a", "b"]),
        design(train.with_columns(pl.lit(0.0).alias("target_pm25")), ["a", "b"]),
    )


def test_baselines_use_available_lags_and_explicit_median_fallback() -> None:
    frame = pl.DataFrame(
        {"pm25_lag_0h": [5.0, None, None], "pm25_seasonal_naive": [8.0, 7.0, None]}
    )
    assert predict("persistence", 4.0, frame, []).tolist() == [5.0, 4.0, 4.0]
    assert predict("seasonal_naive", 4.0, frame, []).tolist() == [8.0, 7.0, 4.0]


@pytest.mark.parametrize(("horizon", "seasonal_index"), [(1, -23), (3, -21), (24, 0), (25, -23)])
def test_gold_targets_and_seasonal_reference_follow_configured_horizon(horizon, seasonal_index):
    indices = [seasonal_index, horizon]
    times = [START + timedelta(hours=h) for h in indices]
    silver = pl.DataFrame(
        {
            "source": [SOURCE, SOURCE],
            "station": ["s", "s"],
            "event_time": times,
            "available_at": times,
            "pm25": [10.0, 99.0],
            **dict.fromkeys(
                ("temperature", "pressure", "dew_point", "rain", "wind_speed"), [1.0, 1.0]
            ),
        }
    )
    features, labels = gold(
        silver,
        stations=("s",),
        start=START,
        end=START + timedelta(hours=1),
        as_of=START + timedelta(hours=horizon + 1),
        simulated=False,
        horizon_hours=horizon,
    )
    assert features["pm25_seasonal_naive"].to_list() == [10.0]
    assert labels["target_pm25"].to_list() == [99.0]
    assert labels["target_time"].to_list() == [times[-1]]


def test_xgboost_shap_uses_native_contributions() -> None:
    from aerosentinel.forecast.models import shap_analysis

    frame = pl.DataFrame({name: list(range(12)) for name in ML_FEATURES}).with_columns(
        pl.lit("a").alias("station"), pl.Series("target_pm25", list(range(12)))
    )
    model = fit("xgboost", frame, ["a"], {"n_estimators": 3})
    report = shap_analysis(model, frame, frame, ["a"])
    assert report["rows"] == 12
    assert set(report["mean_abs_shap"]) == {*ML_FEATURES, "station=a"}
    assert np.isfinite(list(report["mean_abs_shap"].values())).all()
