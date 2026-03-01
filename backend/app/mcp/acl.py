"""MCP object-level ACL for review_runs."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import text

from app.mcp.identity import McpIdentity


def fetch_one(conn, run_id: str) -> Optional[dict]:
    """Fetch review run with owner info."""
    row = conn.execute(
        text("SELECT run_id, owner_im_subject FROM review_runs WHERE run_id = :run_id"),
        {"run_id": run_id},
    ).fetchone()
    return dict(row._mapping) if row else None


def check_review_access(conn, *, run_id: str, identity: McpIdentity) -> Optional[str]:
    """Check if identity can access the given review run.

    Rules:
    - admin: always pass
    - owner_im_subject matches identity.im_subject: pass
    - owner_im_subject IS NULL (historical Web run): admin only
    - otherwise: OWNER_MISMATCH
    """
    row = fetch_one(conn, run_id)
    if row is None:
        return "OWNER_MISMATCH"

    if identity.role == "admin":
        return None

    owner = row.get("owner_im_subject")
    if owner is None:
        # Historical Web run — only admin can access via IM
        return "OWNER_MISMATCH"

    if owner == identity.im_subject:
        return None

    return "OWNER_MISMATCH"
