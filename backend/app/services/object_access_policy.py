"""Unified object access policy for Phase 2 objects (files, library_folders, general_runs).

Two functions share one set of rules:
- build_object_read_where(): SQL fragment for list queries
- check_object_read_access(): single-row check

Rules (Phase 2 plan 5.3):
1. admin → full access
2. owner → access
3. system-owned global object (department_id IS NULL, owner is system-level,
   visibility_scope in shared/system) → access for all authenticated users
4. same department + visibility_scope in ('shared', 'system') → access
5. otherwise → denied

"System-owned" means owner_user_id IN ('system', 'default', 'legacy_default').
owner IS NULL is NOT system — those objects are admin-only per plan 5.3.

Unassigned users (department IS NULL) can only see own objects + system-owned global objects.
"""
from __future__ import annotations

from typing import Any, Optional

from app.core.database import fetch_one

# Owners that denote system-level assets (not a real user)
_SYSTEM_OWNERS = ("system", "default", "legacy_default")


def _lookup_user_department(conn, user_id: str) -> Optional[str]:
    """Get user's department. Returns None if unassigned."""
    row = fetch_one(conn, "SELECT department FROM users WHERE user_id = %s", (user_id,))
    if not row:
        return None
    return row.get("department") or None


def build_object_read_where(
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    table_alias: str = "t",
    owner_column: str = "owner_user_id",
    department_from_owner: bool = False,
) -> tuple[str, list[Any]]:
    """Build SQL WHERE clause for object list visibility.

    Args:
        owner_column: column name for the owner field (e.g. 'owner_user_id' for files,
                      'user_id' for general_runs).
        department_from_owner: records have no stored sharing scope; use the
            uploader's and reader's current nonempty departments instead.
            This mode grants no system/global access.
    """
    p = f"{table_alias}."

    if role == "admin":
        return "TRUE", []

    if department_from_owner:
        return (f"({p}{owner_column} = %s OR EXISTS ("
                "SELECT 1 FROM users record_reader JOIN users record_owner "
                "ON record_owner.department=record_reader.department "
                f"WHERE record_reader.user_id=%s AND record_owner.user_id={p}{owner_column} "
                "AND record_reader.department IS NOT NULL AND record_reader.department<>''))",
                [user_id, user_id])

    parts: list[str] = []
    params: list[Any] = []

    # Owner match
    parts.append(f"{p}{owner_column} = %s")
    params.append(user_id)

    # System-owned global objects: department_id IS NULL + explicit system owner + shared/system
    # owner IS NULL is NOT treated as system — those are admin-only per plan 5.3
    parts.append(
        f"({p}department_id IS NULL"
        f" AND {p}{owner_column} IN ('system', 'default', 'legacy_default')"
        f" AND {p}visibility_scope IN ('shared', 'system'))"
    )

    # Same department: department match + shared/system
    if department:
        parts.append(
            f"({p}department_id = %s AND {p}visibility_scope IN ('shared', 'system'))"
        )
        params.append(department)

    return f"({' OR '.join(parts)})", params


def check_object_read_access(
    conn,
    *,
    table_name: str,
    id_column: str,
    id_value: str,
    user_id: str,
    role: str,
    owner_column: str = "owner_user_id",
) -> Optional[str]:
    """Check if user can read a specific object.

    Returns None on success, or an error code string on denial.
    Internally looks up user's department when needed.
    """
    if table_name == 'general_runs' and id_column == 'run_id':
        from app.services.workspace_material_binding import read_access as material_access

        if error := material_access(conn, id_value, user_id=user_id):
            return error
        from app.services.document_section_organize import read_access as document_access
        document,error=document_access(conn,id_value,user_id)
        if document: return error
        from app.services.table_review_service import read_access as table_read_access
        table, error = table_read_access(conn, id_value, user_id)
        if table:
            return error
        from app.services.batch_check_service import batch_parent_access
        batch, error = batch_parent_access(conn, id_value, user_id)
        if batch:
            return error
        from app.services.patient_record_run_access import bound_run_read_access
        bound, error = bound_run_read_access(conn, id_value, user_id)
        if bound:
            return error

    row = fetch_one(
        conn,
        f"SELECT {id_column}, {owner_column}, visibility_scope, department_id "
        f"FROM {table_name} WHERE {id_column} = %s",
        (id_value,),
    )
    if not row:
        return "not_found"

    if role == "admin":
        return None

    # Owner match
    owner = row.get(owner_column)
    if owner and owner == user_id:
        return None

    dept_id = row.get("department_id")
    scope = row.get("visibility_scope") or "user"

    # System-owned global objects — only explicit system owners, not NULL
    if dept_id is None and scope in ("shared", "system"):
        if owner and owner in _SYSTEM_OWNERS:
            return None

    # Same department
    if dept_id and scope in ("shared", "system"):
        user_dept = _lookup_user_department(conn, user_id)
        if user_dept and user_dept == dept_id:
            return None

    return "access_denied"
