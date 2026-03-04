from __future__ import annotations

import secrets
from collections.abc import Generator
from typing import Optional

import psycopg
from fastapi import Header, HTTPException

from app.core.config import get_settings
from app.core.database import get_pool


def require_admin(
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
) -> str:
    """Validate admin token from request header.

    Returns "admin" role string on success.
    Raises 403 if token is missing/invalid or ADMIN_TOKEN is not configured.
    """
    expected = get_settings().admin_token
    if not expected:
        raise HTTPException(403, "admin access disabled (ADMIN_TOKEN not configured)")
    if not x_admin_token:
        raise HTTPException(403, "missing admin token")
    if not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(403, "invalid admin token")
    return "admin"


def _parse_token_map(raw: str) -> dict[str, str]:
    """Parse 'user1:token1,user2:token2' into {token: user_id} mapping."""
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


def get_user_id(
    authorization: Optional[str] = Header(None),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
) -> str:
    """Extract authenticated user identity.

    Auth priority:
    1. Authorization: Bearer <token> — validated against AUTH_USER_TOKENS
    2. AUTH_DEBUG_MODE=true — trust X-User-Id header (local dev only)
    3. Otherwise — 401 Unauthorized
    """
    settings = get_settings()

    # 1. Bearer token auth
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            token_map = _parse_token_map(settings.auth_user_tokens)
            uid = token_map.get(token)
            if uid:
                return uid
            # Token provided but invalid
            raise HTTPException(401, "invalid or expired token")

    # 2. DEBUG mode: trust X-User-Id header (local dev)
    if settings.auth_debug_mode:
        return (x_user_id or "").strip() or "default"

    # 3. No auth → 401
    raise HTTPException(401, "authentication required")


def get_db() -> Generator[psycopg.Connection, None, None]:
    from psycopg.rows import dict_row

    with get_pool().connection() as conn:
        conn.row_factory = dict_row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
