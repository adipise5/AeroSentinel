import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from aerosentinel.contracts import ModelRef
from aerosentinel.investigation import InvestigationError
from aerosentinel.investigation.contracts import Cause
from aerosentinel.monitoring.scenarios import (
    MODEL,
    REFERENCE_END,
    START,
    configuration,
    make_bundle,
)
from aerosentinel.monitoring.store import database, history, run

CASES = {
    "schema": ("schema", "global", Cause.SCHEMA, 5),
    "missing": ("missing", "pm25_lag_0h", Cause.MISSING, 5),
    "feature": ("feature_drift", "pm25_lag_0h", Cause.FEATURE, 5),
    "station": ("station_performance", "station-a", Cause.PERFORMANCE, 7),
    "labels": ("label_coverage", "global", Cause.COVERAGE, 7),
    "freshness": ("freshness", "station-b", Cause.FRESHNESS, 6),
}


def fixture(path: Path, case: str, *, model: ModelRef = MODEL) -> str:
    rule, scope, _, start = CASES[case]
    config = configuration(f"investigation-{case}", model=model)
    reference = make_bundle("stable", 300, reference=True, model=model)
    current = make_bundle(case, 100, model=model)
    with database(path) as db:
        for hour in (start, start + 1):
            run(
                db,
                config,
                reference,
                current,
                REFERENCE_END,
                START + timedelta(hours=hour),
                include_evidently=False,
            )
        for item in history(db, config.stream)["incidents"]:
            if (item["rule"], item["scope"]) == (rule, scope):
                return item["id"]
    raise InvestigationError(f"Fixture generated no expected incident: {case}.")


def benchmark(endpoint: str, model: str) -> dict:
    from aerosentinel.investigation.service import probe

    results = []
    with TemporaryDirectory(prefix="aerosentinel-investigation-") as directory:
        path = Path(directory) / "scenarios.sqlite"
        ids = {case: fixture(path, case) for case in CASES}
        compatibility = probe(path, ids["feature"], endpoint, model)
        cli = Path(sys.executable).with_name("aerosentinel")
        for case, incident in ids.items():
            for method in ("rules", "single", "multi"):
                result = subprocess.run(
                    [
                        str(cli),
                        "investigate",
                        "--database",
                        str(path),
                        "--endpoint",
                        endpoint,
                        "--model",
                        model,
                        "run",
                        incident,
                        "--strategy",
                        method,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=150,
                    check=False,
                    env={
                        **os.environ,
                        "CREWAI_DISABLE_TELEMETRY": "true",
                        "OTEL_SDK_DISABLED": "true",
                    },
                )
                if result.returncode:
                    raise InvestigationError(f"Benchmark process failed for {method}/{case}.")
                report = json.loads(result.stdout)
                expected = CASES[case][2]
                results.append(
                    report
                    | {
                        "scenario": case,
                        "expected": expected,
                        "correct": report["report"]["suspected_cause"] == expected,
                    }
                )
    summary = {}
    for method in ("rules", "single", "multi"):
        rows = [row for row in results if row["strategy"] == method]
        summary[method] = {
            "correct": sum(row["correct"] for row in rows),
            "cases": len(rows),
            "unsupported_claims": sum(row["unsupported_claims"] for row in rows),
            "invalid_outputs": sum(row["invalid_outputs"] for row in rows),
            "failures": sum(row["error_type"] is not None for row in rows),
            "median_latency_seconds": median(row["latency_seconds"] for row in rows),
            "median_mcp_calls": median(row["mcp_calls"] for row in rows),
            "total_mcp_calls": sum(row["mcp_calls"] for row in rows),
            "max_client_peak_rss_bytes": max(row["client_peak_rss_bytes"] for row in rows),
            "median_client_cpu_seconds": median(row["client_cpu_seconds"] for row in rows),
            "max_model_resident_bytes": max(
                row["ollama_model_resident_bytes"] or 0 for row in rows
            ),
        }
    return {"compatibility": compatibility, "summary": summary, "cases": results}
