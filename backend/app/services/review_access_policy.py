"""Unified review access policy — Phase 1.

Two functions share one set of rules:
- build_review_read_where(): SQL fragment for list queries (COUNT + SELECT)
- check_review_read_access(): single-row boolean for detail/export/approve/MCP

Rules (evaluated in priority order):
1. admin → full access
2. owner (owner_user_id match OR legacy owner_im_subject match) → access
3. same department + visibility_scope in ('shared', 'system') → access
4. same department + department_head + approval_status='pending' → access (for approval)
5. otherwise → denied
"""
from __future__ import annotations

from typing import Any, Optional

from app.core.database import fetch_one


def _lookup_user_department(conn, user_id: str) -> Optional[str]:
    """Get a user's department from DB. Returns None if not found or unassigned."""
    row = fetch_one(conn, "SELECT department FROM users WHERE user_id = %s", (user_id,))
    if not row:
        return None
    dept = row.get("department")
    return dept if dept else None


def build_review_read_where(
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    im_subject: Optional[str] = None,
) -> tuple[str, list[Any]]:
    """Build SQL WHERE clause for review list visibility.

    Returns (sql_fragment, params) to inject into list_reviews().
    Uses table alias 'rr' for review_runs.
    """
    if role == "admin":
        return "TRUE", []

    # Non-admin: owner OR same-department-shared OR department-head-pending
    parts: list[str] = []
    params: list[Any] = []

    # Owner by user_id
    parts.append("rr.owner_user_id = %s")
    params.append(user_id)

    # Legacy owner by im_subject (MCP compat)
    if im_subject:
        parts.append("rr.owner_im_subject = %s")
        params.append(im_subject)

    # Same department: shared/system visibility
    if department:
        parts.append(
            "(rr.department_id = %s AND rr.visibility_scope IN ('shared', 'system'))"
        )
        params.append(department)

        # Department head: can also see pending-approval runs in same department
        if is_department_head:
            parts.append(
                "(rr.department_id = %s AND rr.approval_status = 'pending')"
            )
            params.append(department)

    return f"({' OR '.join(parts)})", params


def check_review_read_access(
    conn,
    *,
    run_id: str,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    im_subject: Optional[str] = None,
) -> Optional[str]:
    """Check if user can read a specific review run.

    Returns None on success, or an error code string on denial.
    """
    run = fetch_one(
        conn,
        "SELECT run_id, owner_user_id, owner_im_subject, visibility_scope, "
        "department_id, approval_status, status "
        "FROM review_runs WHERE run_id = %s",
        (run_id,),
    )
    if not run:
        return "run_not_found"

    if role == "admin":
        return None

    # Owner match
    owner = run.get("owner_user_id")
    if owner and owner == user_id:
        return None

    # Legacy IM subject match
    if im_subject:
        owner_im = run.get("owner_im_subject")
        if owner_im and owner_im == im_subject:
            return None

    # Same department checks
    run_dept = run.get("department_id")
    if department and run_dept and department == run_dept:
        scope = run.get("visibility_scope") or "user"
        if scope in ("shared", "system"):
            return None
        # Department head can see pending-approval runs
        if is_department_head and run.get("approval_status") == "pending":
            return None

    return "access_denied"
