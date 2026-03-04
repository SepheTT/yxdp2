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


def get_user_id(
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
) -> str:
    """Extract user identity from request header.

    Returns the X-User-Id header value, or "default" if not provided.
    When a real auth system is added, this should validate tokens instead.
    """
    return (x_user_id or "").strip() or "default"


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
