from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg.errors import UniqueViolation

from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso
from app.services.external_skill_exposure_admin_service import list_admin_exposures
from app.services.external_skill_facade_admin_runtime_service import list_external_skill_runs
from app.services.external_skill_facade_admin_service import (
    FACADE_USER_ID_PREFIX,
    facade_user_id_for_tenant,
    facade_username_for_tenant,
    generate_external_api_key,
    ensure_facade_user,
)


TENANT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MUTABLE_TENANT_STATUSES = {"active", "disabled"}
DEFAULT_ALLOWED_MODES = ["production", "sandbox"]
DEFAULT_SCOPES = ["runs:create", "runs:read", "runs:cancel"]


class ExternalTenantAdminError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return default


def _required_tenant_id(raw: Any) -> str:
    value = str(raw or "").strip()
    if not TENANT_ID_RE.fullmatch(value):
        raise ExternalTenantAdminError(
            400,
            "INVALID_TENANT_ID",
            "tenant_id must use lowercase letters, numbers, underscores, or hyphens, and be at most 64 characters.",
        )
    return value


def _optional_status(raw: Any, *, default: str = "active") -> str:
    value = str(raw or default).strip().lower()
    if value not in MUTABLE_TENANT_STATUSES:
        raise ExternalTenantAdminError(
            400,
            "INVALID_TENANT_STATUS",
            "tenant status must be active or disabled.",
        )
    return value


def _optional_text(raw: Any, *, default: str = "") -> str:
    value = str(raw or "").strip()
    return value or default


def _error_code_from_json(raw: Any) -> str | None:
    data = _loads_json(raw, None)
    if not isinstance(data, dict):
        return None
    code = str(data.get("code") or "").strip()
    return code or None


def _key_projection(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "api_key_id": row.get("api_key_id"),
        "key_prefix": row.get("key_prefix"),
        "display_name": row.get("display_name"),
        "status": row.get("status"),
        "created_at": row.get("created_at"),
        "revoked_at": row.get("revoked_at"),
        "last_used_at": row.get("last_used_at"),
    }


def _tenant_summary_from_row(row: dict[str, Any]) -> dict[str, Any]:
    tenant_id = str(row.get("tenant_id") or "")
    last_error_code = _error_code_from_json(row.get("last_error_json"))
    return {
        "tenant_id": tenant_id,
        "tenant_name": row.get("tenant_name"),
        "status": row.get("status"),
        "metadata": _loads_json(row.get("metadata_json"), {}),
        "facade_user_id": row.get("facade_user_id") or facade_user_id_for_tenant(tenant_id),
        "facade_username": row.get("facade_username") or facade_username_for_tenant(tenant_id),
        "facade_user_active": bool(row.get("facade_user_active")) if row.get("facade_user_id") else False,
        "facade_user_exists": bool(row.get("facade_user_id")),
        "active_key_prefix": row.get("active_key_prefix"),
        "active_key_count": int(row.get("active_key_count") or 0),
        "active_exposure_count": int(row.get("active_exposure_count") or 0),
        "run_count_30d": int(row.get("run_count_30d") or 0),
        "last_run_at": row.get("last_run_at"),
        "last_error_code": last_error_code,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _tenant_summary_sql(extra_where: str = "") -> str:
    where = f"WHERE {extra_where}" if extra_where else ""
    return f"""
        SELECT t.tenant_id, t.tenant_name, t.status, t.metadata_json,
               t.created_at, t.updated_at,
               u.user_id AS facade_user_id,
               u.username AS facade_username,
               u.is_active AS facade_user_active,
               (
                   SELECT k.key_prefix
                   FROM external_api_keys k
                   WHERE k.tenant_id = t.tenant_id
                     AND k.status = 'active'
                   ORDER BY k.created_at DESC
                   LIMIT 1
               ) AS active_key_prefix,
               (
                   SELECT COUNT(*)
                   FROM external_api_keys k
                   WHERE k.tenant_id = t.tenant_id
                     AND k.status = 'active'
               ) AS active_key_count,
               (
                   SELECT COUNT(*)
                   FROM external_skill_exposures e
                   WHERE e.tenant_id = t.tenant_id
                     AND e.status = 'active'
               ) AS active_exposure_count,
               (
                   SELECT COUNT(*)
                   FROM external_skill_runs r
                   WHERE r.tenant_id = t.tenant_id
                     AND r.created_at >= %s
               ) AS run_count_30d,
               (
                   SELECT r.created_at
                   FROM external_skill_runs r
                   WHERE r.tenant_id = t.tenant_id
                   ORDER BY r.created_at DESC, r.external_run_id DESC
                   LIMIT 1
               ) AS last_run_at,
               (
                   SELECT r.error_json
                   FROM external_skill_runs r
                   WHERE r.tenant_id = t.tenant_id
                     AND r.status = 'failed'
                   ORDER BY r.created_at DESC, r.external_run_id DESC
                   LIMIT 1
               ) AS last_error_json
        FROM external_tenants t
        LEFT JOIN users u ON u.user_id = CONCAT('{FACADE_USER_ID_PREFIX}', t.tenant_id)
        {where}
    """


def _load_tenant_row(conn: Any, tenant_id: str) -> dict[str, Any]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    row = fetch_one(
        conn,
        _tenant_summary_sql("t.tenant_id = %s"),
        (cutoff, tenant_id),
    )
    if not row:
        raise ExternalTenantAdminError(404, "EXTERNAL_TENANT_NOT_FOUND", "external tenant not found")
    return row


def _load_tenant_summary(conn: Any, tenant_id: str) -> dict[str, Any]:
    return _tenant_summary_from_row(_load_tenant_row(conn, tenant_id))


def list_external_tenants(
    conn: Any,
    *,
    status: str | None = None,
    search: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = [datetime.now(timezone.utc) - timedelta(days=30)]
    if status:
        value = str(status or "").strip().lower()
        if value not in MUTABLE_TENANT_STATUSES:
            raise ExternalTenantAdminError(400, "INVALID_TENANT_STATUS", "tenant status must be active or disabled.")
        clauses.append("t.status = %s")
        params.append(value)
    if search:
        pattern = f"%{str(search).strip()}%"
        clauses.append("(t.tenant_id ILIKE %s OR t.tenant_name ILIKE %s)")
        params.extend([pattern, pattern])
    safe_limit = max(1, min(int(limit or 100), 100))
    sql = _tenant_summary_sql(" AND ".join(clauses))
    rows = fetch_all(
        conn,
        f"""
        {sql}
        ORDER BY t.updated_at DESC, t.tenant_id ASC
        LIMIT %s
        """,
        tuple(params + [safe_limit]),
    )
    return {"tenants": [_tenant_summary_from_row(row) for row in rows], "count": len(rows), "limit": safe_limit}


def _tenant_exists(conn: Any, tenant_id: str) -> bool:
    row = fetch_one(conn, "SELECT tenant_id FROM external_tenants WHERE tenant_id = %s", (tenant_id,))
    return bool(row)


def _lock_tenant(conn: Any, tenant_id: str) -> None:
    fetch_one(
        conn,
        "SELECT tenant_id FROM external_tenants WHERE tenant_id = %s FOR UPDATE",
        (tenant_id,),
    )


def _active_key_row(conn: Any, tenant_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT api_key_id, tenant_id, key_prefix, display_name, status,
               created_at, revoked_at, last_used_at
        FROM external_api_keys
        WHERE tenant_id = %s
          AND status = 'active'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (tenant_id,),
    )
    return dict(row) if row else None


def _create_active_key(conn: Any, *, tenant_id: str, display_name: str) -> dict[str, Any]:
    plain_key, key_prefix, key_hash = generate_external_api_key()
    api_key_id = str(uuid.uuid4())
    now = utc_now_iso()
    fetch_one(
        conn,
        """
        INSERT INTO external_api_keys(
            api_key_id, tenant_id, key_prefix, key_hash, display_name,
            status, allowed_modes_json, scopes_json, created_at
        )
        VALUES (%s, %s, %s, %s, %s, 'active', %s, %s, %s)
        RETURNING api_key_id
        """,
        (
            api_key_id,
            tenant_id,
            key_prefix,
            key_hash,
            display_name,
            dumps_json(DEFAULT_ALLOWED_MODES),
            dumps_json(DEFAULT_SCOPES),
            now,
        ),
    )
    return {
        "api_key_id": api_key_id,
        "key_prefix": key_prefix,
        "plaintext_key": plain_key,
        "display_once": True,
        "reused_existing": False,
    }


def _get_or_create_active_key(conn: Any, *, tenant_id: str, display_name: str) -> dict[str, Any]:
    _lock_tenant(conn, tenant_id)
    existing = _active_key_row(conn, tenant_id)
    if existing:
        return {
            "api_key_id": existing.get("api_key_id"),
            "key_prefix": existing.get("key_prefix"),
            "plaintext_key": None,
            "display_once": False,
            "reused_existing": True,
        }
    return _create_active_key(conn, tenant_id=tenant_id, display_name=display_name)


def create_external_tenant(
    conn: Any,
    payload: dict[str, Any],
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    tenant_id = _required_tenant_id(payload.get("tenant_id"))
    if _tenant_exists(conn, tenant_id):
        raise ExternalTenantAdminError(
            409,
            "EXTERNAL_TENANT_ALREADY_EXISTS",
            "external tenant already exists; use PATCH to modify it.",
        )
    tenant_name = _optional_text(payload.get("tenant_name"), default=tenant_id)
    status = _optional_status(payload.get("status"), default="active")
    department = _optional_text(payload.get("department"), default="external")
    ensure_user = bool(payload.get("ensure_facade_user", True))
    generate_key = bool(payload.get("generate_api_key", True))
    now = utc_now_iso()
    try:
        execute(
            conn,
            """
            INSERT INTO external_tenants(tenant_id, tenant_name, status, metadata_json, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                tenant_id,
                tenant_name,
                status,
                dumps_json({"created_by": actor_user_id}),
                now,
                now,
            ),
        )
    except UniqueViolation as exc:
        raise ExternalTenantAdminError(
            409,
            "EXTERNAL_TENANT_ALREADY_EXISTS",
            "external tenant already exists; use PATCH to modify it.",
        ) from exc
    if ensure_user:
        ensure_facade_user(conn, tenant_id=tenant_id, department=department, is_active=True)
    api_key = (
        _get_or_create_active_key(conn, tenant_id=tenant_id, display_name=f"{tenant_id} external API key")
        if generate_key
        else None
    )
    return {"tenant": _load_tenant_summary(conn, tenant_id), "api_key": api_key}


def get_external_tenant(
    conn: Any, tenant_id: str, *, archived: bool = False, admin_user_id: str | None = None,
) -> dict[str, Any]:
    tenant_id = _required_tenant_id(tenant_id)
    tenant = _load_tenant_summary(conn, tenant_id)
    keys = fetch_all(
        conn,
        """
        SELECT api_key_id, key_prefix, display_name, status,
               created_at, revoked_at, last_used_at
        FROM external_api_keys
        WHERE tenant_id = %s
        ORDER BY created_at DESC
        LIMIT 20
        """,
        (tenant_id,),
    )
    exposures = list_admin_exposures(conn, tenant_id=tenant_id).get("exposures") or []
    runs = list_external_skill_runs(conn, tenant_id=tenant_id, limit=20, archived=archived, admin_user_id=admin_user_id)
    return {
        "tenant": tenant,
        "api_keys": [_key_projection(row) for row in keys],
        "exposures": exposures,
        "runs": runs.get("runs") or [],
        "run_count": runs.get("count", 0),
        "run_limit": runs.get("limit", 20),
    }


def update_external_tenant(
    conn: Any,
    tenant_id: str,
    payload: dict[str, Any],
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    tenant_id = _required_tenant_id(tenant_id)
    _load_tenant_row(conn, tenant_id)
    updates: list[str] = []
    params: list[Any] = []
    if "tenant_name" in payload:
        tenant_name = _optional_text(payload.get("tenant_name"), default=tenant_id)
        updates.append("tenant_name = %s")
        params.append(tenant_name)
    if "status" in payload:
        status = _optional_status(payload.get("status"))
        updates.append("status = %s")
        params.append(status)
    if not updates:
        return {"tenant": _load_tenant_summary(conn, tenant_id)}
    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(tenant_id)
    execute(
        conn,
        f"""
        UPDATE external_tenants
        SET {", ".join(updates)}
        WHERE tenant_id = %s
        """,
        tuple(params),
    )
    return {"tenant": _load_tenant_summary(conn, tenant_id), "updated_by": actor_user_id}


def ensure_external_tenant_facade_user(
    conn: Any,
    tenant_id: str,
    *,
    department: str | None = None,
) -> dict[str, Any]:
    tenant_id = _required_tenant_id(tenant_id)
    tenant = _load_tenant_summary(conn, tenant_id)
    if str(tenant.get("status") or "") != "active":
        raise ExternalTenantAdminError(409, "TENANT_NOT_ACTIVE", "tenant must be active before enabling facade user.")
    ensure_facade_user(
        conn,
        tenant_id=tenant_id,
        department=_optional_text(department, default="external"),
        is_active=True,
    )
    return {"tenant": _load_tenant_summary(conn, tenant_id)}


def rotate_external_tenant_key(
    conn: Any,
    tenant_id: str,
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    tenant_id = _required_tenant_id(tenant_id)
    _load_tenant_row(conn, tenant_id)
    _lock_tenant(conn, tenant_id)
    now = utc_now_iso()
    execute(
        conn,
        """
        UPDATE external_api_keys
        SET status = 'revoked',
            revoked_at = %s
        WHERE tenant_id = %s
          AND status = 'active'
        """,
        (now, tenant_id),
    )
    api_key = _create_active_key(
        conn,
        tenant_id=tenant_id,
        display_name=f"tenant key rotated by {actor_user_id}",
    )
    return {"tenant": _load_tenant_summary(conn, tenant_id), "api_key": api_key}
