from __future__ import annotations

import secrets
from collections.abc import Generator
from typing import Optional

import psycopg
from fastapi import Depends, Header, HTTPException, Request

from app.core.config import get_settings
from app.core.database import execute, get_pool, utc_now_iso
from app.core.request_transaction import REQUEST_DB_CONNECTIONS
from app.schemas.auth import CurrentUser
from app.services.auth_service import normalize_access_profile


# Keep the local no-token browser identity stable. Historical local chat
# sessions already persist ``user_id='default'``; using the same identifier for
# the DB-backed debug principal makes those sessions immediately compatible
# without rewriting session ownership.
DEBUG_PRINCIPAL_USER_ID = "default"
DEBUG_PRINCIPAL_USERNAME = "__local_debug_principal__"
_DEBUG_PRINCIPAL_PASSWORD_HASH = (
    "$2b$12$jN52b4PKsj.m5pZtv2OfqefE9i4fqhXM6M1Xtv/oQy8F3nVGy7n3O"
)


def _user_to_current(user: dict, auth_method: str) -> CurrentUser:
    """Build CurrentUser from a DB user row, including department fields."""
    return CurrentUser(
        user_id=user["user_id"],
        role=user["role"],
        display_name=user.get("display_name") or user["username"],
        auth_method=auth_method,
        access_profile=normalize_access_profile(user.get("role"), user.get("access_profile")),
        department=user.get("department") or None,
        is_department_head=bool(user.get("is_department_head")),
        is_clinical_reviewer=bool(user.get("is_clinical_reviewer")),
    )


def require_admin(
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
) -> str:
    """DEPRECATED: Use require_role("admin") instead.

    Kept temporarily for backward compatibility during PR2 migration.
    """
    expected = get_settings().admin_token
    if not expected:
        raise HTTPException(403, "admin access disabled (ADMIN_TOKEN not configured)")
    if not x_admin_token:
        raise HTTPException(403, "missing admin token")
    if not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(403, "invalid admin token")
    return "admin"


def get_db(request: Request = None) -> Generator[psycopg.Connection, None, None]:
    from psycopg.rows import dict_row

    with get_pool().connection() as conn:
        conn.row_factory = dict_row
        connections = request.scope.setdefault(REQUEST_DB_CONNECTIONS, []) if request is not None else []
        connections.append(conn)
        try:
            yield conn
            # The middleware already committed the handler before response
            # headers. Retain cleanup for later stream/background-task writes
            # and for direct callers outside the HTTP application.
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            connections.remove(conn)


def _parse_token_map(raw: str) -> dict[str, str]:
    """Parse 'user1:token1,user2:token2' into {token: user_id} mapping.

    DEPRECATED: Legacy fallback for AUTH_USER_TOKENS config.
    Will be removed after migration to user_api_tokens table.
    """
    result: dict[str, str] = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if ":" not in pair:
            continue
        uid, tok = pair.split(":", 1)
        uid, tok = uid.strip(), tok.strip()
        if uid and tok:
            result[tok] = uid
    return result


def _ensure_debug_principal(conn) -> dict:
    """Idempotently materialize the fixed local debug actor.

    The row is created only from the ``AUTH_DEBUG_MODE`` branch below.  The
    password hash has no corresponding credential in source or configuration,
    so this principal cannot be used through the password-login route.  On an
    existing reserved row, identity fields are preserved while the debug-only
    contract restores the admin role and active state. A non-reserved row with
    the same user ID is treated as an ownership conflict and never modified.
    """
    from app.services.auth_service import get_user_by_id

    existing = get_user_by_id(conn, DEBUG_PRINCIPAL_USER_ID)
    if existing and str(existing.get("username") or "") != DEBUG_PRINCIPAL_USERNAME:
        # ``default`` predates this helper and may be a legitimate local user.
        # The stable ID alone is not proof that we own the row, so never mutate
        # a conflicting identity into an administrator.
        raise HTTPException(503, "debug principal identity conflict")
    if (
        existing
        and existing.get("is_active") is True
        and str(existing.get("role") or "").strip().lower() == "admin"
        and str(existing.get("access_profile") or "").strip().lower() == "standard"
    ):
        return existing

    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO users(
            user_id, username, display_name, email, password_hash, role,
            access_profile, is_active, created_at, updated_at
        )
        VALUES (%s, %s, %s, NULL, %s, 'admin', 'standard', TRUE, %s, %s)
        ON CONFLICT (user_id) DO UPDATE
        SET role = 'admin',
            access_profile = 'standard',
            is_active = TRUE,
            updated_at = EXCLUDED.updated_at
        WHERE users.username = EXCLUDED.username
        """,
        (
            DEBUG_PRINCIPAL_USER_ID,
            DEBUG_PRINCIPAL_USERNAME,
            "Local Debug Administrator",
            _DEBUG_PRINCIPAL_PASSWORD_HASH,
            now,
            now,
        ),
    )
    user = get_user_by_id(conn, DEBUG_PRINCIPAL_USER_ID)
    if (
        not user
        or str(user.get("username") or "") != DEBUG_PRINCIPAL_USERNAME
        or user.get("is_active") is not True
        or str(user.get("role") or "").strip().lower() != "admin"
        or str(user.get("access_profile") or "").strip().lower() != "standard"
    ):
        # Do not fall back to another synthetic identity: downstream services
        # intentionally require the actor to exist in ``users``.
        raise HTTPException(503, "debug principal provisioning failed")
    return user


def _resolve_current_user(
    authorization: Optional[str] = Header(None),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    conn=Depends(get_db),
) -> CurrentUser:
    """Resolve authenticated user identity via 4-chain fallback.

    Auth priority:
    1. JWT Token (Authorization: Bearer <jwt>)
    2. API Key (Authorization: Bearer <api_key> → hash lookup in user_api_tokens)
    3. Legacy static tokens (AUTH_USER_TOKENS config, deprecated)
    4. AUTH_DEBUG_MODE=true → persisted local debug actor / active DB user
    5. Otherwise → 401 Unauthorized
    """
    from app.services.auth_service import (
        decode_jwt,
        get_user_by_id,
        lookup_api_key,
    )

    settings = get_settings()

    # Extract bearer token
    token: Optional[str] = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip() or None

    if token:
        # 1. Try JWT decode
        payload = decode_jwt(token)
        if payload and payload.get("sub"):
            user = get_user_by_id(conn, payload["sub"])
            if user and user["is_active"]:
                return _user_to_current(user, "jwt")
            raise HTTPException(401, "user not found or inactive")

        # 2. Try API Key (JWT decode failed → maybe it's an API key)
        api_key_user_id = lookup_api_key(conn, token)
        if api_key_user_id:
            user = get_user_by_id(conn, api_key_user_id)
            if user and user["is_active"]:
                return _user_to_current(user, "api_key")
            raise HTTPException(401, "user not found or inactive")

        # 3. Legacy static token fallback (deprecated, for transition)
        if settings.auth_user_tokens:
            token_map = _parse_token_map(settings.auth_user_tokens)
            uid = token_map.get(token)
            if uid:
                # Legacy user may not exist in users table → synthetic CurrentUser
                user = get_user_by_id(conn, uid)
                if user:
                    if not user["is_active"]:
                        raise HTTPException(401, "account is disabled")
                    return _user_to_current(user, "api_key")
                # User not in DB by user_id → auto-provision with uid as user_id.
                # Use uid as username, but if it conflicts (e.g. seeded admin already
                # has username="admin"), append suffix to avoid unique constraint violation.
                from app.services.auth_service import (
                    create_user as _create_user,
                    get_user_by_username as _get_by_name,
                )
                import secrets as _secrets
                username = uid
                if _get_by_name(conn, uid):
                    username = f"{uid}_legacy_{_secrets.token_hex(4)}"
                _create_user(
                    conn,
                    user_id=uid,
                    username=username,
                    password=_secrets.token_urlsafe(16),
                    role="member",  # legacy tokens get member, not admin
                    display_name=uid,
                )
                return CurrentUser(
                    user_id=uid,
                    role="member",
                    display_name=uid,
                    auth_method="api_key",
                    access_profile="standard",
                    is_clinical_reviewer=False,
                )

        # Token provided but none of the chains matched
        raise HTTPException(401, "invalid or expired token")

    # 4. Debug mode: use a persisted actor (local dev only)
    if settings.auth_debug_mode:
        requested_uid = (x_user_id or "").strip()
        if requested_uid and requested_uid != DEBUG_PRINCIPAL_USER_ID:
            # Explicit local impersonation remains available only for an
            # already-persisted, active user. Never synthesize arbitrary
            # header identities that cannot pass downstream actor checks.
            user = get_user_by_id(conn, requested_uid)
            if not user or user.get("is_active") is not True:
                raise HTTPException(401, "debug user not found or inactive")
            return _user_to_current(user, "debug")

        user = _ensure_debug_principal(conn)
        return _user_to_current(user, "debug")

    # 5. No auth → 401
    raise HTTPException(401, "authentication required")


def get_current_user(
    authorization: Optional[str] = Header(None),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    conn=Depends(get_db),
) -> CurrentUser:
    """End the authentication transaction before any business connection waits."""
    try:
        user = _resolve_current_user(authorization, x_user_id, conn)
        if isinstance(conn, psycopg.Connection):
            conn.commit()  # Also persists API-key last_used/debug/legacy provisioning.
        return user
    except BaseException:
        if isinstance(conn, psycopg.Connection):
            conn.rollback()
        raise


def get_current_user_short(
    authorization: Optional[str] = Header(None),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
) -> CurrentUser:
    """Authenticate readback requests without reserving a connection during PDF work."""
    from psycopg.rows import dict_row

    with get_pool().connection() as conn:
        conn.row_factory = dict_row
        return get_current_user(authorization, x_user_id, conn)


# ── Role-based access control (PR2) ────────────────────────────────

ROLE_HIERARCHY = {"viewer": 0, "member": 1, "admin": 2}


def require_role(min_role: str):
    """Factory: returns a FastAPI dependency that enforces minimum role.

    Usage: `current_user: CurrentUser = Depends(require_role("member"))`
    Returns CurrentUser on success, raises 403 if role insufficient.
    """
    if min_role not in ROLE_HIERARCHY:
        raise ValueError(f"unknown role: {min_role}")

    def _checker(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        caller_level = ROLE_HIERARCHY.get(current_user.role, -1)
        required_level = ROLE_HIERARCHY[min_role]
        if caller_level < required_level:
            raise HTTPException(403, f"requires {min_role} role")
        return current_user

    return _checker


def get_is_admin(
    current_user: CurrentUser = Depends(get_current_user),
) -> bool:
    """Dependency: True if current user is admin.

    Useful for service layers that accept `is_admin: bool` parameter.
    """
    return current_user.role == "admin"


def require_clinical_reviewer(
    current_user: CurrentUser = Depends(get_current_user),
) -> CurrentUser:
    if not current_user.is_clinical_reviewer:
        raise HTTPException(403, "requires clinical_reviewer capability")
    return current_user


def get_user_id(
    current_user: CurrentUser = Depends(get_current_user),
) -> str:
    """Thin wrapper for backward compatibility. Returns user_id string.

    WARNING: This does NOT enforce role checks. A viewer JWT passes through
    just like a member/admin. Role enforcement is added per-endpoint in PR2
    via require_role("member") / require_role("admin").

    All 50+ existing call sites (Depends(get_user_id)) continue to work
    unchanged. They now benefit from the full 4-chain auth via get_current_user.
    """
    return current_user.user_id
