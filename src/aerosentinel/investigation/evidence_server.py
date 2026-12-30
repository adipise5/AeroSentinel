import argparse
import json
import math
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from aerosentinel.contracts import ModelRef
from aerosentinel.forecast.data import ML_FEATURES
from aerosentinel.investigation import InvestigationError
from aerosentinel.investigation.contracts import (
    RULE_CAUSE,
    TOOL_RULES,
    Cause,
    Context,
    Fact,
    Missing,
    ToolEvidence,
)
from aerosentinel.lifecycle.contracts import RegisteredForecast
from aerosentinel.monitoring.store import read_evidence

TOKEN = re.compile(r"[a-zA-Z0-9_.:-]{1,100}")
SUPPLEMENT = {
    "get_feature_analysis": Missing.ATTRIBUTION,
    "get_training_history": Missing.HISTORY,
    "get_model_metadata": Missing.MODEL,
}


def _number(value):
    return float(value) if type(value) in (float, int) and math.isfinite(value) else None


def measure(signal: dict) -> tuple:
    rule = signal["rule"]
    stats = signal.get("evidence", {})
    keys = {
        "schema": ("rate", "limit"),
        "data_quality": ("rate", "limit"),
        "missing": ("rate", "limit"),
        "feature_drift": ("wasserstein_iqr", "wasserstein_threshold"),
        "prediction_drift": ("wasserstein_iqr", "wasserstein_threshold"),
        "latency": ("p95_ms", "limit_ms"),
        "freshness": ("age_minutes", "limit_minutes"),
    }
    if rule in keys:
        return tuple(_number(stats.get(key)) for key in keys[rule])
    if rule == "label_coverage":
        return _number(stats.get("current", {}).get("coverage")), _number(stats.get("min_coverage"))
    return _number(stats.get("current", {}).get("mae")), _number(stats.get("mae_threshold"))


def _read_json(path: Path | None):
    if path is None or not path.is_file() or path.stat().st_size > 2_000_000:
        return {}
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def supplements(metadata: dict, selection: dict, model: ModelRef) -> dict[str, list[Fact]]:
    try:
        registered = RegisteredForecast.model_validate(
            metadata.get("result", metadata.get("champion", metadata.get("challenger", metadata)))
        )
    except ValidationError:
        return {}
    if registered.metadata.model != model:
        return {}

    def contextual(ref: str, rule: str, value, scope: str = "global") -> Fact:
        return Fact(
            ref=ref,
            rule=rule,
            scope=scope,
            status="context",
            cause=Cause.UNKNOWN,
            value=_number(value),
        )

    extra = {
        "get_model_metadata": [
            contextual("x1", "registered_validation_mae", registered.metadata.metrics.get("mae")),
            contextual("x8", "registered_horizon_hours", registered.horizon_hours),
            contextual("x9", "registered_validation_rmse", registered.metadata.metrics.get("rmse")),
        ]
    }
    if selection.get("snapshot") != registered.metadata.dataset_version or (
        selection.get("selected") != registered.algorithm
    ):
        return extra

    history = _mapping(_mapping(selection.get("models")).get(registered.algorithm))
    validation = _mapping(history.get("validation"))
    if _number(validation.get("mae")) is not None:
        extra["get_training_history"] = [
            contextual("x2", "training_validation_mae", validation.get("mae")),
            contextual("x6", "training_validation_rmse", validation.get("rmse")),
            contextual(
                "x7", "training_refit_rows", _mapping(selection.get("eligibility")).get("refit")
            ),
        ]
    importance = _mapping(_mapping(history.get("shap_validation")).get("mean_abs_shap"))
    values = sorted(
        (
            (name, _number(importance[name]))
            for name in ML_FEATURES
            if name in importance and _number(importance[name]) is not None
        ),
        key=lambda pair: (-pair[1], pair[0]),
    )
    if values:
        extra["get_feature_analysis"] = [
            contextual(f"x{index}", "mean_abs_shap", amount, name)
            for index, (name, amount) in enumerate(values[:3], start=3)
        ]
    return extra


class EvidenceSource:
    def __init__(self, path: Path, incident_id: str, metadata: Path | None, history: Path | None):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            row = db.execute(
                """
                SELECT i.rule,i.scope,t.evidence_id FROM incidents i
                JOIN transitions t ON t.incident_id=i.id AND t.state='open' WHERE i.id=?
                """,
                (incident_id,),
            ).fetchone()
            if not row:
                raise InvestigationError("Incident has no opening evidence.")
            rule, scope, snapshot = row
            evidence = read_evidence(db, snapshot)

        config = evidence["config"]
        model = ModelRef.model_validate(config["model"])
        stations = set(config["stations"])
        safe_scopes = stations | set(config["features"]) | {"global"}
        self.facts = []
        signals = evidence["signals"][:96]
        if not any((item.get("rule"), item.get("scope")) == (rule, scope) for item in signals):
            signals += [
                item
                for item in evidence["signals"][96:]
                if (item.get("rule"), item.get("scope")) == (rule, scope)
            ][:1]
        for index, signal in enumerate(signals, start=1):
            name, name_scope = signal.get("rule"), signal.get("scope")
            if (
                name not in RULE_CAUSE
                or name_scope not in safe_scopes
                or not TOKEN.fullmatch(name_scope)
            ):
                continue
            value, limit = measure(signal)
            self.facts.append(
                Fact(
                    ref=f"e{index}",
                    rule=name,
                    scope=name_scope,
                    status=signal["status"],
                    primary=(name, name_scope) == (rule, scope),
                    cause=RULE_CAUSE[name],
                    value=value,
                    limit=limit,
                )
            )

        self.extra = supplements(_read_json(metadata), _read_json(history), model)

        missing = [flag for tool, flag in SUPPLEMENT.items() if tool not in self.extra]
        if any(f.rule == "label_coverage" and f.status == "breach" for f in self.facts):
            missing.append(Missing.LABELS)
        self.context = Context(
            incident_id=incident_id,
            snapshot=snapshot,
            model=model,
            station=scope if scope in stations and TOKEN.fullmatch(scope) else None,
            primary_rule=rule,
            missing=missing,
        )

    def fetch(self, tool: str, incident_id: str) -> ToolEvidence:
        if incident_id != self.context.incident_id:
            raise InvestigationError("MCP session is bound to one incident.")
        if tool == "get_incident_evidence":
            selected = [fact for fact in self.facts if fact.primary]
            unavailable = [] if selected else [Missing.PRIMARY]
        elif tool in self.extra:
            selected, unavailable = self.extra[tool], []
        elif tool in SUPPLEMENT:
            selected, unavailable = [], [SUPPLEMENT[tool]]
        else:
            selected = sorted(
                (fact for fact in self.facts if fact.rule in TOOL_RULES[tool]),
                key=lambda fact: (not fact.primary, fact.status != "breach"),
            )
            unavailable = []
        return ToolEvidence(context=self.context, facts=selected[:12], unavailable=unavailable)


def serve() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    parser.add_argument("incident")
    parser.add_argument("--metadata", type=Path)
    parser.add_argument("--history", type=Path)
    args = parser.parse_args()
    source = EvidenceSource(args.database, args.incident, args.metadata, args.history)
    server = FastMCP("aerosentinel-evidence", log_level="ERROR")

    def for_tool(name):
        def endpoint(incident_id: str) -> ToolEvidence:
            return source.fetch(name, incident_id)

        return endpoint

    for name in TOOL_RULES:
        server.add_tool(
            for_tool(name),
            name=name,
            description=name.replace("_", " "),
            annotations=ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
            ),
        )
    server.run(transport="stdio")


if __name__ == "__main__":
    serve()
