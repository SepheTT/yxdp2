"""Python-owned Session/Run binding provisioning and bounded reconciliation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from collections import OrderedDict
from contextvars import ContextVar
from functools import wraps
import logging
import time
import uuid
from typing import Any, Callable

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.services.agent_capability_grant_service import (
    AgentGrantError,
    get_grant_parameters,
    get_reconciliation_grant_state,
    issue_grant,
    rederive_active_grant_token,
    rotate_resume_grant,
)
from app.services.agent_runtime_contracts import (
    canonical_domain_hash,
    canonical_sha256,
    resume_request_id,
)
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError, reconcile_lookup_logging
from app.services.agent_runtime_job_ownership_service import owns_runtime_run
from app.services.agent_prepare_envelope_service import (
    AgentPrepareEnvelopeError,
    delete_prepare_envelope,
    load_prepare_envelope,
    store_prepare_envelope,
)

MAX_PREPARE_ATTEMPTS = 3
# Local reconciliation policy, not a model/deployment setting.
LOST_RUNTIME_RUN_GRACE = timedelta(minutes=10)
LOST_RUNTIME_RUN_STALE_GRACE = timedelta(hours=24)
logger = logging.getLogger(__name__)
_deferred_logs: OrderedDict[str, tuple[tuple[str, str], float]] = OrderedDict()
_reconcile_deferred: ContextVar[dict[str, set[str]] | None] = ContextVar("reconcile_deferred", default=None)
_summary_logs: dict[str, tuple[tuple[tuple[str, int], ...], float]] = {}
_TRANSIENT_CODES = {"agent_runtime_node_unreachable", "agent_runtime_node_server_error"}


def runtime_reconcile_log_batch(log):
    """Nested binding/projection owners share one per-pass, distinct-run summary."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if _reconcile_deferred.get() is not None:
                return function(*args, **kwargs)
            deferred: dict[str, set[str]] = {}
            context = _reconcile_deferred.set(deferred)
            try:
                return function(*args, **kwargs)
            finally:
                _reconcile_deferred.reset(context)
                if not any(deferred.get(code) for code in _TRANSIENT_CODES):
                    _summary_logs.pop(log.name, None)
                else:
                    signature = tuple(sorted((code, len(ids)) for code, ids in deferred.items()))
                    current = time.monotonic()
                    previous = _summary_logs.get(log.name)
                    if not previous or previous[0] != signature or current - previous[1] >= 600:
                        _summary_logs[log.name] = (signature, current)
                        log.warning(
                            "agent_runtime_reconcile_deferred unreachable=%d server_error=%d not_found_waiting=%d error_codes=%s",
                            len(deferred.get("agent_runtime_node_unreachable", ())),
                            len(deferred.get("agent_runtime_node_server_error", ())),
                            len(deferred.get("agent_runtime_node_not_found", ())),
                            ",".join(code for code, _ in signature),
                        )
        return wrapped
    return decorate


def clear_runtime_run_deferred(run_id: str) -> None:
    _deferred_logs.pop(run_id, None)


def log_runtime_run_deferred(log, *, run_id: str, turn_id: str | None, error_code: str, state: str) -> None:
    """Summarize transient failures; retain bounded per-run 404 reminders."""
    batch = _reconcile_deferred.get()
    if batch is not None and (error_code != "agent_runtime_node_not_found" or state == "missing"):
        batch.setdefault(error_code, set()).add(run_id)
    if error_code in _TRANSIENT_CODES and batch is not None:
        return
    signature = (error_code, state)
    current = time.monotonic()
    previous = _deferred_logs.get(run_id)
    if previous and previous[0] == signature and current - previous[1] < 600:
        return
    _deferred_logs[run_id] = (signature, current)
    _deferred_logs.move_to_end(run_id)
    if len(_deferred_logs) > 4096:
        _deferred_logs.popitem(last=False)
    log.warning("agent_runtime_run_deferred run_id=%s turn_id=%s error_code=%s state=%s",
                run_id, turn_id, error_code, state)


def lost_runtime_run_binding(conn, *, run_id: str, session_id: str,
                             turns: list[dict[str, Any]], now: datetime) -> tuple[dict[str, Any], str] | None:
    """Caller locks turns first; recheck binding/Host/activity in this transaction."""
    binding = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE run_id=%s FOR UPDATE", (run_id,))
    if binding is None or binding["session_id"] != session_id or binding["state"] not in {"active", "failed"}:
        return None
    host = fetch_one(conn, "SELECT * FROM agent_host_runs WHERE runtime_run_id=%s FOR UPDATE", (run_id,))
    if host and (host["attempt_id"] != binding.get("attempt_id") or host["runtime_session_id"] != session_id):
        return None
    activity = [binding.get(field) for field in
                ("created_at", "activated_at", "started_at", "last_prepare_attempt_at", "absence_observed_at")]
    if not binding.get("created_at"):
        return None
    for turn in turns:
        if turn.get("runtime_run_id") != run_id or turn.get("runtime_session_id") != session_id or not turn.get("updated_at"):
            return None
        activity += [turn.get(field) for field in ("created_at", "updated_at", "last_heartbeat_at")]
    if host:
        activity += [host.get(field) for field in ("created_at", "updated_at", "last_heartbeat_at")]
    if any(not isinstance(value, datetime) or value.tzinfo is None for value in activity if value is not None):
        return None
    if any(binding.get(field) and (not isinstance(binding[field], datetime)
           or binding[field].tzinfo is None or binding[field] > now)
           for field in ("provisioning_lease_expires_at", "start_lease_expires_at")):
        return None
    # Unknown instance membership may converge only after a full day of inactivity.
    if all(value < now - LOST_RUNTIME_RUN_STALE_GRACE for value in activity if value is not None):
        return binding, "run_lost_stale"
    if all(value <= now - LOST_RUNTIME_RUN_GRACE for value in activity if value is not None) and owns_runtime_run(
        conn, run_id=run_id, session_id=session_id,
    ):
        return binding, "run_lost_owned"
    return None


def _close_missing_active_binding(*, run_id: str, session_id: str, now: datetime) -> bool:
    with get_conn() as conn:
        # The turn projector owns runs with turns. Preserve its atomic receipt.
        turns = fetch_all(conn, "SELECT * FROM chat_agent_turns WHERE runtime_run_id=%s FOR UPDATE", (run_id,))
        if turns:
            return False
        eligible = lost_runtime_run_binding(conn, run_id=run_id, session_id=session_id, turns=[], now=now)
        if eligible is None or eligible[0]["state"] != "active":
            return False
        execute(conn, "UPDATE agent_run_bindings SET state='failed',failed_at=COALESCE(failed_at,%s) WHERE run_id=%s AND state='active'",
                (now, run_id))
        conn.commit()
    clear_runtime_run_deferred(run_id)
    logger.info("agent_runtime_run_lost run_id=%s turn_id=%s reason=%s", run_id, None, eligible[1])
    return True
_PREPARE_KEYS = frozenset({
    "run_id",
    "session_id",
    "initial_messages",
    "initial_grant_id",
    "prepare_request_id",
})
_PROVISION_RUN_KEYS = frozenset({"run_id", "session_id", "initial_messages", "prepare_request_id"})


class AgentBindingError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    return current if current.tzinfo is not None else current.replace(tzinfo=timezone.utc)


def _lock_idempotency_prefix(conn, *, domain: str, request_id: str) -> None:
    """Serialize first-writer decisions across API processes for one request."""

    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 73021)) AS locked",
        (f"agent-runtime-v1:{domain}:{request_id}",),
    )


def _require_product_profile(
    resource_kind: str,
    runtime_profile: str,
    *,
    allow_effect_probe: bool,
    allow_authoring: bool,
    allow_default_agent: bool,
) -> None:
    if resource_kind == "authoring_draft" and runtime_profile == "authoring_revision_v1" and allow_authoring:
        return
    if resource_kind == "effect_probe" and runtime_profile == "effect_probe_v1" and allow_effect_probe:
        return
    if resource_kind == "chat_session" and runtime_profile == "default_agent_v1" and allow_default_agent:
        return
    raise AgentBindingError("agent_runtime_profile_forbidden")


def _validate_prepare_body(body: dict[str, Any], *, initial_grant_id: str) -> None:
    if set(body) != _PREPARE_KEYS:
        raise AgentBindingError("agent_run_prepare_schema_invalid")
    for key in ("run_id", "session_id", "initial_grant_id", "prepare_request_id"):
        value = body.get(key)
        if not isinstance(value, str) or not value or len(value) > 128:
            raise AgentBindingError("agent_run_prepare_schema_invalid")
    if body["initial_grant_id"] != initial_grant_id:
        raise AgentBindingError("agent_run_initial_grant_mismatch")
    messages = body.get("initial_messages")
    if not isinstance(messages, list) or not messages or len(messages) > 512:
        raise AgentBindingError("agent_run_prepare_schema_invalid")
    for message in messages:
        if not isinstance(message, dict):
            raise AgentBindingError("agent_run_prepare_schema_invalid")
        role = message.get("role")
        expected_keys = {
            "user": {"role", "content", "timestamp"},
            "assistant": {"role", "content", "timestamp"},
            "toolResult": {"role", "toolCallId", "toolName", "content", "isError", "timestamp"},
        }.get(str(role))
        if expected_keys is None or set(message) != expected_keys:
            raise AgentBindingError("agent_run_prepare_schema_invalid")
        if not isinstance(message.get("timestamp"), int) or int(message["timestamp"]) < 0:
            raise AgentBindingError("agent_run_prepare_schema_invalid")
        content = message.get("content")
        if not isinstance(content, (str, list)):
            raise AgentBindingError("agent_run_prepare_schema_invalid")
        if role == "toolResult" and (
            not isinstance(message.get("toolCallId"), str)
            or not message.get("toolCallId")
            or not isinstance(message.get("toolName"), str)
            or not message.get("toolName")
            or not isinstance(message.get("isError"), bool)
            or not isinstance(content, list)
        ):
            raise AgentBindingError("agent_run_prepare_schema_invalid")


def create_session_binding(
    conn,
    *,
    request_id: str,
    session_id: str,
    subject_user_id: str,
    department_id: str,
    resource_kind: str,
    resource_id: str,
    runtime_profile: str,
    owner_id: str,
    lease_expires_at: datetime,
    allow_effect_probe: bool = False,
    allow_authoring: bool = False,
    allow_default_agent: bool = False,
) -> dict[str, Any]:
    _require_product_profile(
        resource_kind,
        runtime_profile,
        allow_effect_probe=allow_effect_probe,
        allow_authoring=allow_authoring,
        allow_default_agent=allow_default_agent,
    )
    _lock_idempotency_prefix(conn, domain="session", request_id=request_id)
    existing = fetch_one(conn, "SELECT * FROM agent_session_bindings WHERE request_id = %s", (request_id,))
    if existing is not None:
        expected = (session_id, subject_user_id, department_id, resource_kind, resource_id, runtime_profile)
        actual = tuple(existing.get(key) for key in (
            "session_id", "subject_user_id", "department_id", "resource_kind", "resource_id", "runtime_profile"
        ))
        if actual != expected:
            raise AgentBindingError("agent_session_binding_conflict")
        return existing
    row = fetch_one(
        conn,
        """
        INSERT INTO agent_session_bindings (
          session_id, request_id, subject_user_id, department_id, resource_kind, resource_id,
          runtime_profile, state, provisioning_owner_id, provisioning_lease_expires_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'provisioning', %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING *
        """,
        (
            session_id, request_id, subject_user_id, department_id, resource_kind, resource_id,
            runtime_profile, owner_id, lease_expires_at,
        ),
    )
    if row is None:
        if resource_kind == "authoring_draft" and runtime_profile == "authoring_revision_v1":
            active_authoring = fetch_one(
                conn,
                """
                SELECT * FROM agent_session_bindings
                WHERE resource_kind = 'authoring_draft'
                  AND resource_id = %s
                  AND runtime_profile = 'authoring_revision_v1'
                  AND state IN ('provisioning','active')
                """,
                (resource_id,),
            )
            if active_authoring is not None:
                raise AgentBindingError("agent_authoring_session_already_active")
        if resource_kind == "chat_session" and runtime_profile == "default_agent_v1":
            active_chat = fetch_one(
                conn,
                """
                SELECT * FROM agent_session_bindings
                WHERE resource_kind = 'chat_session'
                  AND resource_id = %s
                  AND runtime_profile = 'default_agent_v1'
                  AND state IN ('provisioning','active')
                """,
                (resource_id,),
            )
            if active_chat is not None:
                raise AgentBindingError("agent_default_session_already_active")
        conflict = fetch_one(
            conn,
            "SELECT * FROM agent_session_bindings WHERE request_id = %s OR session_id = %s",
            (request_id, session_id),
        )
        if conflict is None:
            raise AgentBindingError("agent_session_binding_insert_failed")
        expected = (session_id, subject_user_id, department_id, resource_kind, resource_id, runtime_profile)
        actual = tuple(conflict.get(key) for key in (
            "session_id", "subject_user_id", "department_id", "resource_kind", "resource_id", "runtime_profile"
        ))
        if str(conflict.get("request_id") or "") != request_id or actual != expected:
            raise AgentBindingError("agent_session_binding_conflict")
        return conflict
    return row


def activate_session_binding(conn, *, session_id: str, owner_id: str, now: datetime | None = None) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        UPDATE agent_session_bindings
        SET state = 'active', activated_at = %s, provisioning_owner_id = NULL,
            provisioning_lease_expires_at = NULL, absence_observed_at = NULL
        WHERE session_id = %s AND state = 'provisioning' AND provisioning_owner_id = %s
        RETURNING *
        """,
        (_now(now), session_id, owner_id),
    )
    if row is None:
        current = fetch_one(conn, "SELECT * FROM agent_session_bindings WHERE session_id = %s", (session_id,))
        if current is None or current.get("state") != "active":
            raise AgentBindingError("agent_session_activation_conflict")
        return current
    return row


def create_run_binding(
    conn,
    *,
    body: dict[str, Any],
    initial_grant_id: str,
    owner_id: str,
    lease_expires_at: datetime,
) -> dict[str, Any]:
    _validate_prepare_body(body, initial_grant_id=initial_grant_id)
    _lock_idempotency_prefix(conn, domain="run", request_id=body["prepare_request_id"])
    session = fetch_one(
        conn,
        "SELECT * FROM agent_session_bindings WHERE session_id = %s AND state = 'active'",
        (body["session_id"],),
    )
    if session is None:
        raise AgentBindingError("agent_session_binding_inactive")
    prepare_hash = canonical_domain_hash("prepare_request_hash", body)
    existing = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE request_id = %s", (body["prepare_request_id"],))
    if existing is not None:
        if (
            str(existing.get("run_id")) != body["run_id"]
            or str(existing.get("session_id")) != body["session_id"]
            or str(existing.get("prepare_request_hash")) != prepare_hash
            or str(existing.get("initial_grant_id")) != initial_grant_id
        ):
            raise AgentBindingError("agent_run_binding_conflict")
        if existing.get("state") == "failed":
            raise AgentBindingError("agent_run_provisioning_failed")
        return existing
    row = fetch_one(
        conn,
        """
        INSERT INTO agent_run_bindings (
          run_id, session_id, request_id, prepare_request_hash, initial_grant_id,
          state, provisioning_owner_id, provisioning_lease_expires_at
        ) VALUES (%s, %s, %s, %s, %s, 'provisioning', %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING *
        """,
        (
            body["run_id"], body["session_id"], body["prepare_request_id"], prepare_hash,
            initial_grant_id, owner_id, lease_expires_at,
        ),
    )
    if row is None:
        conflict = fetch_one(
            conn,
            "SELECT * FROM agent_run_bindings WHERE request_id = %s OR run_id = %s",
            (body["prepare_request_id"], body["run_id"]),
        )
        if conflict is None:
            raise AgentBindingError("agent_run_binding_insert_failed")
        if (
            str(conflict.get("request_id") or "") != body["prepare_request_id"]
            or str(conflict.get("session_id") or "") != body["session_id"]
            or str(conflict.get("prepare_request_hash") or "") != prepare_hash
            or str(conflict.get("initial_grant_id") or "") != initial_grant_id
        ):
            raise AgentBindingError("agent_run_binding_conflict")
        if conflict.get("state") == "failed":
            raise AgentBindingError("agent_run_provisioning_failed")
        return conflict
    return row


def _compare_prepare_lookup(binding: dict[str, Any], lookup: dict[str, Any]) -> None:
    comparisons = {
        "run_id": binding.get("run_id"),
        "session_id": binding.get("session_id"),
        "prepare_request_id": binding.get("request_id"),
        "prepare_request_hash": binding.get("prepare_request_hash"),
        "initial_grant_id": binding.get("initial_grant_id"),
    }
    if any(str(lookup.get(key) or "") != str(expected or "") for key, expected in comparisons.items()):
        raise AgentBindingError("agent_run_node_binding_mismatch")


def activate_run_binding(
    conn,
    *,
    binding: dict[str, Any],
    lookup: dict[str, Any],
    owner_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    _compare_prepare_lookup(binding, lookup)
    operation_id = str(lookup.get("operation_id") or "")
    attempt_id = str(lookup.get("attempt_id") or "")
    if not operation_id or not attempt_id:
        raise AgentBindingError("agent_run_node_identity_missing")
    row = fetch_one(
        conn,
        """
        UPDATE agent_run_bindings
        SET state = 'active', operation_id = %s, attempt_id = %s, activated_at = %s,
            provisioning_owner_id = NULL, provisioning_lease_expires_at = NULL,
            absence_observed_at = NULL
        WHERE run_id = %s AND state = 'provisioning' AND provisioning_owner_id = %s
        RETURNING *
        """,
        (operation_id, attempt_id, _now(now), binding["run_id"], owner_id),
    )
    if row is None:
        current = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE run_id = %s", (binding["run_id"],))
        if current is None or current.get("state") != "active":
            raise AgentBindingError("agent_run_activation_conflict")
        _compare_prepare_lookup(current, lookup)
        if str(current.get("operation_id")) != operation_id or str(current.get("attempt_id")) != attempt_id:
            raise AgentBindingError("agent_run_activation_conflict")
        return current
    return row


def provision_session(
    *,
    request_id: str,
    session_id: str,
    subject_user_id: str,
    department_id: str,
    resource_kind: str,
    resource_id: str,
    runtime_profile: str,
    node: AgentRuntimeNodeClient,
    now: datetime | None = None,
    allow_effect_probe: bool = False,
    allow_authoring: bool = False,
    allow_default_agent: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    current = _now(now)
    owner_id = f"provision_{uuid.uuid4().hex}"
    with get_conn() as conn:
        binding = create_session_binding(
            conn,
            request_id=request_id,
            session_id=session_id,
            subject_user_id=subject_user_id,
            department_id=department_id,
            resource_kind=resource_kind,
            resource_id=resource_id,
            runtime_profile=runtime_profile,
            owner_id=owner_id,
            lease_expires_at=current + timedelta(milliseconds=settings.agent_runtime_provisioning_timeout_ms),
            allow_effect_probe=allow_effect_probe,
            allow_authoring=allow_authoring,
            allow_default_agent=allow_default_agent,
        )
        conn.commit()
    if binding.get("state") == "active":
        return binding
    if str(binding.get("provisioning_owner_id") or "") != owner_id:
        return _await_existing_session_prefix(
            binding=binding,
            node=node,
            timeout_ms=settings.agent_runtime_provisioning_timeout_ms,
            now=current,
        )
    lookup = node.create_session(session_id=session_id)
    if str(lookup.get("session_id") or "") != session_id:
        raise AgentBindingError("agent_session_node_binding_mismatch")
    with get_conn() as conn:
        activated = activate_session_binding(conn, session_id=session_id, owner_id=owner_id, now=current)
        conn.commit()
        return activated


def get_session_execution_profile(conn, *, session_id: str) -> dict[str, Any] | None:
    """Return durable profile truth for every existing binding state."""

    row = fetch_one(
        conn,
        """
        SELECT binding.session_id, binding.runtime_profile,
               binding.state AS binding_state, binding.resource_id
        FROM agent_session_bindings
        AS binding
        WHERE session_id = %s
        """,
        (session_id,),
    )
    if row is None:
        return None
    result: dict[str, Any] = {
        "session_id": str(row["session_id"]),
        "runtime_profile": str(row["runtime_profile"]),
        "binding_state": str(row["binding_state"]),
    }
    if result["runtime_profile"] == "default_agent_v1":
        from app.services.agent_controlled_excerpt_contract_service import (
            composable_qfo_runtime_available,
            composable_qfo_system_prompt,
            controlled_system_prompt_for_contract,
            load_controlled_publication_contract,
        )
        from app.services.agent_runtime_contracts import default_agent_system_prompt
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs

        contract = load_controlled_publication_contract(
            conn,
            chat_session_id=str(row["resource_id"]),
        )
        from app.services.document_composable_chat_service import load_document_binding, require_available, DOCUMENT_PROMPT
        pinned_document = load_document_binding(conn, session_id=str(row["resource_id"]))
        if pinned_document is not None:
            require_available()
        composable_qfo = contract is None and composable_qfo_runtime_available()
        result["tool_specs"] = get_default_agent_tool_specs(
            controlled_contract=contract,
            composable_qfo=composable_qfo,
            fixed_document=pinned_document is not None,
        )
        base_prompt = (
            controlled_system_prompt_for_contract(contract)
            if contract is not None
            else default_agent_system_prompt()
        )
        result["system_prompt"] = (
            composable_qfo_system_prompt(base_prompt)
            if composable_qfo
            else base_prompt
        )
        result["composable_qfo_enabled"] = composable_qfo
        if pinned_document is not None:
            result["system_prompt"] += DOCUMENT_PROMPT
        result["controlled_publication_contract_hash"] = (
            canonical_sha256(contract) if contract is not None else None
        )
        result["controlled_publication_contract_version"] = (
            str(contract.get("contract_version") or "")
            if isinstance(contract, dict)
            else None
        )
    return result


def _await_existing_session_prefix(
    *,
    binding: dict[str, Any],
    node: AgentRuntimeNodeClient,
    timeout_ms: int,
    now: datetime,
) -> dict[str, Any]:
    """Join one concurrent create without redispatching the Node side effect."""

    deadline = time.monotonic() + (timeout_ms / 1000)
    while time.monotonic() < deadline:
        with get_conn() as conn:
            current = fetch_one(
                conn,
                "SELECT * FROM agent_session_bindings WHERE session_id = %s",
                (binding["session_id"],),
            )
        if current is None:
            raise AgentBindingError("agent_session_binding_missing")
        if current.get("state") == "active":
            return current
        if current.get("state") in {"failed", "revoked"}:
            raise AgentBindingError("agent_session_provisioning_failed")
        try:
            lookup = node.lookup_session(str(current["session_id"]))
        except AgentRuntimeNodeError as exc:
            if exc.reachable and exc.status_code == 404:
                time.sleep(0.01)
                continue
            return current
        if str(lookup.get("session_id") or "") != str(current["session_id"]):
            raise AgentBindingError("agent_session_node_binding_mismatch")
        with get_conn() as conn:
            active = activate_session_binding(
                conn,
                session_id=str(current["session_id"]),
                owner_id=str(current.get("provisioning_owner_id") or ""),
                now=now,
            )
            conn.commit()
            return active
    with get_conn() as conn:
        latest = fetch_one(
            conn,
            "SELECT * FROM agent_session_bindings WHERE session_id = %s",
            (binding["session_id"],),
        )
    return latest or binding


def provision_run(
    *,
    body: dict[str, Any],
    allowed_tools: list[str],
    max_effect: str,
    grant_expires_at: datetime,
    node: AgentRuntimeNodeClient,
    now: datetime | None = None,
) -> dict[str, Any]:
    if set(body) != _PROVISION_RUN_KEYS:
        raise AgentBindingError("agent_run_provision_schema_invalid")
    settings = get_settings()
    current = _now(now)
    owner_id = f"provision_{uuid.uuid4().hex}"
    with get_conn() as conn:
        _lock_idempotency_prefix(conn, domain="run", request_id=str(body["prepare_request_id"]))
        session = fetch_one(conn, "SELECT * FROM agent_session_bindings WHERE session_id = %s AND state = 'active'", (body["session_id"],))
        if session is None:
            raise AgentBindingError("agent_session_binding_inactive")
        existing = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE request_id = %s", (body["prepare_request_id"],))
        created = existing is None
        if created:
            grant = issue_grant(
                conn,
                subject_user_id=str(session["subject_user_id"]),
                department_id=str(session["department_id"]),
                allowed_tools=allowed_tools,
                resource_scope={"resource_kind": session["resource_kind"], "resource_ids": [session["resource_id"]]},
                max_effect=max_effect,
                expires_at=grant_expires_at,
                now=current,
            )
            prepare_body = {**body, "initial_grant_id": str(grant["grant_id"])}
            binding = create_run_binding(
                conn,
                body=prepare_body,
                initial_grant_id=str(grant["grant_id"]),
                owner_id=owner_id,
                lease_expires_at=current + timedelta(milliseconds=settings.agent_runtime_provisioning_timeout_ms),
            )
            store_prepare_envelope(
                conn,
                body=prepare_body,
                prepare_request_hash=str(binding["prepare_request_hash"]),
            )
        else:
            binding = existing
            prepare_body = {**body, "initial_grant_id": str(binding["initial_grant_id"])}
            expected_hash = canonical_domain_hash("prepare_request_hash", prepare_body)
            if (
                str(binding.get("run_id") or "") != str(body["run_id"])
                or str(binding.get("session_id") or "") != str(body["session_id"])
                or str(binding.get("prepare_request_hash") or "") != expected_hash
            ):
                raise AgentBindingError("agent_run_binding_conflict")
            grant_parameters = get_grant_parameters(
                conn,
                grant_id=str(binding["initial_grant_id"]),
            )
            expected_scope = {
                "resource_kind": str(session["resource_kind"]),
                "resource_ids": [str(session["resource_id"])],
            }
            if (
                sorted(str(tool) for tool in grant_parameters["allowed_tools"]) != sorted(set(allowed_tools))
                or dict(grant_parameters["resource_scope"]) != expected_scope
                or str(grant_parameters["max_effect"]) != max_effect
            ):
                raise AgentBindingError("agent_run_grant_parameters_conflict")
            grant = None
            if binding.get("state") == "provisioning":
                grant = rederive_active_grant_token(
                    conn,
                    grant_id=str(binding["initial_grant_id"]),
                    now=current,
                )
        if binding.get("state") == "failed":
            raise AgentBindingError("agent_run_provisioning_failed")
        if binding.get("state") == "provisioning" and created:
            row = fetch_one(
                conn,
                """
                UPDATE agent_run_bindings
                SET prepare_attempt_count = CASE WHEN prepare_attempt_count = 0 THEN 1 ELSE prepare_attempt_count END,
                    last_prepare_attempt_at = CASE WHEN prepare_attempt_count = 0 THEN %s ELSE last_prepare_attempt_at END
                WHERE run_id = %s
                RETURNING *
                """,
                (current, body["run_id"]),
            )
            binding = row or binding
        conn.commit()
    lookup: dict[str, Any] | None = None
    if binding.get("state") == "provisioning" and not created:
        binding, lookup = _await_existing_prepare_prefix(
            binding=binding,
            node=node,
            timeout_ms=settings.agent_runtime_provisioning_timeout_ms,
            now=current,
        )
        if binding.get("state") != "active":
            return {"binding": binding, "node": {"engine_state": "provisioning"}}
    elif binding.get("state") == "provisioning":
        lookup = node.prepare_run(
            session_id=body["session_id"],
            body=prepare_body,
            grant_expires_at=str(grant["expires_at"]),
        )
        with get_conn() as conn:
            current_binding = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE run_id = %s", (body["run_id"],))
            if current_binding is None:
                raise AgentBindingError("agent_run_binding_missing")
            binding = activate_run_binding(
                conn,
                binding=current_binding,
                lookup=lookup,
                owner_id=str(current_binding.get("provisioning_owner_id") or owner_id),
                now=current,
            )
            delete_prepare_envelope(conn, run_id=str(binding["run_id"]))
            conn.commit()
    if lookup is None:
        lookup = node.lookup_run(str(binding["run_id"]))
    return _start_bound_run(
        binding=binding,
        lookup=lookup,
        grant=grant,
        node=node,
        now=current,
        timeout_ms=settings.agent_runtime_start_timeout_ms,
    )


def _await_existing_prepare_prefix(
    *,
    binding: dict[str, Any],
    node: AgentRuntimeNodeClient,
    timeout_ms: int,
    now: datetime,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Join an in-flight idempotent prefix without issuing another prepare."""

    deadline = time.monotonic() + (timeout_ms / 1000)
    while time.monotonic() < deadline:
        with get_conn() as conn:
            current = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE run_id = %s", (binding["run_id"],))
        if current is None:
            raise AgentBindingError("agent_run_binding_missing")
        if current.get("state") == "failed":
            raise AgentBindingError("agent_run_provisioning_failed")
        if current.get("state") == "active":
            return current, node.lookup_run(str(current["run_id"]))
        try:
            lookup = node.lookup_run(str(current["run_id"]))
        except AgentRuntimeNodeError as exc:
            if exc.reachable and exc.status_code == 404:
                time.sleep(0.01)
                continue
            return current, None
        with get_conn() as conn:
            latest = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE run_id = %s", (current["run_id"],))
            if latest is None:
                raise AgentBindingError("agent_run_binding_missing")
            active = activate_run_binding(
                conn,
                binding=latest,
                lookup=lookup,
                owner_id=str(latest.get("provisioning_owner_id") or ""),
                now=now,
            )
            delete_prepare_envelope(conn, run_id=str(active["run_id"]))
            conn.commit()
        return active, lookup
    with get_conn() as conn:
        latest = fetch_one(conn, "SELECT * FROM agent_run_bindings WHERE run_id = %s", (binding["run_id"],))
    return latest or binding, None


def _start_bound_run(
    *,
    binding: dict[str, Any],
    lookup: dict[str, Any],
    grant: dict[str, Any] | None,
    node: AgentRuntimeNodeClient,
    now: datetime,
    timeout_ms: int,
) -> dict[str, Any]:
    if binding.get("started_at") is not None:
        return {"binding": binding, "node": lookup}
    if str(lookup.get("engine_state") or "") != "prepared":
        with get_conn() as conn:
            current_binding = fetch_one(
                conn,
                """
                UPDATE agent_run_bindings
                SET started_at = COALESCE(started_at, %s)
                WHERE run_id = %s AND state = 'active'
                RETURNING *
                """,
                (now, binding["run_id"]),
            )
            conn.commit()
        return {"binding": current_binding or binding, "node": lookup}
    start_owner_id = f"start_{uuid.uuid4().hex}"
    with get_conn() as conn:
        start_binding = fetch_one(
            conn,
            """
            UPDATE agent_run_bindings
            SET start_owner_id = %s, start_lease_expires_at = %s
            WHERE run_id = %s AND state = 'active' AND started_at IS NULL
              AND (start_owner_id IS NULL OR start_lease_expires_at < %s)
            RETURNING *
            """,
            (
                start_owner_id,
                now + timedelta(milliseconds=timeout_ms),
                binding["run_id"],
                now,
            ),
        )
        conn.commit()
    if start_binding is None:
        deadline = time.monotonic() + (timeout_ms / 1000)
        while time.monotonic() < deadline:
            with get_conn() as conn:
                current_binding = fetch_one(
                    conn,
                    "SELECT * FROM agent_run_bindings WHERE run_id = %s",
                    (binding["run_id"],),
                )
            if current_binding is not None and current_binding.get("started_at") is not None:
                return {"binding": current_binding, "node": node.lookup_run(str(binding["run_id"]))}
            time.sleep(0.01)
        return {"binding": binding, "node": node.lookup_run(str(binding["run_id"]))}
    resume = False
    if grant is None:
        with get_conn() as conn:
            try:
                grant = rederive_active_grant_token(
                    conn,
                    grant_id=str(binding["initial_grant_id"]),
                    now=now,
                )
            except AgentGrantError as exc:
                if exc.code != "agent_grant_inactive":
                    raise
                parent_id = str(binding["initial_grant_id"])
                grant = rotate_resume_grant(
                    conn,
                    run_id=str(binding["run_id"]),
                    attempt_id=str(binding["attempt_id"]),
                    parent_grant_id=parent_id,
                    requested_resume_id=resume_request_id(
                        str(binding["run_id"]),
                        str(binding["attempt_id"]),
                        parent_id,
                    ),
                    now=now,
                )
                resume = True
            conn.commit()
    start = node.start_run(
        run_id=str(binding["run_id"]),
        attempt_id=str(binding["attempt_id"]),
        grant_id=str(grant["grant_id"]),
        grant_token=str(grant["grant_token"]),
        grant_expires_at=str(grant["expires_at"]),
        resume=resume,
    )
    with get_conn() as conn:
        final_binding = fetch_one(
            conn,
            """
            UPDATE agent_run_bindings
            SET started_at = COALESCE(started_at, %s), start_owner_id = NULL, start_lease_expires_at = NULL
            WHERE run_id = %s AND state = 'active' AND start_owner_id = %s
            RETURNING *
            """,
            (now, binding["run_id"], start_owner_id),
        )
        conn.commit()
    return {"binding": final_binding or start_binding, "node": start}


PrepareBodyLoader = Callable[[dict[str, Any]], dict[str, Any] | None]


@runtime_reconcile_log_batch(logger)
def reconcile_once(
    *,
    node: AgentRuntimeNodeClient,
    prepare_body_loader: PrepareBodyLoader | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Reconcile expired Phase-3 prefixes; a missing prepare body never guesses prompt data."""

    settings = get_settings()
    current = _now(now)
    counts = {
        "sessions_activated": 0,
        "runs_activated": 0,
        "runs_reprepared": 0,
        "runs_started": 0,
        "runs_resumed": 0,
        "runs_receipt_reconciled": 0,
        "runs_waiting_authorization": 0,
        "failed": 0,
        "deferred": 0,
    }
    with get_conn() as conn:
        sessions = fetch_all(
            conn,
            "SELECT * FROM agent_session_bindings WHERE state = 'provisioning' AND provisioning_lease_expires_at < %s",
            (current,),
        )
        runs = fetch_all(
            conn,
            """
            SELECT * FROM agent_run_bindings
            WHERE (state = 'provisioning' AND provisioning_lease_expires_at < %s)
               OR (state = 'active' AND terminal_confirmed_at IS NULL AND started_at IS NULL AND (start_lease_expires_at IS NULL OR start_lease_expires_at < %s))
               OR (state = 'active' AND started_at IS NOT NULL
                   AND (terminal_confirmed_at IS NULL OR EXISTS (
                       SELECT 1 FROM chat_agent_turns t
                       WHERE t.runtime_run_id = agent_run_bindings.run_id AND t.state <> 'terminal'
                   ))
                   AND (start_lease_expires_at IS NULL OR start_lease_expires_at < %s))
            """,
            (current, current, current),
        )
    for binding in sessions:
        try:
            with reconcile_lookup_logging():
                lookup = node.lookup_session(str(binding["session_id"]))
        except AgentRuntimeNodeError as exc:
            if not (exc.reachable and exc.status_code == 404):
                counts["deferred"] += 1
                if exc.code in _TRANSIENT_CODES:
                    log_runtime_run_deferred(logger, run_id=str(binding["session_id"]), turn_id=None,
                                             error_code=exc.code, state="provisioning")
                continue
            with get_conn() as conn:
                marker = binding.get("absence_observed_at")
                if marker is None:
                    execute(conn, "UPDATE agent_session_bindings SET absence_observed_at = %s WHERE session_id = %s AND state = 'provisioning'", (current, binding["session_id"]))
                elif _now(marker) <= current - timedelta(milliseconds=settings.agent_runtime_provisioning_timeout_ms):
                    execute(conn, "UPDATE agent_session_bindings SET state = 'failed', failed_at = %s WHERE session_id = %s AND state = 'provisioning'", (current, binding["session_id"]))
                    counts["failed"] += 1
                conn.commit()
            continue
        if str(lookup.get("session_id") or "") != str(binding["session_id"]):
            counts["deferred"] += 1
            continue
        with get_conn() as conn:
            execute(conn, "UPDATE agent_session_bindings SET state = 'active', activated_at = %s, absence_observed_at = NULL, provisioning_owner_id = NULL, provisioning_lease_expires_at = NULL WHERE session_id = %s AND state = 'provisioning'", (current, binding["session_id"]))
            conn.commit()
        counts["sessions_activated"] += 1
    for binding in runs:
        try:
            with reconcile_lookup_logging():
                lookup = node.lookup_run(str(binding["run_id"]))
        except AgentRuntimeNodeError as exc:
            if not (exc.reachable and exc.status_code == 404):
                counts["deferred"] += 1
                if exc.code in {"agent_runtime_node_unreachable", "agent_runtime_node_server_error"}:
                    log_runtime_run_deferred(logger, run_id=str(binding["run_id"]), turn_id=None,
                                             error_code=exc.code, state="projection_failed" if binding["state"] == "active" else str(binding["state"]))
                continue
            if binding.get("state") != "provisioning":
                if (exc.code == "agent_runtime_node_not_found" and
                    _close_missing_active_binding(run_id=str(binding["run_id"]),
                        session_id=str(binding["session_id"]), now=current)):
                    counts["failed"] += 1
                else:
                    counts["deferred"] += 1
                    log_runtime_run_deferred(logger, run_id=str(binding["run_id"]), turn_id=None,
                                             error_code=exc.code, state="missing")
                continue
            marker = binding.get("absence_observed_at")
            with get_conn() as conn:
                if marker is None:
                    execute(conn, "UPDATE agent_run_bindings SET absence_observed_at = %s WHERE run_id = %s AND state = 'provisioning'", (current, binding["run_id"]))
                    conn.commit()
                    continue
                if _now(marker) > current - timedelta(milliseconds=settings.agent_runtime_provisioning_timeout_ms):
                    counts["deferred"] += 1
                    continue
                attempts = int(binding.get("prepare_attempt_count") or 0)
                try:
                    body = (
                        prepare_body_loader(binding)
                        if prepare_body_loader is not None
                        else load_prepare_envelope(conn, binding)
                    )
                except AgentPrepareEnvelopeError:
                    execute(
                        conn,
                        "UPDATE agent_run_bindings SET state = 'failed', failed_at = %s WHERE run_id = %s AND state = 'provisioning'",
                        (current, binding["run_id"]),
                    )
                    delete_prepare_envelope(conn, run_id=str(binding["run_id"]))
                    conn.commit()
                    counts["failed"] += 1
                    continue
                if body is None:
                    execute(
                        conn,
                        "UPDATE agent_run_bindings SET state = 'failed', failed_at = %s WHERE run_id = %s AND state = 'provisioning'",
                        (current, binding["run_id"]),
                    )
                    delete_prepare_envelope(conn, run_id=str(binding["run_id"]))
                    conn.commit()
                    counts["failed"] += 1
                    continue
                if attempts < MAX_PREPARE_ATTEMPTS and body is not None:
                    expected_hash = canonical_domain_hash("prepare_request_hash", body)
                    if expected_hash != str(binding["prepare_request_hash"]):
                        raise AgentBindingError("agent_run_prepare_body_hash_mismatch")
                    owner = f"reconcile_{uuid.uuid4().hex}"
                    updated = fetch_one(
                        conn,
                        """
                        UPDATE agent_run_bindings
                        SET prepare_attempt_count = prepare_attempt_count + 1,
                            last_prepare_attempt_at = %s, absence_observed_at = NULL,
                            provisioning_owner_id = %s, provisioning_lease_expires_at = %s
                        WHERE run_id = %s AND state = 'provisioning' AND prepare_attempt_count = %s
                        RETURNING *
                        """,
                        (
                            current, owner,
                            current + timedelta(milliseconds=settings.agent_runtime_provisioning_timeout_ms),
                            binding["run_id"], attempts,
                        ),
                    )
                    conn.commit()
                    if updated is None:
                        counts["deferred"] += 1
                        continue
                    with get_conn() as grant_conn:
                        grant = rederive_active_grant_token(
                            grant_conn,
                            grant_id=str(binding["initial_grant_id"]),
                            now=current,
                        )
                    try:
                        lookup = node.prepare_run(
                            session_id=str(binding["session_id"]),
                            body=body,
                            grant_expires_at=str(grant["expires_at"]),
                        )
                    except AgentRuntimeNodeError:
                        counts["deferred"] += 1
                        continue
                    with get_conn() as activate_conn:
                        active = activate_run_binding(activate_conn, binding=updated, lookup=lookup, owner_id=owner, now=current)
                        delete_prepare_envelope(activate_conn, run_id=str(active["run_id"]))
                        activate_conn.commit()
                    binding = active
                    counts["runs_reprepared"] += 1
                elif attempts >= MAX_PREPARE_ATTEMPTS and _now(binding.get("last_prepare_attempt_at")) <= current - timedelta(milliseconds=settings.agent_runtime_provisioning_timeout_ms):
                    execute(conn, "UPDATE agent_run_bindings SET state = 'failed', failed_at = %s WHERE run_id = %s AND state = 'provisioning'", (current, binding["run_id"]))
                    delete_prepare_envelope(conn, run_id=str(binding["run_id"]))
                    conn.commit()
                    counts["failed"] += 1
                    continue
                else:
                    conn.commit()
                    counts["deferred"] += 1
                    continue
        if binding.get("state") == "provisioning":
            owner = str(binding.get("provisioning_owner_id") or "")
            with get_conn() as conn:
                active = activate_run_binding(conn, binding=binding, lookup=lookup, owner_id=owner, now=current)
                delete_prepare_envelope(conn, run_id=str(active["run_id"]))
                conn.commit()
            binding = active
            counts["runs_activated"] += 1
        if binding.get("state") != "active":
            continue
        clear_runtime_run_deferred(str(binding["run_id"]))
        engine_state = str(lookup.get("engine_state") or "")
        if engine_state == "terminal":
            # A terminal engine cannot be resumed. This is not a projection receipt.
            # Validate the returned identity before persisting a durable poll stop.
            if all(str(lookup.get(key) or "") == str(binding.get(key) or "")
                   and binding.get(key) for key in ("run_id", "session_id", "attempt_id")):
                with get_conn() as conn:
                    execute(conn, """UPDATE agent_run_bindings
                        SET terminal_confirmed_at=COALESCE(terminal_confirmed_at,%s),
                            started_at=COALESCE(started_at,%s)
                        WHERE run_id=%s AND session_id=%s AND attempt_id=%s AND state='active'
                          AND (start_lease_expires_at IS NULL OR start_lease_expires_at < %s)""",
                        (current, current, binding["run_id"], binding["session_id"], binding["attempt_id"], current))
                    conn.commit()
            continue
        if binding.get("started_at") is not None:
            if engine_state in {"terminal", "waiting_authorization", "suspended_manual"}:
                continue
            if lookup.get("controller_active") is True:
                continue
            recovery_owner = f"reconcile_resume_{uuid.uuid4().hex}"
            with get_conn() as conn:
                claimed = fetch_one(
                    conn,
                    """
                    UPDATE agent_run_bindings
                    SET start_owner_id = %s, start_lease_expires_at = %s
                    WHERE run_id = %s AND state = 'active' AND started_at IS NOT NULL
                      AND (start_owner_id IS NULL OR start_lease_expires_at < %s)
                    RETURNING run_id
                    """,
                    (
                        recovery_owner,
                        current + timedelta(milliseconds=settings.agent_runtime_start_timeout_ms),
                        binding["run_id"],
                        current,
                    ),
                )
                conn.commit()
            if claimed is None:
                counts["deferred"] += 1
                continue
            parent_id = str(binding["initial_grant_id"])
            reconciliation_mode = "authorized"
            try:
                with get_conn() as conn:
                    try:
                        resume_grant = rotate_resume_grant(
                            conn,
                            run_id=str(binding["run_id"]),
                            attempt_id=str(binding["attempt_id"]),
                            parent_grant_id=parent_id,
                            requested_resume_id=resume_request_id(
                                str(binding["run_id"]),
                                str(binding["attempt_id"]),
                                parent_id,
                            ),
                            now=current,
                        )
                    except AgentGrantError:
                        resume_grant = get_reconciliation_grant_state(
                            conn,
                            run_id=str(binding["run_id"]),
                            attempt_id=str(binding["attempt_id"]),
                            initial_grant_id=parent_id,
                            now=current,
                        )
                        reconciliation_mode = str(resume_grant["reconciliation_mode"])
                    conn.commit()
                resumed = node.start_run(
                    run_id=str(binding["run_id"]),
                    attempt_id=str(binding["attempt_id"]),
                    grant_id=str(resume_grant["grant_id"]),
                    grant_token=str(resume_grant.get("grant_token") or ""),
                    grant_expires_at=str(resume_grant["expires_at"]),
                    resume=True,
                    reconciliation_mode=reconciliation_mode,
                )
            except (AgentGrantError, AgentRuntimeNodeError):
                counts["deferred"] += 1
                continue
            with get_conn() as conn:
                execute(
                    conn,
                    """
                    UPDATE agent_run_bindings
                    SET start_owner_id = NULL, start_lease_expires_at = NULL
                    WHERE run_id = %s AND state = 'active' AND start_owner_id = %s
                    """,
                    (binding["run_id"], recovery_owner),
                )
                conn.commit()
            if reconciliation_mode == "receipt_only":
                counts["runs_receipt_reconciled"] += 1
            elif reconciliation_mode == "authorization_denied" or str(resumed.get("engine_state") or "") == "waiting_authorization":
                counts["runs_waiting_authorization"] += 1
            else:
                counts["runs_resumed"] += 1
            continue
        if engine_state != "prepared":
            with get_conn() as conn:
                execute(conn, "UPDATE agent_run_bindings SET started_at = COALESCE(started_at, %s) WHERE run_id = %s AND state = 'active'", (current, binding["run_id"]))
                conn.commit()
            counts["runs_started"] += 1
            continue
        start_owner = f"reconcile_start_{uuid.uuid4().hex}"
        with get_conn() as conn:
            claimed = fetch_one(
                conn,
                """
                UPDATE agent_run_bindings
                SET start_owner_id = %s, start_lease_expires_at = %s
                WHERE run_id = %s AND state = 'active' AND started_at IS NULL
                  AND (start_owner_id IS NULL OR start_lease_expires_at < %s)
                RETURNING run_id
                """,
                (
                    start_owner,
                    current + timedelta(milliseconds=settings.agent_runtime_start_timeout_ms),
                    binding["run_id"],
                    current,
                ),
            )
            conn.commit()
        if claimed is None:
            counts["deferred"] += 1
            continue
        try:
            with get_conn() as conn:
                parent_id = str(binding["initial_grant_id"])
                resume_id = resume_request_id(str(binding["run_id"]), str(binding["attempt_id"]), parent_id)
                child = rotate_resume_grant(
                    conn,
                    run_id=str(binding["run_id"]),
                    attempt_id=str(binding["attempt_id"]),
                    parent_grant_id=parent_id,
                    requested_resume_id=resume_id,
                    now=current,
                )
                conn.commit()
            node.start_run(
                run_id=str(binding["run_id"]),
                attempt_id=str(binding["attempt_id"]),
                grant_id=str(child["grant_id"]),
                grant_token=str(child["grant_token"]),
                grant_expires_at=str(child["expires_at"]),
                resume=True,
            )
        except (AgentGrantError, AgentRuntimeNodeError):
            counts["deferred"] += 1
            continue
        with get_conn() as conn:
            execute(
                conn,
                """
                UPDATE agent_run_bindings
                SET started_at = COALESCE(started_at, %s), start_owner_id = NULL, start_lease_expires_at = NULL
                WHERE run_id = %s AND state = 'active' AND start_owner_id = %s
                """,
                (current, binding["run_id"], start_owner),
            )
            conn.commit()
        counts["runs_started"] += 1
    return counts
