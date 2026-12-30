from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import psycopg2
from psycopg2.extras import Json, RealDictCursor
from pydantic import Field, TypeAdapter

from aerosentinel.governance import RecoveryError
from aerosentinel.governance.contracts import (
    HUMAN_ACTIONS,
    TRANSITIONS,
    Action,
    Challenge,
    Policy,
    State,
    Target,
)
from aerosentinel.governance.policy import digest, permits
from aerosentinel.investigation.contracts import IncidentReport
from aerosentinel.lifecycle.contracts import TrainingConfig
from aerosentinel.observability import operation

DDL = """
CREATE SCHEMA IF NOT EXISTS aerosentinel_recovery;
CREATE TABLE IF NOT EXISTS aerosentinel_recovery.deployments (
    model text PRIMARY KEY, generation integer NOT NULL DEFAULT 0, policy jsonb NOT NULL,
    active jsonb NOT NULL, previous jsonb, synced_generation integer NOT NULL DEFAULT 0,
    alias_error text
);
CREATE TABLE IF NOT EXISTS aerosentinel_recovery.requests (
    id text PRIMARY KEY, model text NOT NULL REFERENCES aerosentinel_recovery.deployments(model),
    incident text NOT NULL, action text NOT NULL, state text NOT NULL, generation integer NOT NULL,
    payload jsonb NOT NULL, evidence jsonb NOT NULL, advice jsonb, approval jsonb, result jsonb,
    started_at timestamptz, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (model, incident, action)
);
CREATE TABLE IF NOT EXISTS aerosentinel_recovery.audit (
    id bigserial PRIMARY KEY, model text NOT NULL, request_id text, event text NOT NULL,
    detail jsonb NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS aerosentinel_recovery.quarantine (
    request_id text PRIMARY KEY REFERENCES aerosentinel_recovery.requests(id),
    model text NOT NULL, from_at timestamptz NOT NULL, until_at timestamptz NOT NULL,
    station text, evidence_sha256 text NOT NULL
);
CREATE TABLE IF NOT EXISTS aerosentinel_recovery.rejected (
    model text NOT NULL, version integer NOT NULL, request_id text NOT NULL,
    PRIMARY KEY(model, version)
);
"""

PositiveVersion = TypeAdapter(Annotated[int, Field(strict=True, gt=0)])


def payload_for(action: Action, raw: dict) -> dict:
    if action == Action.RETRAIN:
        return TrainingConfig.model_validate(raw).model_dump(mode="json")
    if action == Action.EVALUATE:
        return Challenge.model_validate(raw).model_dump(mode="json")
    if action == Action.PROMOTE and set(raw) == {"evaluation_id"}:
        return {"evaluation_id": str(UUID(raw["evaluation_id"]))}
    if action == Action.REJECT and set(raw) == {"candidate"}:
        return {"candidate": PositiveVersion.validate_python(raw["candidate"])}
    if raw or action in {Action.PROMOTE, Action.REJECT}:
        raise RecoveryError(f"Invalid payload for {action}.")
    return {}


class Engine:
    def __init__(self, uri: str, model: str, backend, evidence):
        self.uri = uri
        self.model = model
        self.backend = backend
        self.evidence = evidence

    @contextmanager
    def _cursor(self):
        with (
            closing(psycopg2.connect(self.uri, connect_timeout=5)) as conn,
            conn,
            conn.cursor(cursor_factory=RealDictCursor) as cursor,
        ):
            cursor.execute("SET LOCAL lock_timeout = '10s'")
            yield cursor

    def initialize(self, policy: Policy, trusted_legacy_digest: str | None, operator: str) -> dict:
        with self._cursor() as c:
            c.execute("SELECT pg_advisory_xact_lock(71757116)")
            c.execute(DDL)
            c.execute(
                "SELECT * FROM aerosentinel_recovery.deployments WHERE model=%s", (self.model,)
            )
            existing = c.fetchone()
            if existing:
                if existing["policy"] != policy.model_dump(mode="json"):
                    raise RecoveryError("Release policy is already pinned for this model.")
                return dict(existing)
        target = self.backend.initial(trusted_legacy_digest)
        with self._cursor() as c:
            c.execute(
                """INSERT INTO aerosentinel_recovery.deployments(model,policy,active)
                   VALUES (%s,%s,%s) ON CONFLICT(model) DO NOTHING RETURNING model""",
                (self.model, Json(policy.model_dump(mode="json")), Json(target.model_dump())),
            )
            if c.fetchone():
                self._audit(
                    c, None, "initialized", {"operator": operator, "active": target.model_dump()}
                )
            current = self._deployment(c)
            if current["policy"] != policy.model_dump(mode="json"):
                raise RecoveryError("Release policy is already pinned for this model.")
            return dict(current)

    def _deployment(self, c, *, lock: bool = True) -> dict:
        c.execute(
            "SELECT * FROM aerosentinel_recovery.deployments WHERE model=%s"
            + (" FOR UPDATE" if lock else ""),
            (self.model,),
        )
        row = c.fetchone()
        if not row:
            raise RecoveryError("Initialize governance for this model first.")
        return row

    def _request(self, c, request_id: str) -> dict:
        c.execute(
            "SELECT * FROM aerosentinel_recovery.requests WHERE model=%s AND id=%s",
            (self.model, request_id),
        )
        row = c.fetchone()
        if not row:
            raise RecoveryError("Recovery request not found.")
        return row

    def _audit(self, c, request_id: str | None, event: str, detail: dict) -> None:
        c.execute(
            "INSERT INTO aerosentinel_recovery.audit(model,request_id,event,detail) "
            "VALUES (%s,%s,%s,%s)",
            (self.model, request_id, event, Json(detail)),
        )

    def _transition(self, c, row: dict, state: State, details: dict) -> dict:
        if state not in TRANSITIONS.get(State(row["state"]), set()):
            raise RecoveryError(f"Cannot transition {row['state']} to {state}.")
        result = (
            details
            if state in {State.COMPLETED, State.FAILED, State.REJECTED, State.QUEUED}
            else None
        )
        c.execute(
            """UPDATE aerosentinel_recovery.requests SET state=%s, result=COALESCE(%s,result),
               approval=COALESCE(%s,approval),
               started_at=CASE WHEN %s='running' THEN clock_timestamp() ELSE started_at END
               WHERE id=%s RETURNING *""",
            (
                state,
                Json(result) if result else None,
                Json(details) if state == State.APPROVED else None,
                state,
                row["id"],
            ),
        )
        updated = c.fetchone()
        self._audit(c, row["id"], state, details)
        return updated

    def request(
        self, incident: str, action: Action, raw: dict, advice: IncidentReport | None = None
    ) -> dict:
        payload = payload_for(action, raw)
        with self._cursor() as c:
            deployment = self._deployment(c)
            c.execute(
                """SELECT * FROM aerosentinel_recovery.requests
                   WHERE model=%s AND incident=%s AND action=%s""",
                (self.model, incident, action),
            )
            duplicate = c.fetchone()
            if duplicate:
                if duplicate["payload"] != payload:
                    raise RecoveryError(
                        "This incident already has a different request for that action."
                    )
                return duplicate
            fact = self.evidence(incident)
            permits(action, fact, self.model, deployment["active"]["version"])
            if advice and advice.incident_id != incident:
                raise RecoveryError("Advisory belongs to a different incident.")
            request_id = str(uuid4())
            c.execute(
                """INSERT INTO aerosentinel_recovery.requests
                   (id,model,incident,action,state,generation,payload,evidence,advice)
                   VALUES (%s,%s,%s,%s,'requested',%s,%s,%s,%s) RETURNING *""",
                (
                    request_id,
                    self.model,
                    incident,
                    action,
                    deployment["generation"],
                    Json(payload),
                    Json(fact),
                    Json(advice.model_dump(mode="json")) if advice else None,
                ),
            )
            request = c.fetchone()
            self._audit(
                c, request_id, State.REQUESTED, {"opening_evidence": fact["opening_evidence"]}
            )
            return request

    def approve(self, request_id: str, operator: str) -> dict:
        if not operator.strip():
            raise RecoveryError("Operator identity is required.")
        with self._cursor() as c:
            self._deployment(c)
            row = self._request(c, request_id)
            if Action(row["action"]) not in HUMAN_ACTIONS:
                raise RecoveryError("This action does not require approval.")
            return self._transition(
                c,
                row,
                State.APPROVED,
                {
                    "operator": operator,
                    "payload_sha256": digest(row["payload"]),
                    "generation": row["generation"],
                },
            )

    def active(self) -> dict:
        with self._cursor() as c:
            return dict(self._deployment(c, lock=False))

    def status(self, request_id: str) -> dict:
        with self._cursor() as c:
            row = dict(self._request(c, request_id))
            c.execute(
                "SELECT event,detail,at FROM aerosentinel_recovery.audit "
                "WHERE request_id=%s ORDER BY id",
                (request_id,),
            )
            return row | {"audit": [dict(item) for item in c.fetchall()]}

    def read_requests(
        self, action: Action | None, incident: str | None, limit: int, offset: int
    ) -> list[dict]:
        with self._cursor() as c:
            c.execute(
                """SELECT id,incident,action,state,payload,result,created_at
                   FROM aerosentinel_recovery.requests
                   WHERE model=%s AND (%s IS NULL OR action=%s)
                   AND (%s IS NULL OR incident=%s)
                   ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s""",
                (self.model, action, action, incident, incident, limit, offset),
            )
            return [dict(row) for row in c.fetchall()]

    def rejected_versions(self, limit: int) -> list[dict]:
        with self._cursor() as c:
            c.execute(
                """SELECT version,request_id FROM aerosentinel_recovery.rejected
                   WHERE model=%s ORDER BY version DESC LIMIT %s""",
                (self.model, limit),
            )
            return [dict(row) for row in c.fetchall()]

    def _candidate_rejected(self, c, version: int) -> bool:
        c.execute(
            "SELECT 1 FROM aerosentinel_recovery.rejected WHERE model=%s AND version=%s",
            (self.model, version),
        )
        return c.fetchone() is not None

    def _promotion_target(self, c, row: dict, deployment: dict) -> Target:
        evaluated = self._request(c, row["payload"]["evaluation_id"])
        if (
            evaluated["action"] != Action.EVALUATE
            or evaluated["state"] != State.COMPLETED
            or evaluated["incident"] != row["incident"]
            or evaluated["generation"] != deployment["generation"]
            or not evaluated["result"]["passed"]
        ):
            raise RecoveryError(
                "Promotion requires a current passing shadow evaluation for this incident."
            )
        target = Target.model_validate(evaluated["result"]["candidate"])
        if self._candidate_rejected(c, target.version):
            raise RecoveryError("Candidate was rejected by an operator.")
        return target

    def _claim(self, request_id: str):
        with self._cursor() as c:
            deployment = self._deployment(c)
            row = self._request(c, request_id)
            action = Action(row["action"])
            state = State(row["state"])
            if state in {
                State.RUNNING,
                State.COMPLETED,
                State.FAILED,
                State.REJECTED,
                State.QUEUED,
            }:
                return row, deployment, None, False
            expected = State.APPROVED if action in HUMAN_ACTIONS else State.REQUESTED
            if state != expected:
                raise RecoveryError("An operator must approve this high-risk request.")
            if action in HUMAN_ACTIONS and (
                row["approval"]["payload_sha256"] != digest(row["payload"])
                or row["approval"]["generation"] != row["generation"]
            ):
                raise RecoveryError("Approval does not match the requested payload.")
            if row["generation"] != deployment["generation"] and action in {
                Action.RETRAIN,
                Action.EVALUATE,
                Action.PROMOTE,
                Action.ROLLBACK,
            }:
                return (
                    self._transition(c, row, State.REJECTED, {"reason": "stale_generation"}),
                    deployment,
                    None,
                    False,
                )

            fact = self.evidence(row["incident"])
            if fact["opening_evidence"] != row["evidence"]["opening_evidence"]:
                raise RecoveryError("Opening evidence changed after request creation.")
            permits(action, fact, self.model, deployment["active"]["version"])
            policy = Policy.model_validate(deployment["policy"])
            target = None
            if action == Action.RETRAIN:
                c.execute(
                    """SELECT state, started_at FROM aerosentinel_recovery.requests
                       WHERE model=%s AND action='retrain' AND started_at IS NOT NULL
                       ORDER BY (state='running') DESC,started_at DESC LIMIT 1""",
                    (self.model,),
                )
                recent = c.fetchone()
                if recent and (
                    recent["state"] == State.RUNNING
                    or datetime.now(UTC) - recent["started_at"]
                    < timedelta(minutes=policy.retrain_cooldown_minutes)
                ):
                    return (
                        self._transition(c, row, State.REJECTED, {"reason": "retrain_cooldown"}),
                        deployment,
                        None,
                        False,
                    )
            elif action == Action.PROMOTE:
                try:
                    target = self._promotion_target(c, row, deployment)
                except RecoveryError as exc:
                    denied = self._transition(c, row, State.REJECTED, {"reason": str(exc)})
                    return denied, deployment, None, False
            elif action == Action.ROLLBACK:
                if deployment["previous"] is None:
                    raise RecoveryError("There is no previous working model.")
                target = Target.model_validate(deployment["previous"])
            if target and self._candidate_rejected(c, target.version):
                raise RecoveryError("Requested activation target was rejected.")
            return self._transition(c, row, State.RUNNING, {}), deployment, target, True

    @contextmanager
    def _execution_lock(self, request_id: str):
        # Keep a session lock while running external work. A process exit releases it.
        with closing(psycopg2.connect(self.uri, connect_timeout=5)) as conn, conn.cursor() as c:
            conn.autocommit = True
            c.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))",
                (f"aerosentinel:recovery:{request_id}",),
            )
            yield c.fetchone()[0]

    @operation("recovery")
    def execute(self, request_id: str) -> dict:
        with self._execution_lock(request_id) as acquired:
            if not acquired:
                return self.status(request_id)
            return self._execute(request_id)

    def abandon(self, request_id: str, operator: str) -> dict:
        """Close an interrupted claim without retrying external work."""
        if not operator.strip():
            raise RecoveryError("Operator identity is required.")
        with self._execution_lock(request_id) as acquired:
            if not acquired:
                raise RecoveryError("Recovery request is still executing.")
            with self._cursor() as c:
                self._deployment(c)
                row = self._request(c, request_id)
                if row["state"] != State.RUNNING:
                    raise RecoveryError("Only an interrupted running request can be abandoned.")
                return self._transition(
                    c,
                    row,
                    State.FAILED,
                    {"reason": "abandoned_after_interruption", "operator": operator},
                )

    def _execute(self, request_id: str) -> dict:
        row, deployment, target, claimed = self._claim(request_id)
        if not claimed:
            return row
        action = Action(row["action"])
        policy = Policy.model_validate(deployment["policy"])
        result = {}
        final = State.COMPLETED
        release_bounds = None
        try:
            if action == Action.EVALUATE:
                challenge = Challenge.model_validate(row["payload"])
                if challenge.candidate == deployment["active"]["version"]:
                    raise RecoveryError("The active model cannot challenge itself.")
                self._check_quarantine(challenge.window.snapshot)
                result = self.backend.shadow(
                    Target.model_validate(deployment["active"]), challenge, policy
                )
                final = State.COMPLETED if result["passed"] else State.REJECTED
            elif action == Action.RETRAIN:
                config = TrainingConfig.model_validate(row["payload"])
                self._check_quarantine(config.snapshot)
                result = self.backend.retrain(config, policy)
            elif target:
                self.backend.verify(target)
                if action == Action.PROMOTE:
                    with self._cursor() as c:
                        evaluated = self._request(c, row["payload"]["evaluation_id"])
                    window = Challenge.model_validate(evaluated["payload"]).window
                    release_bounds = self.backend.quarantine_window(window.snapshot)
                permits(
                    action,
                    self.evidence(row["incident"]),
                    self.model,
                    deployment["active"]["version"],
                )
                result = {"active": target.model_dump(), "alias": "pending_reconciliation"}
            elif action == Action.REJECT:
                self.backend.check_candidate(row["payload"]["candidate"])
            elif action == Action.REPAIR:
                final = State.QUEUED
                result = {
                    "scope": row["evidence"]["scope"],
                    "evidence_id": row["evidence"]["opening_evidence"],
                }
        except Exception as exc:
            final = State.FAILED
            result = {"error_type": type(exc).__name__}
            if isinstance(exc, RecoveryError):
                result["reason"] = str(exc)

        with self._cursor() as c:
            current = self._deployment(c)
            row = self._request(c, request_id)
            if row["state"] != State.RUNNING:
                return row
            if final == State.COMPLETED and target:
                if current["generation"] != row["generation"] or self._candidate_rejected(
                    c, target.version
                ):
                    final, result = State.REJECTED, {"reason": "stale_or_rejected_target"}
                else:
                    if release_bounds and self._overlaps_quarantine(c, *release_bounds):
                        return self._transition(
                            c, row, State.REJECTED, {"reason": "quarantined_evaluation_data"}
                        )
                    previous = current["active"] if action == Action.PROMOTE else None
                    result |= {
                        "displaced": current["active"],
                        "generation": current["generation"] + 1,
                    }
                    if action == Action.ROLLBACK:
                        c.execute(
                            """INSERT INTO aerosentinel_recovery.rejected VALUES (%s,%s,%s)
                               ON CONFLICT DO NOTHING""",
                            (self.model, current["active"]["version"], row["id"]),
                        )
                    c.execute(
                        """UPDATE aerosentinel_recovery.deployments SET active=%s,previous=%s,
                           generation=generation+1,alias_error=NULL WHERE model=%s""",
                        (
                            Json(target.model_dump()),
                            Json(previous) if previous else None,
                            self.model,
                        ),
                    )
            if final == State.COMPLETED and action == Action.QUARANTINE:
                fact = row["evidence"]
                c.execute(
                    "INSERT INTO aerosentinel_recovery.quarantine VALUES (%s,%s,%s,%s,%s,%s)",
                    (
                        row["id"],
                        self.model,
                        fact["started_at"],
                        fact["window_end"],
                        fact["scope"] if fact["scope"] in policy.stations else None,
                        fact["opening_evidence"],
                    ),
                )
                result = {"evidence_id": fact["opening_evidence"], "scope": fact["scope"]}
            if final == State.COMPLETED and action == Action.REJECT:
                version = row["payload"]["candidate"]
                protected = {
                    current["active"]["version"],
                    (current["previous"] or {}).get("version"),
                }
                if version in protected:
                    final, result = (
                        State.REJECTED,
                        {"reason": "cannot_reject_active_or_rollback_model"},
                    )
                else:
                    c.execute(
                        "INSERT INTO aerosentinel_recovery.rejected VALUES (%s,%s,%s) "
                        "ON CONFLICT DO NOTHING",
                        (self.model, version, row["id"]),
                    )
                    result = {"rejected_version": version}
            return self._transition(c, row, final, result)

    def _overlaps_quarantine(self, c, start, end, stations: list[str]) -> bool:
        c.execute(
            """SELECT 1 FROM aerosentinel_recovery.quarantine WHERE model=%s
               AND from_at < %s AND until_at > %s
               AND (station IS NULL OR station=ANY(%s)) LIMIT 1""",
            (self.model, end, start, stations),
        )
        return c.fetchone() is not None

    def quarantined(self, start: datetime, end: datetime, stations: list[str]) -> bool:
        with self._cursor() as c:
            return self._overlaps_quarantine(c, start, end, stations)

    def _check_quarantine(self, snapshot: str) -> None:
        if self.quarantined(*self.backend.quarantine_window(snapshot)):
            raise RecoveryError("Dataset overlaps governed quarantine.")

    def reconcile(self) -> dict:
        with self._cursor() as c:
            row = self._deployment(c)
            try:
                self.backend.mirror(Target.model_validate(row["active"]))
            except Exception as exc:
                name = type(exc).__name__
                c.execute(
                    "UPDATE aerosentinel_recovery.deployments SET alias_error=%s WHERE model=%s",
                    (name, self.model),
                )
                self._audit(
                    c,
                    None,
                    "alias_sync_failed",
                    {"error_type": name, "generation": row["generation"]},
                )
                return {"synced": False, "active": row["active"], "error_type": name}
            c.execute(
                """UPDATE aerosentinel_recovery.deployments SET synced_generation=generation,
                   alias_error=NULL WHERE model=%s""",
                (self.model,),
            )
            self._audit(c, None, "alias_synced", {"generation": row["generation"]})
            return {"synced": True, "active": row["active"]}
