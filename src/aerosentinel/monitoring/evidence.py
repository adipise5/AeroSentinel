import json
from datetime import datetime

from aerosentinel.lake.storage import sha256
from aerosentinel.monitoring.contracts import Bundle, MonitorConfig, Telemetry


def encode(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value: dict) -> str:
    return sha256(encode(value).encode())


def bundle_fingerprint(bundle: Bundle) -> str:
    # Preserve invalid numeric tokens in raw receipt identity. Validation counts them separately.
    raw = json.dumps(bundle.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode())


def available(bundle: Bundle, cutoff: datetime) -> Bundle:
    return Bundle(
        predictions=[receipt for receipt in bundle.predictions if receipt.received_at < cutoff],
        labels=[label for label in bundle.labels if label.available_at < cutoff],
        observations=[event for event in bundle.observations if event.ingested_at < cutoff],
    )


def evidently_drift(
    reference: list[Telemetry],
    active: list[Telemetry],
    config: MonitorConfig,
) -> dict:
    """Emit optional secondary evidence. The incident engine never reads its verdicts."""
    import os

    import pandas as pd

    os.environ.setdefault("DO_NOT_TRACK", "1")
    from evidently import DataDefinition, Dataset, Report
    from evidently.metrics import ValueDrift

    frames = [
        pd.DataFrame(
            [
                {"prediction": point.prediction.value}
                | {f"feature:{name}": point.features[name] for name in config.features}
                for point in points
            ],
            columns=["prediction", *(f"feature:{name}" for name in config.features)],
            dtype=float,
        )
        for points in (reference, active)
    ]
    columns = [
        name
        for name in frames[0]
        if min(frame[name].notna().sum() for frame in frames) >= config.min_samples
    ]
    if not columns:
        return {"status": "insufficient", "columns": []}

    definition = DataDefinition(numerical_columns=columns)
    old, new = [Dataset.from_pandas(frame[columns], data_definition=definition) for frame in frames]
    report = Report([ValueDrift(column=name, method="wasserstein") for name in columns])
    snapshot = report.run(current_data=new, reference_data=old)
    return {
        "status": "ok",
        "columns": columns,
        "report": json.loads(snapshot.json(), parse_constant=lambda _: None),
    }
