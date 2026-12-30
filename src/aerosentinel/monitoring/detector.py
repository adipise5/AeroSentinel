import json
from collections import Counter
from datetime import datetime, timedelta

import numpy as np
from pydantic import ValidationError

from aerosentinel.contracts import IncidentKind
from aerosentinel.monitoring.contracts import Bundle, MonitorConfig, Signal, Telemetry
from aerosentinel.monitoring.statistics import distribution

QUALITY = IncidentKind.DATA_QUALITY_FAILURE
INFRA = IncidentKind.INFRASTRUCTURE_FAILURE
PERFORMANCE = IncidentKind.PERFORMANCE_DEGRADATION


def signal(
    rule: str,
    kind: IncidentKind,
    breached: bool | None,
    evidence: dict,
    *,
    scope: str = "global",
    severity: str = "warning",
) -> Signal:
    return Signal(
        rule=rule,
        kind=kind,
        scope=scope,
        severity=severity,
        evidence=evidence,
        status="unknown" if breached is None else "breach" if breached else "healthy",
    )


def window(bundle: Bundle, start: datetime, end: datetime, config: MonitorConfig):
    counts = Counter()
    points = {}
    for receipt in sorted(bundle.predictions, key=lambda row: row.received_at):
        if not start <= receipt.received_at < end:
            continue
        counts["receipts"] += 1
        try:
            point = Telemetry.model_validate_json(
                json.dumps(receipt.payload, allow_nan=False),
                strict=True,
            )
        except (ValidationError, ValueError, TypeError):
            counts["schema_errors"] += 1
            continue
        p = point.prediction
        if (
            p.model != config.model
            or p.entity_id not in config.stations
            or p.target != "pm25"
            or p.target_at - p.issued_at != timedelta(minutes=config.horizon_minutes)
            or not set(config.features) <= point.features.keys()
        ):
            counts["schema_errors"] += 1
            continue
        if (
            p.issued_at > receipt.received_at
            or p.value < 0
            or any(
                point.features[name] is not None and point.features[name] < 0
                for name in config.nonnegative_features
            )
        ):
            counts["invalid"] += 1
            continue
        if p.prediction_id in points:
            counts["duplicates"] += 1
            if points[p.prediction_id] != point:
                counts["invalid"] += 1
            continue
        points[p.prediction_id] = point
    return list(points.values()), counts


def errors(points: list[Telemetry], bundle: Bundle, cutoff: datetime) -> dict:
    labels = {}
    for label in sorted(bundle.labels, key=lambda row: (row.available_at, row.pm25)):
        if label.available_at < cutoff:
            labels.setdefault((label.station, label.target_at), label.pm25)
    residuals = [
        labels[key] - point.prediction.value
        for point in points
        if (key := (point.prediction.entity_id, point.prediction.target_at)) in labels
    ]
    return {
        "eligible": len(points),
        "matched": len(residuals),
        "coverage": len(residuals) / len(points) if points else 0.0,
        "mae": float(np.mean(np.abs(residuals))) if residuals else None,
        "rmse": float(np.sqrt(np.mean(np.square(residuals)))) if residuals else None,
    }


def detect(
    reference: Bundle,
    current: Bundle,
    reference_end: datetime,
    end: datetime,
    config: MonitorConfig,
) -> tuple[list[Signal], list[Telemetry], list[Telemetry]]:
    width = timedelta(minutes=config.window_minutes)
    lag = timedelta(minutes=config.label_lag_minutes)
    previous, _ = window(reference, reference_end - width, reference_end, config)
    active, counts = window(current, end - width, end, config)
    signals = []
    for rule, count, limit in (
        ("schema", counts["schema_errors"], config.max_schema_rate),
        ("data_quality", counts["invalid"], config.max_invalid_rate),
    ):
        rate = count / counts["receipts"] if counts["receipts"] else None
        signals.append(
            signal(
                rule,
                QUALITY,
                None if rate is None else rate > limit,
                {"count": count, "rate": rate, "limit": limit, **counts},
            )
        )

    for name in config.features:
        ref, live = ([p.features[name] for p in rows] for rows in (previous, active))
        missing = sum(value is None for value in live) / len(live) if live else None
        signals.append(
            signal(
                "missing",
                QUALITY,
                None if missing is None else missing > config.max_missing_rate,
                {"rate": missing, "n": len(live), "limit": config.max_missing_rate},
                scope=name,
            )
        )
        stats = distribution(ref, live, config, len(config.features))
        signals.append(
            signal("feature_drift", IncidentKind.FEATURE_DRIFT, stats["breach"], stats, scope=name)
        )
    stats = distribution(
        [p.prediction.value for p in previous], [p.prediction.value for p in active], config, 1
    )
    signals.append(
        signal("prediction_drift", IncidentKind.PREDICTION_DRIFT, stats["breach"], stats)
    )

    timings = [point.latency_ms for point in active if point.latency_ms is not None]
    p95 = float(np.percentile(timings, 95)) if len(timings) >= config.min_samples else None
    signals.append(
        signal(
            "latency",
            INFRA,
            None if p95 is None else p95 > config.max_p95_latency_ms,
            {"p95_ms": p95, "n": len(timings), "limit_ms": config.max_p95_latency_ms},
        )
    )

    latest = {}
    for obs in current.observations:
        if obs.event_time <= obs.ingested_at < end:
            latest[obs.entity_id] = max(latest.get(obs.entity_id, obs.event_time), obs.event_time)
    for station in config.stations:
        at = latest.get(station)
        age = (end - at).total_seconds() / 60 if at else None
        signals.append(
            signal(
                "freshness",
                INFRA,
                age is None or age > config.max_freshness_minutes,
                {"age_minutes": age, "limit_minutes": config.max_freshness_minutes},
                scope=station,
                severity="critical",
            )
        )

    ref_mature, _ = window(reference, reference_end - lag - width, reference_end - lag, config)
    live_mature, _ = window(current, end - lag - width, end - lag, config)
    for scope in ("global", *config.stations):
        ref, live = (
            errors(
                [p for p in rows if scope == "global" or p.prediction.entity_id == scope],
                bundle,
                cutoff,
            )
            for rows, bundle, cutoff in (
                (ref_mature, reference, reference_end),
                (live_mature, current, end),
            )
        )
        ready = all(
            s["matched"] >= config.min_samples and s["coverage"] >= config.min_label_coverage
            for s in (ref, live)
        )
        evidence = {
            "reference": ref,
            "current": live,
            "min_samples": config.min_samples,
            "min_coverage": config.min_label_coverage,
            "label_lag_minutes": config.label_lag_minutes,
        }
        signals.append(
            signal(
                "label_coverage",
                IncidentKind.INSUFFICIENT_EVIDENCE,
                not ready,
                evidence,
                scope=scope,
            )
        )
        threshold = (
            max(ref["mae"] * config.mae_ratio, ref["mae"] + config.mae_increase) if ready else None
        )
        signals.append(
            signal(
                "performance" if scope == "global" else "station_performance",
                PERFORMANCE,
                live["mae"] > threshold if ready else None,
                evidence | {"mae_threshold": threshold},
                scope=scope,
                severity="critical",
            )
        )
    return signals, previous, active
