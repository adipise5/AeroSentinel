"""Read recorded monitor evidence at scrape time, including short-lived CLI runs."""

import sqlite3

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

from aerosentinel.api.services import Services
from aerosentinel.lake.storage import LakeError


class MonitorMetrics:
    def __init__(self, data: Services):
        self.data = data

    def collect(self):
        available = GaugeMetricFamily(
            "aerosentinel_monitor_available",
            "Monitoring history readable, 1 or 0.",
        )
        incidents = CounterMetricFamily(
            "aerosentinel_monitor_incidents",
            "Incidents opened in the operational store.",
            labels=["severity"],
        )
        errors = GaugeMetricFamily(
            "aerosentinel_monitor_pm25_error",
            "PM2.5 error in the latest matching monitor window.",
            labels=["statistic"],
        )
        invalid = GaugeMetricFamily(
            "aerosentinel_monitor_validation_failures",
            "Failures in the latest monitor window.",
            labels=["rule"],
        )
        sample = GaugeMetricFamily(
            "aerosentinel_monitor_window_end_timestamp_seconds",
            "Latest sampled window end UTC.",
        )
        try:
            with self.data.monitoring() as db:
                if db is None:
                    available.add_metric([], 0)
                    yield available
                    return
                for row in db.execute("SELECT severity,count(*) FROM incidents GROUP BY severity"):
                    if row[0] in {"warning", "critical"}:
                        incidents.add_metric([row[0]], row[1])
                # Different registered versions may share a local history file.
                for row in db.execute(
                    "SELECT evidence_id FROM windows ORDER BY end_at DESC,stream DESC LIMIT 32"
                ):
                    evidence = self.data.evidence(db, row[0])
                    if evidence.config.model.name != self.data.model:
                        continue
                    sample.add_metric([], evidence.window_end.timestamp())
                    for signal in evidence.signals:
                        if signal.scope != "global":
                            continue
                        if signal.rule in {"schema", "data_quality"}:
                            count = signal.evidence.get("count")
                            if isinstance(count, int):
                                invalid.add_metric([signal.rule], count)
                        if signal.rule == "performance":
                            current = signal.evidence["current"]
                            for statistic in ("mae", "rmse"):
                                if current[statistic] is not None:
                                    errors.add_metric([statistic], current[statistic])
                    break
        except (OSError, sqlite3.Error, LakeError, ValueError):
            available.add_metric([], 0)
            yield available
            return
        available.add_metric([], 1)
        yield available
        yield incidents
        yield errors
        yield invalid
        yield sample
