"""Effect-safe reset/delete state machine for Pi-backed Chat sessions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import uuid
from typing import Any

from app.core.database import fetch_all, fetch_one, get_conn
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError


class AgentSessionLifecycleError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def create_lifecycle_operation(
    conn,
    *,
    chat_session_id: str,
    request_id: str,
    action: str,
    subject_user_id: str,
    department_id: str | None,
    now: datetime | None = None,
    allow_legacy: bool = False,
) -> dict[str, Any]:
    if action not in {"reset", "delete"} or not request_id or len(request_id) > 128:
        raise AgentSessionLifecycleError("agent_lifecycle_request_invalid")
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,73027)) AS locked",
        (f"agent-runtime-v1:lifecycle:{chat_session_id}:{request_id}:{action}",),
    )
    existing = fetch_one(
        conn,
        """SELECT * FROM agent_session_lifecycle_operations
            WHERE resource_session_id=%s AND request_id=%s AND action=%s""",
        (chat_session_id, request_id, action),
    )
    if existing is not None:
        if str(existing["subject_user_id"]) != subject_user_id:
            raise AgentSessionLifecycleError("agent_lifecycle_request_conflict", status_code=409)
        return existing
    session = fetch_one(
        conn,
        "SELECT * FROM chat_sessions WHERE session_id=%s AND user_id=%s FOR UPDATE",
        (chat_session_id, subject_user_id),
    )
    if session is None:
        raise AgentSessionLifecycleError("chat_session_not_found", status_code=404)
    is_legacy = session.get("runtime_kind") != "pi_v1"
    if is_legacy and not allow_legacy:
        raise AgentSessionLifecycleError("agent_lifecycle_legacy_session", status_code=409)
    if session.get("runtime_lifecycle_state") not in {"open", "resetting", "deleting", "lifecycle_failed"}:
        raise AgentSessionLifecycleError("agent_lifecycle_session_busy", status_code=409)
    binding = None if is_legacy else fetch_one(
        conn,
        """SELECT session_id FROM agent_session_bindings
            WHERE resource_kind='chat_session' AND resource_id=%s
              AND runtime_profile='default_agent_v1'
              AND state IN ('provisioning','active')
            ORDER BY created_at DESC,session_id DESC LIMIT 1""",
        (chat_session_id,),
    )
    if binding is None and not is_legacy and session.get("runtime_lifecycle_state") == "lifecycle_failed":
        # A retry of a failed lifecycle operation must retain the prior runtime
        # identity even after its binding was revoked. A successful reset, by
        # contrast, leaves the Chat session open and must not resurrect that
        # already-deleted generation for a later reset/delete.
        binding = fetch_one(
            conn,
            """SELECT expected_runtime_session_id AS session_id
                 FROM agent_session_lifecycle_operations
                WHERE resource_session_id=%s AND state='lifecycle_failed'
                  AND expected_runtime_session_id IS NOT NULL
                ORDER BY updated_at DESC,operation_id DESC LIMIT 1""",
            (chat_session_id,),
        )
    runtime_session_id = str(binding["session_id"]) if binding is not None else None
    terminal = _utc(now) if is_legacy else None
    row = fetch_one(
        conn,
        """INSERT INTO agent_session_lifecycle_operations (
               operation_id,request_id,resource_session_id,chat_session_id,subject_user_id,
               department_id,action,expected_runtime_session_id,state,attempt_count,
               created_at,updated_at,completed_at,retain_until
             ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s) RETURNING *""",
        (
            f"lifecycle_{uuid.uuid4().hex}", request_id, chat_session_id, chat_session_id,
            subject_user_id, department_id, action, runtime_session_id,
            "succeeded" if is_legacy else "accepted",
            _utc(now), _utc(now), terminal, _utc(now) + timedelta(days=30),
        ),
    )
    if row is None:
        raise AgentSessionLifecycleError("agent_lifecycle_insert_failed", status_code=503)
    if not is_legacy:
        fetch_one(
            conn,
            """UPDATE chat_sessions SET runtime_lifecycle_state=%s,updated_at=%s
                WHERE session_id=%s RETURNING session_id""",
            ("resetting" if action == "reset" else "deleting", _utc(now).isoformat(), chat_session_id),
        )
    return row


def create_bulk_delete_request(
    conn,
    *,
    subject_user_id: str,
    department_id: str | None,
    request_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically snapshot visible sessions, delete legacy and enqueue Pi."""

    if not request_id or len(request_id) > 128:
        raise AgentSessionLifecycleError("agent_lifecycle_request_invalid")
    filter_hash = __import__("hashlib").sha256(b"visible-active-idle-v1").hexdigest()
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,73028)) AS locked",
        (f"agent-runtime-v1:bulk-delete:{subject_user_id}:{request_id}",),
    )
    existing = fetch_one(
        conn,
        """SELECT * FROM chat_session_bulk_lifecycle_requests
             WHERE subject_user_id=%s AND request_id=%s AND action='delete'""",
        (subject_user_id, request_id),
    )
    if existing is not None:
        if str(existing.get("filter_hash") or "") != filter_hash:
            raise AgentSessionLifecycleError("agent_lifecycle_request_conflict", status_code=409)
        return dict(existing.get("result_json") or {})
    rows = fetch_all(
        conn,
        """SELECT * FROM chat_sessions
             WHERE user_id=%s AND status IN ('active','idle')
               AND (session_type IS NULL
                    OR session_type IN ('chat','scheduled_notify','pinned_skill'))
             ORDER BY session_id FOR UPDATE""",
        (subject_user_id,),
    )
    operations: list[dict[str, str]] = []
    legacy_ids: list[str] = []
    for session in rows:
        session_id = str(session["session_id"])
        if session.get("runtime_kind") == "pi_v1":
            operation = create_lifecycle_operation(
                conn,
                chat_session_id=session_id,
                request_id=request_id,
                action="delete",
                subject_user_id=subject_user_id,
                department_id=department_id,
                now=now,
            )
            operations.append({"session_id": session_id, "operation_id": str(operation["operation_id"])})
        else:
            legacy_ids.append(session_id)
    deleted_count = 0
    if legacy_ids:
        deleted = fetch_all(
            conn,
            "DELETE FROM chat_sessions WHERE session_id=ANY(%s) RETURNING session_id",
            (legacy_ids,),
        )
        deleted_count = len(deleted)
    result = {
        "accepted_count": deleted_count + len(operations),
        "deleted_count": deleted_count,
        "pending_count": len(operations),
        "operations": operations,
    }
    current = _utc(now)
    fetch_one(
        conn,
        """INSERT INTO chat_session_bulk_lifecycle_requests(
               subject_user_id,request_id,action,filter_hash,state,result_json,
               created_at,updated_at,completed_at,retain_until
             ) VALUES (%s,%s,'delete',%s,%s,%s::jsonb,%s,%s,%s,%s) RETURNING request_id""",
        (
            subject_user_id, request_id, filter_hash,
            "accepted" if operations else "completed",
            json.dumps(result, separators=(",", ":")), current, current,
            None if operations else current, current + timedelta(days=30),
        ),
    )
    return result


def _refresh_bulk_request(conn, *, subject_user_id: str, request_id: str, now: datetime) -> None:
    """Derive one bulk tombstone's state from all snapshotted Pi operations."""

    bulk = fetch_one(
        conn,
        """SELECT state FROM chat_session_bulk_lifecycle_requests
             WHERE subject_user_id=%s AND request_id=%s AND action='delete'
             FOR UPDATE""",
        (subject_user_id, request_id),
    )
    if bulk is None or bulk.get("state") in {"completed", "lifecycle_failed"}:
        return
    counts = fetch_one(
        conn,
        """SELECT COUNT(*) AS total,
                  COUNT(*) FILTER (WHERE state='succeeded') AS succeeded,
                  COUNT(*) FILTER (WHERE state='lifecycle_failed') AS failed
             FROM agent_session_lifecycle_operations
            WHERE subject_user_id=%s AND request_id=%s AND action='delete'""",
        (subject_user_id, request_id),
    ) or {}
    total = int(counts.get("total") or 0)
    failed = int(counts.get("failed") or 0)
    succeeded = int(counts.get("succeeded") or 0)
    if failed:
        state = "lifecycle_failed"
    elif total and succeeded == total:
        state = "completed"
    else:
        return
    fetch_one(
        conn,
        """UPDATE chat_session_bulk_lifecycle_requests
              SET state=%s,updated_at=%s,completed_at=%s
            WHERE subject_user_id=%s AND request_id=%s AND action='delete'
            RETURNING request_id""",
        (state, now, now, subject_user_id, request_id),
    )


def _fail(operation_id: str, code: str, incident: dict[str, Any] | None = None) -> None:
    with get_conn() as conn:
        now = _utc()
        row = fetch_one(
            conn,
            """UPDATE agent_session_lifecycle_operations
                  SET state='lifecycle_failed',error_code=%s,incident_json=%s::jsonb,
                      completed_at=%s,updated_at=%s,lease_owner_id=NULL,lease_expires_at=NULL
                WHERE operation_id=%s RETURNING chat_session_id""",
            (code, json.dumps(incident or {}, separators=(",", ":")), now, now, operation_id),
        )
        if row is not None and row.get("chat_session_id"):
            fetch_one(
                conn,
                """UPDATE chat_sessions SET runtime_lifecycle_state='lifecycle_failed',updated_at=%s
                    WHERE session_id=%s RETURNING session_id""",
                (now.isoformat(), row["chat_session_id"]),
            )
        operation = fetch_one(
            conn,
            """SELECT subject_user_id,request_id,action
                 FROM agent_session_lifecycle_operations WHERE operation_id=%s""",
            (operation_id,),
        )
        if operation is not None and operation.get("action") == "delete":
            _refresh_bulk_request(
                conn,
                subject_user_id=str(operation["subject_user_id"]),
                request_id=str(operation["request_id"]),
                now=now,
            )
        conn.commit()


def _claim(limit: int, *, now: datetime) -> list[dict[str, Any]]:
    owner = f"lifecycle-reconciler-{uuid.uuid4().hex}"
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            """WITH candidates AS (
                 SELECT operation_id FROM agent_session_lifecycle_operations
                  WHERE state NOT IN ('succeeded','lifecycle_failed')
                    AND (lease_expires_at IS NULL OR lease_expires_at <= %s)
                  ORDER BY updated_at,operation_id FOR UPDATE SKIP LOCKED LIMIT %s
               )
               UPDATE agent_session_lifecycle_operations operation
                  SET lease_owner_id=%s,lease_expires_at=%s,attempt_count=attempt_count+1,updated_at=%s
                 FROM candidates WHERE operation.operation_id=candidates.operation_id
               RETURNING operation.*""",
            (now, limit, owner, now + timedelta(seconds=30), now),
        )
        conn.commit()
    return rows


def _mark_turn_terminal(run_id: str) -> None:
    """Settle one Chat turn locally once its runtime run is known to be gone.

    Used both when the node reports the run terminal and when it reports 404
    (absent) — the local projection must stop treating the turn as active either
    way, otherwise the session can never be deleted.
    """
    with get_conn() as conn:
        fetch_one(
            conn,
            """UPDATE chat_agent_turns SET state='terminal',terminal_at=COALESCE(terminal_at,%s),
                      updated_at=%s WHERE runtime_run_id=%s RETURNING turn_id""",
            (_utc(), _utc(), run_id),
        )
        conn.commit()


def _active_or_unknown(operation: dict[str, Any], node: AgentRuntimeNodeClient) -> bool:
    with get_conn() as conn:
        unknown = fetch_all(
            conn,
            """SELECT invocation.invocation_id,invocation.tool_name,job.error_code
                 FROM agent_run_bindings run
                 JOIN domain_tool_invocations invocation ON invocation.run_id=run.run_id
                 JOIN domain_tool_jobs job ON job.invocation_id=invocation.invocation_id
                WHERE run.session_id=%s AND job.state='suspended_manual'
                  AND COALESCE(job.error_code,'') NOT IN ('run_skill_missing_observer_receipt')""",
            (operation.get("expected_runtime_session_id"),),
        )
        active = fetch_all(
            conn,
            """SELECT turn.runtime_run_id FROM chat_agent_turns turn
                WHERE turn.chat_session_id=%s AND turn.state NOT IN ('terminal','lifecycle_blocked')
                  AND turn.runtime_run_id IS NOT NULL ORDER BY turn.created_at""",
            (operation["resource_session_id"],),
        )
    if unknown:
        _fail(
            str(operation["operation_id"]),
            "agent_lifecycle_unknown_effect",
            {"invocation_ids": [str(row["invocation_id"]) for row in unknown]},
        )
        return True
    still_active = False
    for row in active:
        run_id = str(row["runtime_run_id"])
        try:
            lookup = node.lookup_run(run_id)
            if lookup.get("engine_state") != "terminal":
                try:
                    node.cancel_run(run_id)
                except AgentRuntimeNodeError as exc:
                    # A reachable 404 means the run is already absent on the node
                    # (normal after a runtime restart wiped its in-memory state).
                    # Nothing is left to cancel, so settle the local turn here —
                    # the same 404 semantics `_delete_runtime` already applies.
                    if exc.status_code != 404:
                        raise
                    _mark_turn_terminal(run_id)
                    continue
                still_active = True
            else:
                _mark_turn_terminal(run_id)
        except AgentRuntimeNodeError as exc:
            # A reachable 404 is not a retryable node failure: the run no longer
            # exists, so there is no active work to wait for. Retrying it ten
            # times only ends in lifecycle_failed with the Chat session row left
            # behind — i.e. a delete the user can never complete ("假删除").
            # Transport errors and 5xx keep the durable retry budget.
            if exc.status_code != 404:
                # Let the outer reconciler apply the durable retry budget.
                # Treating transport errors as ordinary active work would retry
                # forever.
                raise
            _mark_turn_terminal(run_id)
    if still_active:
        with get_conn() as conn:
            fetch_one(
                conn,
                """UPDATE agent_session_lifecycle_operations
                      SET state='reconciling',lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                    WHERE operation_id=%s RETURNING operation_id""",
                (_utc(), operation["operation_id"]),
            )
            conn.commit()
    return still_active


def _revoke_and_advance(operation: dict[str, Any]) -> None:
    with get_conn() as conn:
        now = _utc()
        runtime_session_id = operation.get("expected_runtime_session_id")
        if runtime_session_id:
            fetch_one(
                conn,
                """WITH RECURSIVE roots AS (
                     SELECT initial_grant_id AS grant_id FROM agent_run_bindings WHERE session_id=%s
                   ), lineage AS (
                     SELECT grant_id FROM roots
                     UNION SELECT child_grant.grant_id FROM capability_grants child_grant
                       JOIN lineage parent ON child_grant.parent_grant_id=parent.grant_id
                   )
                   UPDATE capability_grants SET revoked_at=COALESCE(revoked_at,%s)
                    WHERE grant_id IN (SELECT grant_id FROM lineage) RETURNING grant_id""",
                (runtime_session_id, now),
            )
            fetch_one(
                conn,
                """UPDATE agent_session_bindings SET state='revoked',revoked_at=COALESCE(revoked_at,%s)
                    WHERE session_id=%s AND state IN ('provisioning','active') RETURNING session_id""",
                (now, runtime_session_id),
            )
        fetch_one(
            conn,
            """UPDATE agent_session_lifecycle_operations
                  SET state='deleting_runtime',lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                WHERE operation_id=%s RETURNING operation_id""",
            (now, operation["operation_id"]),
        )
        conn.commit()


def _delete_runtime(operation: dict[str, Any], node: AgentRuntimeNodeClient) -> None:
    runtime_session_id = operation.get("expected_runtime_session_id")
    if not runtime_session_id:
        with get_conn() as conn:
            runtime_facts = fetch_one(
                conn,
                """SELECT
                     EXISTS(
                       SELECT 1 FROM agent_session_bindings
                        WHERE resource_kind='chat_session' AND resource_id=%s
                          AND runtime_profile='default_agent_v1'
                          AND state IN ('provisioning','active')
                     ) AS has_binding,
                     EXISTS(
                       SELECT 1 FROM chat_agent_turns
                        WHERE chat_session_id=%s
                          AND (runtime_session_id IS NOT NULL OR runtime_run_id IS NOT NULL)
                     ) AS has_runtime_turn""",
                (operation["resource_session_id"], operation["resource_session_id"]),
            ) or {}
        if runtime_facts.get("has_binding") or runtime_facts.get("has_runtime_turn"):
            raise AgentSessionLifecycleError(
                "agent_lifecycle_runtime_identity_missing",
                status_code=503,
            )
    else:
        incident = dict(operation.get("incident_json") or {})
        cursor_epoch = int(incident.get("expected_cursor_epoch") or 0)
        try:
            if cursor_epoch < 1:
                messages = node.committed_messages(session_id=str(runtime_session_id), after_seq=0, limit=1)
                cursor_epoch = int(messages["cursor_epoch"])
                incident["expected_cursor_epoch"] = cursor_epoch
                with get_conn() as conn:
                    fetch_one(
                        conn,
                        """UPDATE agent_session_lifecycle_operations SET incident_json=%s::jsonb,updated_at=%s
                            WHERE operation_id=%s RETURNING operation_id""",
                        (json.dumps(incident, separators=(",", ":")), _utc(), operation["operation_id"]),
                    )
                    conn.commit()
            node.delete_session(
                session_id=str(runtime_session_id),
                request_id=str(operation["operation_id"]),
                expected_cursor_epoch=cursor_epoch,
            )
        except AgentRuntimeNodeError as exc:
            # Node deletion is idempotent across crashes. A reachable 404 means
            # the exact frozen generation is already absent, so projection
            # cleanup is the remaining effect. Other failures still retry or
            # fail closed in reconcile_lifecycle_operations.
            if exc.status_code != 404:
                raise
    with get_conn() as conn:
        fetch_one(
            conn,
            """UPDATE agent_session_lifecycle_operations
                  SET state='clearing_projection',lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                WHERE operation_id=%s RETURNING operation_id""",
            (_utc(), operation["operation_id"]),
        )
        conn.commit()


def _clear_projection(operation: dict[str, Any]) -> None:
    with get_conn() as conn:
        now = _utc()
        session_id = str(operation["resource_session_id"])
        # Remove the dispatch projection before Chat rows; audit/receipt facts are retained.
        fetch_one(conn, "DELETE FROM chat_agent_turns WHERE chat_session_id=%s RETURNING turn_id", (session_id,))
        if operation["action"] == "reset":
            fetch_one(conn, "DELETE FROM chat_messages WHERE session_id=%s RETURNING message_id", (session_id,))
            fetch_one(
                conn,
                """UPDATE chat_sessions SET runtime_lifecycle_state='open',message_count=0,updated_at=%s
                    WHERE session_id=%s RETURNING session_id""",
                (now.isoformat(), session_id),
            )
        else:
            fetch_one(conn, "DELETE FROM chat_sessions WHERE session_id=%s RETURNING session_id", (session_id,))
        fetch_one(
            conn,
            """UPDATE agent_session_lifecycle_operations
                  SET state='succeeded',completed_at=%s,updated_at=%s,
                      lease_owner_id=NULL,lease_expires_at=NULL
                WHERE operation_id=%s RETURNING operation_id""",
            (now, now, operation["operation_id"]),
        )
        if operation["action"] == "delete":
            _refresh_bulk_request(
                conn,
                subject_user_id=str(operation["subject_user_id"]),
                request_id=str(operation["request_id"]),
                now=now,
            )
        conn.commit()


def reconcile_lifecycle_operations(node: AgentRuntimeNodeClient, *, limit: int = 20) -> dict[str, int]:
    counts = {"claimed": 0, "advanced": 0, "failed": 0}
    for operation in _claim(limit, now=_utc()):
        counts["claimed"] += 1
        try:
            state = str(operation["state"])
            if state in {"accepted", "cancelling", "reconciling"}:
                if _active_or_unknown(operation, node):
                    continue
                _revoke_and_advance(operation)
            elif state == "deleting_runtime":
                _delete_runtime(operation, node)
            elif state == "clearing_projection":
                _clear_projection(operation)
            counts["advanced"] += 1
        except AgentRuntimeNodeError as exc:
            if int(operation.get("attempt_count") or 0) >= 10:
                _fail(
                    str(operation["operation_id"]),
                    "agent_lifecycle_node_retry_exhausted",
                    {"node_error_code": exc.code, "node_status_code": exc.status_code},
                )
                counts["failed"] += 1
                continue
            with get_conn() as conn:
                if exc.status_code == 412:
                    fetch_one(
                        conn,
                        """UPDATE agent_session_lifecycle_operations
                              SET incident_json=COALESCE(incident_json,'{}'::jsonb)-'expected_cursor_epoch',
                                  lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                            WHERE operation_id=%s RETURNING operation_id""",
                        (_utc(), operation["operation_id"]),
                    )
                else:
                    fetch_one(
                        conn,
                        """UPDATE agent_session_lifecycle_operations
                              SET lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                            WHERE operation_id=%s RETURNING operation_id""",
                        (_utc(), operation["operation_id"]),
                    )
                conn.commit()
        except AgentSessionLifecycleError as exc:
            _fail(str(operation["operation_id"]), exc.code)
            counts["failed"] += 1
        except Exception as exc:  # fail closed with a safe code only
            _fail(str(operation["operation_id"]), "agent_lifecycle_reconcile_failed")
            counts["failed"] += 1
    return counts


def purge_lifecycle_tombstones(*, limit: int = 500, now: datetime | None = None) -> dict[str, int]:
    with get_conn() as conn:
        lifecycle = fetch_all(
            conn,
            """DELETE FROM agent_session_lifecycle_operations WHERE operation_id IN (
                 SELECT operation_id FROM agent_session_lifecycle_operations
                  WHERE state='succeeded' AND retain_until < %s
                  ORDER BY retain_until,operation_id LIMIT %s
               ) RETURNING operation_id""",
            (_utc(now), limit),
        )
        bulk = fetch_all(
            conn,
            """DELETE FROM chat_session_bulk_lifecycle_requests
                WHERE (subject_user_id,request_id,action) IN (
                  SELECT subject_user_id,request_id,action FROM chat_session_bulk_lifecycle_requests
                   WHERE state='completed' AND retain_until < %s
                   ORDER BY retain_until,subject_user_id,request_id LIMIT %s
                ) RETURNING request_id""",
            (_utc(now), limit),
        )
        conn.commit()
    return {"lifecycle_purged": len(lifecycle), "bulk_purged": len(bulk)}
