import argparse
import getpass
import json
import os
import pwd
import sys
from pathlib import Path

from aerosentinel.config import Settings
from aerosentinel.governance import RecoveryError
from aerosentinel.governance.contracts import Action, Policy, Target
from aerosentinel.investigation.contracts import IncidentReport


def add_commands(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", type=Path, help="Layer 5 incident SQLite database.")
    commands = parser.add_subparsers(dest="recovery_command", required=True)
    init = commands.add_parser("init", help="Pin the initial deployment and release policy.")
    init.add_argument("policy", type=Path)
    init.add_argument("--trusted-legacy-digest")
    request = commands.add_parser("request", help="Create a deterministic recovery request.")
    request.add_argument("incident")
    request.add_argument("action", type=Action, choices=Action)
    request.add_argument("--payload", type=Path)
    request.add_argument("--advice", type=Path)
    for action, help_text in (
        ("approve", "Approve a high-risk request from a local terminal."),
        ("execute", "Execute an eligible recovery request once."),
        ("status", "Read a recovery request and its audit events."),
        ("abandon", "Close an interrupted request after checking its worker."),
    ):
        commands.add_parser(action, help=help_text).add_argument("request_id")
    commands.add_parser("active", help="Read the authoritative deployment pointer.")
    commands.add_parser("load-active", help="Load and smoke-test the active model by version.")
    commands.add_parser("reconcile", help="Synchronize the MLflow champion alias.")
    commands.add_parser(
        "artifact-digest", help="Inspect the full-package checksum without loading the model."
    ).add_argument("version", type=int)


def _confirm(prompt: str, phrase: str) -> str:
    if not sys.stdin.isatty():
        raise RecoveryError("This operation requires a local interactive terminal.")
    try:
        answer = getpass.getpass(f"{prompt}\nType {phrase} to continue: ")
    except EOFError as exc:
        raise RecoveryError("Operator confirmation ended before submission.") from exc
    if answer != phrase:
        raise RecoveryError("Operator confirmation did not match.")
    return pwd.getpwuid(os.getuid()).pw_name


def run_command(args: argparse.Namespace, settings: Settings) -> dict:
    from aerosentinel.governance.backend import RegistryBackend
    from aerosentinel.governance.engine import Engine
    from aerosentinel.governance.policy import incident_at
    from aerosentinel.lifecycle.tracking import Lifecycle

    service = Lifecycle(settings)
    backend = RegistryBackend(service)
    database = args.database or settings.workspace_dir / "monitoring" / "history.sqlite"
    engine = Engine(
        service.uri, service.model, backend, lambda incident: incident_at(database, incident)
    )
    command = args.recovery_command
    if command == "init":
        policy = Policy.model_validate_json(args.policy.read_bytes())
        operator = _confirm(f"Initialize governance for {service.model}.", f"INIT {service.model}")
        result = engine.initialize(policy, args.trusted_legacy_digest, operator)
    elif command == "request":
        payload = json.loads(args.payload.read_bytes()) if args.payload else {}
        if not isinstance(payload, dict):
            raise RecoveryError("Recovery payload must be a JSON object.")
        advice = (
            IncidentReport.model_validate_json(args.advice.read_bytes()) if args.advice else None
        )
        result = engine.request(args.incident, args.action, payload, advice)
    elif command in {"approve", "abandon"}:
        status = engine.status(args.request_id)
        summary = {key: status[key] for key in ("model", "incident", "action", "state", "payload")}
        operator = _confirm(
            json.dumps(summary, sort_keys=True), f"{command.upper()} {args.request_id}"
        )
        result = getattr(engine, command)(args.request_id, operator)
    elif command in {"status", "execute"}:
        result = getattr(engine, command)(args.request_id)
    elif command == "artifact-digest":
        result = {"version": args.version, "package_sha256": backend.artifact_digest(args.version)}
    elif command == "reconcile":
        result = engine.reconcile()
    else:
        result = engine.active()
        if command == "load-active":
            backend.verify(Target.model_validate(result["active"]))
            result["smoke"] = "passed"
    return json.loads(json.dumps(result, default=str))
