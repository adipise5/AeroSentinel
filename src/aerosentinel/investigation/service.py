import contextlib
import os
import resource
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil

from aerosentinel.investigation import InvestigationError
from aerosentinel.investigation.contracts import (
    ACTION_FOR,
    Cause,
    EvidenceReference,
    IncidentReport,
    Missing,
    Proposal,
)
from aerosentinel.investigation.mcp_client import Broker
from aerosentinel.investigation.ollama import MODEL, NativeOllama, validate_proposal
from aerosentinel.observability import INVESTIGATION_DURATION, operation

ANCHOR = "get_incident_evidence"


@contextmanager
def measure_peak():
    process = psutil.Process()
    stop = threading.Event()
    sample = [0]

    def poll():
        can_list_children = True
        while not stop.is_set():
            total = 0
            processes = [process]
            if can_list_children:
                try:
                    processes.extend(process.children(recursive=True))
                except (OSError, psutil.Error):
                    can_list_children = False
            for child in processes:
                try:
                    total += child.memory_info().rss
                except (OSError, psutil.Error):
                    pass
            sample[0] = max(sample[0], total)
            stop.wait(0.04)

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    try:
        yield sample
    finally:
        stop.set()
        thread.join(timeout=1)


def rules(broker) -> Proposal | None:
    primary = next(
        (fact for fact in broker.facts.values() if fact.primary and fact.status == "breach"), None
    )
    if primary is None:
        return None
    return Proposal(
        suspected_cause=primary.cause,
        evidence_refs=[primary.ref],
        confidence="moderate",
        recommended_action=ACTION_FOR[primary.cause],
        missing_evidence=[],
    )


def publish(incident: str, broker, proposal: Proposal | None, *, failed: bool) -> IncidentReport:
    context = broker.context if broker else None
    if proposal is None:
        proposal = Proposal(
            suspected_cause=Cause.UNKNOWN,
            evidence_refs=[],
            confidence="low",
            recommended_action=ACTION_FOR[Cause.UNKNOWN],
            missing_evidence=[],
        )
    missing = set(context.missing if context else [Missing.PRIMARY])
    if failed:
        missing.add(Missing.SERVICE)
    if not proposal.evidence_refs:
        missing.add(Missing.PRIMARY)
    refs = [
        EvidenceReference(
            snapshot=context.snapshot,
            fact=ref,
            rule=broker.facts[ref].rule,
            scope=broker.facts[ref].scope,
        )
        for ref in dict.fromkeys(proposal.evidence_refs)
    ]
    affected_stations = {context.station} if context and context.station else set()
    affected_stations.update(
        item.scope
        for item in refs
        if item.rule in {"station_performance", "freshness"} and item.scope != "global"
    )
    return IncidentReport(
        incident_id=incident,
        suspected_cause=proposal.suspected_cause,
        evidence_refs=refs,
        affected_models=[context.model] if context else [],
        affected_stations=sorted(affected_stations),
        confidence="low" if proposal.confidence == "low" or not refs else "moderate",
        recommended_action=proposal.recommended_action,
        missing_evidence=sorted(missing),
    )


@operation("investigation")
def investigate(
    database: Path,
    incident: str,
    strategy: str,
    endpoint: str,
    *,
    model: str = MODEL,
    metadata: Path | None = None,
    history: Path | None = None,
) -> dict:
    broker = ollama = flow = proposal = None
    failed = None
    resident = None
    started = time.perf_counter()
    cpu_start = time.process_time()
    child_start = resource.getrusage(resource.RUSAGE_CHILDREN)
    with measure_peak() as peak:
        try:
            with ExitStack() as stack:
                broker = Broker(stack, database, incident, metadata=metadata, history=history)
                broker.fetch(ANCHOR, {"incident_id": incident}, {ANCHOR})
                if strategy == "rules":
                    proposal = rules(broker)
                else:
                    scratch = stack.enter_context(TemporaryDirectory(prefix="aerosentinel-crew-"))
                    prior_storage = os.environ.get("CREWAI_STORAGE_DIR")
                    if prior_storage is None:
                        stack.callback(os.environ.pop, "CREWAI_STORAGE_DIR", None)
                    else:
                        stack.callback(os.environ.__setitem__, "CREWAI_STORAGE_DIR", prior_storage)
                    os.environ["CREWAI_STORAGE_DIR"] = scratch
                    from aerosentinel.investigation.crew import InvestigationFlow

                    ollama = NativeOllama(endpoint, model)
                    flow = InvestigationFlow(ollama, broker, strategy)
                    with contextlib.redirect_stdout(sys.stderr):
                        proposal = flow.kickoff()
                    if proposal is not None and not validate_proposal(
                        proposal, broker.facts, anchor=True
                    ):
                        flow.unsupported += 1
                        proposal = None
                    try:
                        resident = next(
                            (
                                item.get("size_vram")
                                for item in ollama.request("ps")["models"]
                                if item["name"] == model
                            ),
                            None,
                        )
                    except (OSError, InvestigationError, KeyError, ValueError):
                        pass
        except Exception as exc:
            failed = type(exc).__name__
            proposal = None

        report = publish(incident, broker, proposal, failed=bool(failed))
    child_end = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (
        time.process_time()
        - cpu_start
        + (child_end.ru_utime - child_start.ru_utime + child_end.ru_stime - child_start.ru_stime)
    )
    elapsed = time.perf_counter() - started
    label = strategy if strategy in {"rules", "single", "multi"} else "other"
    INVESTIGATION_DURATION.labels(label, "failed" if failed else "completed").observe(elapsed)
    return {
        "strategy": strategy,
        "report": report.model_dump(mode="json"),
        "error_type": failed,
        "latency_seconds": round(elapsed, 4),
        "mcp_calls": broker.calls if broker else 0,
        "rejected_tool_requests": broker.rejected if broker else 0,
        "unsupported_claims": flow.unsupported if flow else 0,
        "invalid_outputs": ollama.invalid_outputs if ollama else 0,
        "ollama_requests": ollama.requests if ollama else 0,
        "output_tokens": ollama.tokens if ollama else 0,
        "client_peak_rss_bytes": peak[0],
        "client_cpu_seconds": round(cpu, 4),
        "ollama_model_resident_bytes": resident,
    }


def probe(database: Path, incident: str, endpoint: str, model: str) -> dict:
    with ExitStack() as stack:
        broker = Broker(stack, database, incident)
        ollama = NativeOllama(endpoint, model)
        allowed = {ANCHOR}
        ollama.plan(
            f"Call the named read-only evidence tool {ANCHOR} exactly once.", broker, allowed
        )
        if broker.calls != 1 or broker.context is None:
            raise InvestigationError("Ollama did not execute the requested native MCP tool.")
        proposal = ollama.propose(
            "Verify structured diagnosis.", broker, allowed, [], anchor=True, explore=False
        )
        if (
            not validate_proposal(proposal, broker.facts, anchor=True)
            or proposal.suspected_cause == Cause.UNKNOWN
        ):
            raise InvestigationError(
                "Ollama structured response was not supported by MCP evidence."
            )
        loaded = next(item for item in ollama.request("ps")["models"] if item["name"] == model)
        return {
            "model": model,
            "digest": loaded["digest"],
            "quantization": loaded["details"]["quantization_level"],
            "model_resident_bytes": loaded["size_vram"],
            "context_length": loaded["context_length"],
            "native_tool_call": "passed",
            "structured_output": "passed",
            "cause": proposal.suspected_cause,
            "mcp_calls": broker.calls,
        }
