"""Fixed, labeled failure injections and control windows for detector evaluation."""

from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import numpy as np

from aerosentinel.contracts import ModelRef, ObservationEvent, Prediction
from aerosentinel.monitoring.contracts import Bundle, Label, MonitorConfig, Receipt, Telemetry
from aerosentinel.monitoring.store import database, history, run

REFERENCE_END = datetime(2025, 1, 1, tzinfo=UTC)
START = REFERENCE_END + timedelta(hours=3)
ONSET = START + timedelta(hours=4)
UNTIL = START + timedelta(hours=9)
HOUR = timedelta(hours=1)
STATIONS = ("station-a", "station-b", "station-c")
MODEL = ModelRef(name="aerosentinel-pm25", version=1)
CASES = {
    "stable": set(),
    "small-shift-control": set(),
    "schema": {("schema", "global")},
    "quality": {("data_quality", "global")},
    "missing": {("missing", "pm25_lag_0h")},
    "feature": {("feature_drift", "pm25_lag_0h")},
    "prediction": {("prediction_drift", "global")},
    "performance": {("performance", "global"), *(("station_performance", s) for s in STATIONS)},
    "station": {("station_performance", "station-a")},
    "concept": {("performance", "global"), *(("station_performance", s) for s in STATIONS)},
    "labels": {("label_coverage", "global"), *(("label_coverage", s) for s in STATIONS)},
    "latency": {("latency", "global")},
    "freshness": {("freshness", "station-b")},
}


def configuration(stream: str, *, model: ModelRef = MODEL) -> MonitorConfig:
    return MonitorConfig(
        stream=stream,
        model=model,
        stations=list(STATIONS),
        features=["pm25_lag_0h"],
        nonnegative_features=["pm25_lag_0h"],
    )


def make_bundle(
    case: str, seed: int, *, reference: bool = False, model: ModelRef = MODEL
) -> Bundle:
    rng = np.random.default_rng(seed)
    bundle = Bundle()
    hours = range(-4, 0) if reference else range(-2, 15)
    for hour in hours:
        start = (REFERENCE_END if reference else START) + hour * HOUR
        fault = case if not reference and ONSET <= start < UNTIL else "stable"
        for station in STATIONS:
            if fault != "freshness" or station != "station-b":
                obs_time = start + timedelta(minutes=45)
                bundle.observations.append(
                    ObservationEvent(
                        event_id=f"{station}-{start.isoformat()}",
                        source="controlled-monitoring",
                        entity_id=station,
                        event_time=obs_time,
                        ingested_at=obs_time + timedelta(seconds=10),
                        measurements={"pm25": 50.0},
                    )
                )
            for i in range(20):
                issued = start + timedelta(minutes=3 * i, seconds=10)
                grade = (i * 7) % 20
                fixed = 42 + 3 * grade + float(rng.normal(0, 0.65))
                forecast = fixed + (65 if fault == "prediction" else 0)
                feature = (
                    None
                    if fault == "missing" and i % 3 == 0
                    else fixed
                    + (45 if fault == "feature" else 2 if fault == "small-shift-control" else 0)
                )
                invalid = i in {1, 7, 13}
                prediction = Prediction(
                    prediction_id=f"{station}-{issued.isoformat()}",
                    entity_id=station,
                    target="pm25",
                    issued_at=issued,
                    target_at=issued + HOUR,
                    model=model,
                    value=-1.0 if fault == "quality" and invalid else forecast,
                )
                payload = Telemetry(
                    prediction=prediction,
                    features={"pm25_lag_0h": feature},
                    latency_ms=250.0 if fault == "latency" else 14 + grade / 10,
                ).model_dump(mode="json")
                if fault == "schema" and invalid:
                    payload["features"]["pm25_lag_0h"] = "corrupt"
                bundle.predictions.append(
                    Receipt(received_at=issued + timedelta(seconds=1), payload=payload)
                )

                delta = (
                    18
                    if fault == "performance"
                    else 7
                    if fault == "station" and station == "station-a"
                    else 0
                )
                actual = forecast + (5 + delta) * (-1 if i % 2 else 1)
                delay_hours = 12 if fault == "labels" else 0
                bundle.labels.append(
                    Label(
                        station=station,
                        target_at=prediction.target_at,
                        available_at=prediction.target_at
                        + timedelta(minutes=40, hours=delay_hours),
                        pm25=actual,
                    )
                )
    if case == "concept" and not reference:
        permute_targets(bundle.labels)
    return bundle


def permute_targets(labels: list[Label]) -> None:
    """Change the feature–label relationship while preserving each station-hour marginal."""
    slices = defaultdict(list)
    for index, label in enumerate(labels):
        issued = label.target_at - HOUR
        if ONSET <= issued < UNTIL:
            hour = issued.replace(minute=0, second=0, microsecond=0)
            slices[label.station, hour].append(index)
    for indices in slices.values():
        values = [labels[index].pm25 for index in reversed(indices)]
        for index, value in zip(indices, values, strict=True):
            labels[index] = labels[index].model_copy(update={"pm25": value})


def benchmark(seeds: int = 3) -> dict:
    totals = Counter()
    runs = []
    all_delays = []
    with TemporaryDirectory(prefix="aerosentinel-monitor-benchmark-") as directory:
        with database(Path(directory) / "benchmark.sqlite") as db:
            for seed in range(seeds):
                reference = make_bundle("stable", 300 + seed, reference=True)
                for case, expected in CASES.items():
                    config = configuration(f"{case}-{seed}")
                    current = make_bundle(case, 100 + seed)
                    for hour in range(1, 16):
                        run(
                            db,
                            config,
                            reference,
                            current,
                            REFERENCE_END,
                            START + hour * HOUR,
                            include_evidently=False,
                        )
                    records = history(db, config.stream)["incidents"]
                    unmatched = set(expected)
                    delays = []
                    false = []
                    for incident in records:
                        key = (incident["rule"], incident["scope"])
                        opened = datetime.fromisoformat(incident["opened_at"])
                        match_limit = (
                            UNTIL
                            + timedelta(
                                minutes=(
                                    config.label_lag_minutes
                                    if key[0]
                                    in {
                                        "performance",
                                        "station_performance",
                                        "label_coverage",
                                    }
                                    else 0
                                )
                            )
                            + HOUR
                        )
                        if key in unmatched and ONSET <= opened <= match_limit:
                            unmatched.remove(key)
                            delays.append((opened - ONSET).total_seconds() / 60)
                        else:
                            false.append(
                                {"rule": key[0], "scope": key[1], "opened_at": opened.isoformat()}
                            )
                    totals.update(tp=len(delays), fp=len(false), fn=len(unmatched), windows=15)
                    if not expected:
                        totals.update(
                            control_false=len(false),
                            control_windows=15,
                            control_alarm_windows=len({entry["opened_at"] for entry in false}),
                        )
                    all_delays.extend(delays)
                    runs.append(
                        {
                            "scenario": case,
                            "seed": seed,
                            "expected": sorted(expected),
                            "tp": len(delays),
                            "fp": len(false),
                            "fn": len(unmatched),
                            "delays_minutes": delays,
                            "false_alarms": false,
                            "missed": sorted(unmatched),
                        }
                    )
    tp, fp, fn = (totals[key] for key in ("tp", "fp", "fn"))
    return dict(totals) | {
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "control_false_alarm_window_rate": totals["control_alarm_windows"]
        / totals["control_windows"],
        "median_delay_minutes": median(all_delays) if all_delays else None,
        "min_delay_minutes": min(all_delays, default=None),
        "max_delay_minutes": max(all_delays, default=None),
        "runs": runs,
    }
