"""MCP object-level ACL for review_runs.

DEPRECATED: Phase 1 unified permission migrated all callers to
review_access_policy.check_review_read_access(). This module is kept
for backward compatibility only. Do not add new callers.
"""
from __future__ import annotations

from typing import Optional

from app.mcp.identity import McpIdentity


def _fetch_run_acl(conn, run_id: str) -> Optional[dict]:
    """Fetch review run with owner info (psycopg %s style)."""
    row = conn.execute(
        "SELECT run_id, owner_user_id, owner_im_subject, visibility_scope "
        "FROM review_runs WHERE run_id = %s",
        (run_id,),
    ).fetchone()
    return dict(row) if row else None


def check_review_access(conn, *, run_id: str, identity: McpIdentity) -> Optional[str]:
    """Check if identity can access the given review run.

    Rules (evaluated in order):
    - admin: always pass
    - owner_user_id matches identity.platform_user_id: pass
    - owner_im_subject matches identity.im_subject (legacy): pass
    - visibility_scope in ('shared', 'system'): pass
    - otherwise: OWNER_MISMATCH
    """
    row = _fetch_run_acl(conn, run_id)
    if row is None:
        return "OWNER_MISMATCH"

    if identity.role == "admin":
        return None

    # Check ownership via platform user ID (new path)
    owner_user = row.get("owner_user_id")
    if owner_user and owner_user == identity.platform_user_id:
        return None

    # Check ownership via IM subject (legacy path)
    owner_im = row.get("owner_im_subject")
    if owner_im and owner_im == identity.im_subject:
        return None

    # Check shared/system visibility
    scope = row.get("visibility_scope")
    if scope in ("shared", "system"):
        return None

    return "OWNER_MISMATCH"
