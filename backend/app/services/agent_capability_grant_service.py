"""Python-owned opaque CapabilityGrant issuance, verification, and resume rotation."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import secrets
import uuid
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_one
from app.services.agent_runtime_contracts import resume_request_id, validate_contract

_EFFECT_ORDER = {"read": 0, "draft_write": 1, "artifact_write": 2, "external_write": 3}


class AgentGrantError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _key(value: str | None = None) -> bytes:
    raw = (value if value is not None else get_settings().agent_runtime_grant_derivation_key).encode("utf-8")
    if len(raw) < 32:
        raise AgentGrantError("agent_grant_derivation_key_invalid")
    return raw


def _fingerprint(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:16]


def active_derivation_key_fingerprint(derivation_key: str | None = None) -> str:
    """Expose only the non-secret continuity marker used by readiness."""

    return _fingerprint(_key(derivation_key))


def _normalize_scope(
    *,
    subject_user_id: str,
    department_id: str,
    allowed_tools: list[str],
    resource_scope: dict[str, Any],
    max_effect: str,
) -> dict[str, Any]:
    tools = sorted({str(item or "").strip() for item in allowed_tools if str(item or "").strip()})
    resource_kind = str(resource_scope.get("resource_kind") or "")
    resource_ids = sorted(
        {str(item or "").strip() for item in resource_scope.get("resource_ids", []) if str(item or "").strip()}
    )
    if not subject_user_id or not department_id or not tools or not resource_ids:
        raise AgentGrantError("agent_grant_scope_invalid")
    if resource_kind not in {"authoring_draft", "effect_probe", "chat_session"} or max_effect not in _EFFECT_ORDER:
        raise AgentGrantError("agent_grant_scope_invalid")
    if resource_kind == "chat_session" and len(resource_ids) != 1:
        raise AgentGrantError("agent_grant_scope_invalid")
    return {
        "subject_user_id": subject_user_id,
        "department_id": department_id,
        "allowed_tools": tools,
        "resource_scope": {"resource_kind": resource_kind, "resource_ids": resource_ids},
        "max_effect": max_effect,
    }


def _scope_hash(scope: dict[str, Any]) -> str:
    encoded = json.dumps(scope, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _token(key: bytes, *, grant_id: str, scope_hash: str, token_nonce: str, expires_at: datetime) -> str:
    message = json.dumps(
        {
            "expires_at": _iso(expires_at),
            "grant_id": grant_id,
            "scope_hash": scope_hash,
            "token_nonce": token_nonce,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode("ascii").rstrip("=")


def _row_payload(row: dict[str, Any], token: str) -> dict[str, Any]:
    payload = {
        "schema_version": "agent-runtime.v1",
        "grant_id": str(row["grant_id"]),
        "grant_token": token,
        "parent_grant_id": row.get("parent_grant_id"),
        "resume_request_id": row.get("resume_request_id"),
        "token_nonce": str(row["token_nonce"]),
        "scope_hash": str(row["scope_hash"]),
        "derivation_key_fingerprint": str(row["derivation_key_fingerprint"]),
        "subject_user_id": str(row["subject_user_id"]),
        "department_id": str(row["department_id"]),
        "allowed_tools": list(row.get("allowed_tools") or []),
        "resource_scope": dict(row.get("resource_scope") or {}),
        "max_effect": str(row["max_effect"]),
        "issued_at": _iso(row["issued_at"]),
        "expires_at": _iso(row["expires_at"]),
        "revoked_at": _iso(row.get("revoked_at")),
        "superseded_at": _iso(row.get("superseded_at")),
    }
    validate_contract("capability-grant.schema.json", payload)
    return payload


def _rederive(row: dict[str, Any], *, derivation_key: str | None = None) -> str:
    key = _key(derivation_key)
    if not hmac.compare_digest(_fingerprint(key), str(row.get("derivation_key_fingerprint") or "")):
        raise AgentGrantError("agent_grant_rederivation_mismatch")
    token = _token(
        key,
        grant_id=str(row["grant_id"]),
        scope_hash=str(row["scope_hash"]),
        token_nonce=str(row["token_nonce"]),
        expires_at=row["expires_at"],
    )
    if not hmac.compare_digest(hashlib.sha256(token.encode("utf-8")).hexdigest(), str(row["grant_token_hash"])):
        raise AgentGrantError("agent_grant_rederivation_mismatch")
    return token


def issue_grant(
    conn,
    *,
    subject_user_id: str,
    department_id: str,
    allowed_tools: list[str],
    resource_scope: dict[str, Any],
    max_effect: str,
    expires_at: datetime,
    now: datetime | None = None,
    parent_grant_id: str | None = None,
    resume_request: str | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    issued_at = _utc(now)
    expiry = _utc(expires_at)
    if expiry <= issued_at:
        raise AgentGrantError("agent_grant_expiry_invalid")
    scope = _normalize_scope(
        subject_user_id=subject_user_id,
        department_id=department_id,
        allowed_tools=allowed_tools,
        resource_scope=resource_scope,
        max_effect=max_effect,
    )
    key = _key(derivation_key)
    grant_id = f"grant_{uuid.uuid4().hex}"
    nonce = secrets.token_urlsafe(24)
    scope_hash = _scope_hash(scope)
    token = _token(key, grant_id=grant_id, scope_hash=scope_hash, token_nonce=nonce, expires_at=expiry)
    row = fetch_one(
        conn,
        """
        INSERT INTO capability_grants (
          grant_id, parent_grant_id, resume_request_id, token_nonce, scope_hash,
          grant_token_hash, derivation_key_fingerprint, subject_user_id, department_id,
          allowed_tools, resource_scope, max_effect, issued_at, expires_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s
        )
        RETURNING *
        """,
        (
            grant_id,
            parent_grant_id,
            resume_request,
            nonce,
            scope_hash,
            hashlib.sha256(token.encode("utf-8")).hexdigest(),
            _fingerprint(key),
            scope["subject_user_id"],
            scope["department_id"],
            json.dumps(scope["allowed_tools"]),
            json.dumps(scope["resource_scope"]),
            scope["max_effect"],
            issued_at,
            expiry,
        ),
    )
    if row is None:
        raise AgentGrantError("agent_grant_insert_failed")
    return _row_payload(row, token)


def verify_model_grant(
    conn,
    *,
    run_id: str,
    session_id: str,
    attempt_id: str,
    grant_id: str,
    grant_token: str,
    now: datetime | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        WITH RECURSIVE grant_lineage AS (
          SELECT grant_id, parent_grant_id FROM capability_grants WHERE grant_id = %s
          UNION ALL
          SELECT parent.grant_id, parent.parent_grant_id
          FROM capability_grants parent
          JOIN grant_lineage child ON child.parent_grant_id = parent.grant_id
        )
        SELECT g.*, r.operation_id, r.attempt_id, r.session_id,
               s.subject_user_id AS binding_user_id, s.department_id AS binding_department_id,
               s.resource_kind, s.resource_id, s.runtime_profile, s.state AS session_state,
               r.state AS run_state
        FROM capability_grants g
        JOIN agent_run_bindings r ON r.run_id = %s AND r.session_id = %s
        JOIN agent_session_bindings s ON s.session_id = r.session_id
        WHERE g.grant_id = %s
          AND EXISTS (SELECT 1 FROM grant_lineage WHERE grant_id = r.initial_grant_id)
          AND NOT EXISTS (
            SELECT 1 FROM grant_lineage lineage
            JOIN capability_grants ancestor ON ancestor.grant_id = lineage.grant_id
            WHERE ancestor.revoked_at IS NOT NULL
          )
        """,
        (grant_id, run_id, session_id, grant_id),
    )
    if row is None:
        raise AgentGrantError("agent_grant_invalid")
    if row.get("run_state") != "active" or row.get("session_state") != "active":
        raise AgentGrantError("agent_grant_binding_inactive")
    if str(row.get("attempt_id") or "") != attempt_id:
        raise AgentGrantError("agent_grant_attempt_mismatch")
    if row.get("revoked_at") is not None or row.get("superseded_at") is not None or _utc(row["expires_at"]) <= _utc(now):
        raise AgentGrantError("agent_grant_inactive")
    scope = dict(row.get("resource_scope") or {})
    if (
        str(row.get("subject_user_id")) != str(row.get("binding_user_id"))
        or str(row.get("department_id")) != str(row.get("binding_department_id"))
        or str(scope.get("resource_kind")) != str(row.get("resource_kind"))
        or str(row.get("resource_id")) not in set(scope.get("resource_ids") or [])
    ):
        raise AgentGrantError("agent_grant_scope_mismatch")
    expected = _rederive(row, derivation_key=derivation_key)
    if not hmac.compare_digest(expected, grant_token):
        raise AgentGrantError("agent_grant_token_invalid")
    return row


def verify_tool_grant(
    conn,
    *,
    run_id: str,
    attempt_id: str,
    grant_id: str,
    grant_token: str,
    tool_name: str,
    resource_kind: str,
    resource_id: str,
    required_effect: str,
    now: datetime | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    """Verify one new governed tool effect against Python-owned truth."""

    binding = fetch_one(
        conn,
        "SELECT session_id FROM agent_run_bindings WHERE run_id = %s",
        (run_id,),
    )
    if binding is None:
        raise AgentGrantError("agent_grant_invalid")
    row = verify_model_grant(
        conn,
        run_id=run_id,
        session_id=str(binding["session_id"]),
        attempt_id=attempt_id,
        grant_id=grant_id,
        grant_token=grant_token,
        now=now,
        derivation_key=derivation_key,
    )
    allowed_tools = {str(item) for item in (row.get("allowed_tools") or [])}
    scope = dict(row.get("resource_scope") or {})
    max_effect = str(row.get("max_effect") or "")
    if tool_name not in allowed_tools:
        raise AgentGrantError("agent_grant_tool_forbidden")
    if required_effect not in _EFFECT_ORDER or _EFFECT_ORDER.get(max_effect, -1) < _EFFECT_ORDER[required_effect]:
        raise AgentGrantError("agent_grant_effect_forbidden")
    if (
        str(scope.get("resource_kind") or "") != resource_kind
        or resource_id not in {str(item) for item in (scope.get("resource_ids") or [])}
        or str(row.get("resource_kind") or "") != resource_kind
        or str(row.get("resource_id") or "") != resource_id
    ):
        raise AgentGrantError("agent_grant_resource_forbidden")
    return row


def rederive_active_grant_token(
    conn,
    *,
    grant_id: str,
    now: datetime | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM capability_grants WHERE grant_id = %s", (grant_id,))
    if row is None:
        raise AgentGrantError("agent_grant_invalid")
    if row.get("revoked_at") is not None or row.get("superseded_at") is not None or _utc(row["expires_at"]) <= _utc(now):
        raise AgentGrantError("agent_grant_inactive")
    return _row_payload(row, _rederive(row, derivation_key=derivation_key))


def get_grant_parameters(conn, *, grant_id: str) -> dict[str, Any]:
    """Return immutable idempotency inputs without requiring an active token."""

    row = fetch_one(conn, "SELECT * FROM capability_grants WHERE grant_id = %s", (grant_id,))
    if row is None:
        raise AgentGrantError("agent_grant_invalid")
    return {
        "grant_id": str(row["grant_id"]),
        "allowed_tools": list(row.get("allowed_tools") or []),
        "resource_scope": dict(row.get("resource_scope") or {}),
        "max_effect": str(row["max_effect"]),
        "expires_at": _iso(row["expires_at"]),
    }


def get_reconciliation_grant_state(
    conn,
    *,
    run_id: str,
    attempt_id: str,
    initial_grant_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Classify a failed resume rotation without deriving or returning a token."""

    row = fetch_one(
        conn,
        """
        WITH RECURSIVE grant_lineage AS (
          SELECT root.*, 0 AS depth
          FROM capability_grants root
          WHERE root.grant_id = %s
          UNION ALL
          SELECT child.*, parent.depth + 1
          FROM capability_grants child
          JOIN grant_lineage parent ON child.parent_grant_id = parent.grant_id
        ), classified AS (
          SELECT grant_lineage.*,
                 bool_or(revoked_at IS NOT NULL) OVER () AS lineage_revoked
          FROM grant_lineage
        )
        SELECT classified.*, run.state AS run_state, session.state AS session_state
        FROM classified
        JOIN agent_run_bindings run
          ON run.run_id = %s AND run.attempt_id = %s AND run.initial_grant_id = %s
        JOIN agent_session_bindings session ON session.session_id = run.session_id
        ORDER BY classified.depth DESC
        LIMIT 1
        """,
        (initial_grant_id, run_id, attempt_id, initial_grant_id),
    )
    if row is None:
        raise AgentGrantError("agent_resume_authorization_denied")
    expired = _utc(row["expires_at"]) <= _utc(now)
    receipt_only = (
        expired
        and not bool(row.get("lineage_revoked"))
        and row.get("run_state") == "active"
        and row.get("session_state") == "active"
    )
    return {
        "grant_id": str(row["grant_id"]),
        "expires_at": _iso(row["expires_at"]),
        "reconciliation_mode": "receipt_only" if receipt_only else "authorization_denied",
    }


def rotate_resume_grant(
    conn,
    *,
    run_id: str,
    attempt_id: str,
    parent_grant_id: str,
    requested_resume_id: str,
    now: datetime | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    expected_resume_id = resume_request_id(run_id, attempt_id, parent_grant_id)
    if requested_resume_id != expected_resume_id:
        raise AgentGrantError("agent_resume_request_id_mismatch")
    existing = fetch_one(
        conn,
        """
        WITH RECURSIVE grant_lineage AS (
          SELECT grant_id, parent_grant_id FROM capability_grants WHERE resume_request_id = %s
          UNION ALL
          SELECT parent.grant_id, parent.parent_grant_id
          FROM capability_grants parent
          JOIN grant_lineage child ON child.parent_grant_id = parent.grant_id
        )
        SELECT child.*, r.state AS run_state, s.state AS session_state,
               EXISTS (
                 SELECT 1 FROM grant_lineage lineage
                 JOIN capability_grants ancestor ON ancestor.grant_id = lineage.grant_id
                 WHERE ancestor.revoked_at IS NOT NULL
               ) AS ancestor_revoked
        FROM capability_grants child
        JOIN agent_run_bindings r ON r.run_id = %s AND r.attempt_id = %s
        JOIN agent_session_bindings s ON s.session_id = r.session_id
        WHERE child.resume_request_id = %s
          AND EXISTS (SELECT 1 FROM grant_lineage WHERE grant_id = r.initial_grant_id)
        """,
        (requested_resume_id, run_id, attempt_id, requested_resume_id),
    )
    if existing is not None:
        if str(existing.get("parent_grant_id") or "") != parent_grant_id:
            raise AgentGrantError("agent_resume_request_conflict")
        if (
            existing.get("revoked_at") is not None
            or existing.get("superseded_at") is not None
            or _utc(existing["expires_at"]) <= _utc(now)
            or existing.get("run_state") != "active"
            or existing.get("session_state") != "active"
            or bool(existing.get("ancestor_revoked"))
        ):
            raise AgentGrantError("agent_resume_authorization_denied")
        return _row_payload(existing, _rederive(existing, derivation_key=derivation_key))
    parent = fetch_one(
        conn,
        """
        WITH RECURSIVE grant_lineage AS (
          SELECT grant_id, parent_grant_id FROM capability_grants WHERE grant_id = %s
          UNION ALL
          SELECT ancestor.grant_id, ancestor.parent_grant_id
          FROM capability_grants ancestor
          JOIN grant_lineage child ON child.parent_grant_id = ancestor.grant_id
        )
        SELECT g.*, r.session_id, r.attempt_id, r.state AS run_state,
               s.state AS session_state, s.subject_user_id AS binding_user_id,
               s.department_id AS binding_department_id, s.resource_kind, s.resource_id,
               EXISTS (
                 SELECT 1 FROM grant_lineage lineage
                 JOIN capability_grants ancestor ON ancestor.grant_id = lineage.grant_id
                 WHERE ancestor.revoked_at IS NOT NULL
               ) AS ancestor_revoked
        FROM capability_grants g
        JOIN agent_run_bindings r ON r.run_id = %s
        JOIN agent_session_bindings s ON s.session_id = r.session_id
        WHERE g.grant_id = %s
          AND EXISTS (SELECT 1 FROM grant_lineage WHERE grant_id = r.initial_grant_id)
        FOR UPDATE OF g
        """,
        (parent_grant_id, run_id, parent_grant_id),
    )
    current = _utc(now)
    if parent is None or parent.get("run_state") != "active" or parent.get("session_state") != "active":
        raise AgentGrantError("agent_resume_authorization_denied")
    if str(parent.get("attempt_id") or "") != attempt_id:
        raise AgentGrantError("agent_resume_authorization_denied")
    if parent.get("superseded_at") is not None and parent.get("revoked_at") is None and not bool(parent.get("ancestor_revoked")):
        replay = fetch_one(
            conn,
            "SELECT * FROM capability_grants WHERE resume_request_id = %s AND parent_grant_id = %s",
            (requested_resume_id, parent_grant_id),
        )
        if (
            replay is not None
            and replay.get("revoked_at") is None
            and replay.get("superseded_at") is None
            and _utc(replay["expires_at"]) > current
        ):
            return _row_payload(replay, _rederive(replay, derivation_key=derivation_key))
    if (
        parent.get("revoked_at") is not None
        or parent.get("superseded_at") is not None
        or bool(parent.get("ancestor_revoked"))
        or _utc(parent["expires_at"]) <= current
    ):
        raise AgentGrantError("agent_resume_authorization_denied")
    scope = dict(parent.get("resource_scope") or {})
    if (
        str(parent.get("subject_user_id")) != str(parent.get("binding_user_id"))
        or str(parent.get("department_id")) != str(parent.get("binding_department_id"))
        or str(scope.get("resource_kind")) != str(parent.get("resource_kind"))
        or str(parent.get("resource_id")) not in set(scope.get("resource_ids") or [])
    ):
        raise AgentGrantError("agent_resume_authorization_denied")
    child = issue_grant(
        conn,
        subject_user_id=str(parent["subject_user_id"]),
        department_id=str(parent["department_id"]),
        allowed_tools=list(parent.get("allowed_tools") or []),
        resource_scope=scope,
        max_effect=str(parent["max_effect"]),
        expires_at=parent["expires_at"],
        now=current,
        parent_grant_id=parent_grant_id,
        resume_request=requested_resume_id,
        derivation_key=derivation_key,
    )
    execute(
        conn,
        """
        UPDATE capability_grants
        SET superseded_at = %s
        WHERE grant_id = %s AND revoked_at IS NULL AND superseded_at IS NULL AND expires_at > %s
        """,
        (current, parent_grant_id, current),
    )
    return child
