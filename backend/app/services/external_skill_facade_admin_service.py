"""Admin-side helpers for the External Skill Facade V0 schema.

PR1 deliberately ships only validation/seed utilities. Runtime adapters,
worker claiming, and tenant-facing APIs are added in later PRs.
"""
from __future__ import annotations

import re
import secrets
import hashlib
from typing import Any

from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.services.auth_service import hash_password
from app.services.skill_runtime_policy import resolve_runtime_policy


EXTERNAL_FACADE_SOURCE_CHANNEL = "external_facade"
FACADE_USER_ID_PREFIX = "external_facade:"
EXTERNAL_FACADE_ADAPTER_KINDS = frozenset(
    {
        "case_review_pdf",
        "clinical_table_batch",
        "clinical_prescription_review",
        "general_json_skill",
        "general_file_skill",
    }
)
EXTERNAL_SKILL_ID_RE = re.compile(r"^[a-z0-9_]+\.v[0-9]+$")
_MAX_EXTERNAL_SKILL_ID_LENGTH = 64


def hash_external_api_key(raw_key: str) -> str:
    value = str(raw_key or "").strip()
    if not value:
        raise ValueError("EXTERNAL_API_KEY_REQUIRED")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_external_api_key() -> tuple[str, str, str]:
    """Return (plain_key, key_prefix, key_hash) without persisting raw key."""
    plain_key = f"esk_{secrets.token_urlsafe(32)}"
    key_prefix = plain_key[:16]
    return plain_key, key_prefix, hash_external_api_key(plain_key)


def validate_external_skill_id(external_skill_id: str) -> str:
    value = str(external_skill_id or "").strip()
    if len(value) > _MAX_EXTERNAL_SKILL_ID_LENGTH or not EXTERNAL_SKILL_ID_RE.fullmatch(value):
        raise ValueError("INVALID_EXTERNAL_SKILL_ID")
    return value


def validate_adapter_kind(adapter_kind: str) -> str:
    value = str(adapter_kind or "").strip()
    if value not in EXTERNAL_FACADE_ADAPTER_KINDS:
        raise ValueError("UNKNOWN_ADAPTER_KIND")
    return value


def validate_runtime_options_no_internal_keys(runtime_options: dict[str, Any] | None) -> dict[str, Any]:
    options = dict(runtime_options or {})
    forbidden = [key for key in options if str(key).startswith("_")]
    if forbidden:
        raise ValueError("FORBIDDEN_INTERNAL_RUNTIME_OPTION")
    return options


def facade_user_id_for_tenant(tenant_id: str) -> str:
    value = str(tenant_id or "").strip()
    if not value:
        raise ValueError("TENANT_ID_REQUIRED")
    return f"{FACADE_USER_ID_PREFIX}{value}"


def facade_username_for_tenant(tenant_id: str) -> str:
    value = str(tenant_id or "").strip().lower()
    slug = re.sub(r"[^a-z0-9_]+", "_", value).strip("_")
    if not slug:
        raise ValueError("TENANT_ID_REQUIRED")
    return f"external_facade_{slug}"[:150]


def ensure_facade_user(
    conn: Any,
    *,
    tenant_id: str,
    department: str | None = None,
    is_active: bool = False,
) -> str:
    """Create or update the non-admin synthetic user used by a facade tenant."""
    user_id = facade_user_id_for_tenant(tenant_id)
    username = facade_username_for_tenant(tenant_id)
    now = utc_now_iso()
    row = fetch_one(
        conn,
        """
        INSERT INTO users(
            user_id, username, display_name, email, password_hash, role,
            access_profile, department, is_active, created_at, updated_at
        )
        VALUES (%s, %s, %s, NULL, %s, 'member', 'standard', %s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE
        SET role = 'member',
            access_profile = 'standard',
            department = EXCLUDED.department,
            is_active = EXCLUDED.is_active,
            updated_at = EXCLUDED.updated_at
        RETURNING user_id
        """,
        (
            user_id,
            username,
            f"External Facade {tenant_id}",
            hash_password(secrets.token_urlsafe(32)),
            department,
            is_active,
            now,
            now,
        ),
    )
    return str((row or {}).get("user_id") or user_id)


def validate_facade_user(conn: Any, facade_user_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT user_id, username, role, access_profile, department, is_active
        FROM users
        WHERE user_id = %s
        """,
        (facade_user_id,),
    )
    if not row:
        raise ValueError("FACADE_USER_NOT_FOUND")
    if str(row.get("role") or "").lower() == "admin":
        raise ValueError("FACADE_USER_ADMIN_FORBIDDEN")
    return dict(row)


def validate_general_skill_install_gate(conn: Any, *, skill_id: str, facade_user_id: str) -> dict[str, Any]:
    decision = resolve_runtime_policy(
        conn,
        skill_id,
        user_id=facade_user_id,
        is_admin=False,
        purpose="external_facade_admin_gate",
        require_general=True,
        fetch_one_fn=fetch_one,
        fetch_all_fn=fetch_all,
    )
    if not decision.get("can_run"):
        raise ValueError("SKILL_INSTALL_REQUIRED")
    return {
        "installed_skill_id": skill_id,
        "installed_version_id": decision.get("version_id"),
        "status": "active",
        "relationship": decision.get("relationship"),
        "effective_install_source": decision.get("effective_install_source"),
    }
