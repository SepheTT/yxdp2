"""Readable document resolver for the unified file library.

Phase 1: kb_tier-based access control with visibility_scope fallback.

When kb_tier is set:
- system: visible to all authenticated users
- department: visible only to same-department users
- personal: visible only to the owner (and admin)

When kb_tier is NULL (legacy): falls back to visibility_scope rules.

Additional filters applied:
- backing file lifecycle_status = 'active' when source_file_id is present
- is_searchable = true (only fully indexed docs)

Department is resolved internally from user_id — callers don't need to pass it.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from app.core.database import fetch_all, fetch_one
from app.services.visibility_policy import visibility_where_for_files

logger = logging.getLogger(__name__)
# Best-effort log throttling is per worker process. In a multi-worker
# deployment, expect up to roughly N duplicate lifecycle-skip logs.
_LIFECYCLE_SKIP_LOGGED_SKILLS: set[str] = set()
_LIFECYCLE_SKIP_LOGGED_SKILLS_MAX = 2048


def _lookup_user_department(conn, user_id: str) -> Optional[str]:
    """Get user's department from DB. Returns None if not found or unassigned."""
    row = fetch_one(conn, "SELECT department FROM users WHERE user_id = %s", (user_id,))
    if not row:
        return None
    return row.get("department") or None


def _build_active_backing_file_clause(*, doc_alias: str = "d", file_alias: str = "f") -> str:
    """Restrict file-backed docs to active files while allowing legacy docs without files."""
    return (
        f"({doc_alias}.source_file_id IS NULL OR "
        f"({file_alias}.file_id IS NOT NULL AND {file_alias}.lifecycle_status = 'active'))"
    )


def _build_kb_tier_visibility(
    *,
    user_id: str,
    is_admin: bool,
    department: Optional[str],
    table_alias: str = "d",
) -> tuple[str, list]:
    """Build visibility SQL for kb_tier-based access with legacy fallback.

    Returns (sql_fragment, params).
    """
    prefix = f"{table_alias}."

    if is_admin:
        return "TRUE", []

    # Non-admin: build OR conditions
    parts: list[str] = []
    params: list = []

    # kb_tier = 'system' → all users
    parts.append(f"{prefix}kb_tier = 'system'")

    # kb_tier = 'department' → same department only
    if department:
        parts.append(f"({prefix}kb_tier = 'department' AND {prefix}department_id = %s)")
        params.append(department)

    # kb_tier = 'personal' → owner only
    parts.append(f"({prefix}kb_tier = 'personal' AND {prefix}owner_user_id = %s)")
    params.append(user_id)

    # kb_tier IS NULL → fallback to old visibility_scope rules
    legacy_sql, legacy_params = visibility_where_for_files(
        user_id=user_id, is_admin=False, table_alias=table_alias
    )
    parts.append(f"({prefix}kb_tier IS NULL AND {legacy_sql})")
    params.extend(legacy_params)

    return f"({' OR '.join(parts)})", params


def resolve_readable_doc_ids(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    requested_doc_ids: list[str] | None = None,
    only_ocr_unavailable: bool = False,
) -> list[str]:
    """Return doc_ids the given user is allowed to read.

    Internally looks up user's department for kb_tier filtering.
    Callers don't need to pass department.
    """
    if requested_doc_ids is not None and not requested_doc_ids:
        return []
    department = None if is_admin else _lookup_user_department(conn, user_id)

    visibility_sql, params = _build_kb_tier_visibility(
        user_id=user_id, is_admin=is_admin, department=department, table_alias="d"
    )
    clauses = [
        _build_active_backing_file_clause(doc_alias="d", file_alias="f"),
        ("d.is_searchable IS FALSE AND d.availability_state='failed' "
         "AND d.ingest_warning_codes_json::jsonb ? 'ocr_quality_rejected'"
         if only_ocr_unavailable else "d.is_searchable = TRUE"),
        visibility_sql,
    ]
    if requested_doc_ids is not None:
        clauses.append("d.doc_id = ANY(%s)")
        params.append(list(dict.fromkeys(requested_doc_ids)))

    sql = (
        "SELECT d.doc_id FROM kb_documents d "
        "LEFT JOIN files f ON f.file_id = d.source_file_id "
        "WHERE "
        + " AND ".join(clauses)
    )

    rows = fetch_all(conn, sql, tuple(params))
    return [r["doc_id"] for r in rows]


def resolve_readable_doc_ids_for_skill(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    skill_id: str,
) -> list[str]:
    """Return doc_ids readable by user AND bound to a specific skill.

    This intersects the user's readable docs with the skill's kb bindings.
    """
    readable = set(
        resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin)
    )
    if not readable:
        return []

    bound_rows = fetch_all(
        conn,
        "SELECT doc_id FROM skill_kb_bindings WHERE skill_id = %s AND enabled = TRUE AND (binding_role IS NULL OR binding_role = 'reference')",
        (skill_id,),
    )
    bound = {r["doc_id"] for r in bound_rows}
    if (
        bound
        and logger.isEnabledFor(logging.INFO)
        and skill_id not in _LIFECYCLE_SKIP_LOGGED_SKILLS
    ):
        skipped_rows = fetch_all(
            conn,
            """
            SELECT d.doc_id, d.source_file_id, f.lifecycle_status
            FROM kb_documents d
            LEFT JOIN files f ON f.file_id = d.source_file_id
            WHERE d.doc_id = ANY(%s)
              AND d.source_file_id IS NOT NULL
              AND COALESCE(f.lifecycle_status, '') <> 'active'
            """,
            (list(bound),),
        )
        for row in skipped_rows:
            logger.info(
                "kb_doc_skipped_due_to_lifecycle %s",
                {
                    "event": "kb_doc_skipped_due_to_lifecycle",
                    "skill_id": skill_id,
                    "kb_document_id": row.get("doc_id"),
                    "file_id": row.get("source_file_id"),
                    "lifecycle_status": row.get("lifecycle_status"),
                },
            )
        if len(_LIFECYCLE_SKIP_LOGGED_SKILLS) < _LIFECYCLE_SKIP_LOGGED_SKILLS_MAX:
            _LIFECYCLE_SKIP_LOGGED_SKILLS.add(skill_id)

    return list(readable & bound)


def resolve_asset_doc_ids_for_skill(
    conn,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
    department_id: Optional[str] = None,
) -> set[str]:
    """Return distilled asset doc_ids bound to a skill through the asset role.

    This is intentionally separate from readable reference resolution: asset
    identity documents are not searchable text references.
    """
    department = department_id if is_admin is False else None
    if department is None and not is_admin:
        department = _lookup_user_department(conn, user_id)
    visibility_sql, visibility_params = _build_kb_tier_visibility(
        user_id=user_id,
        is_admin=is_admin,
        department=department,
        table_alias="d",
    )
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id
        FROM skill_kb_bindings b
        JOIN kb_documents d ON d.doc_id = b.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE b.skill_id = %s
          AND b.enabled IS TRUE
          AND b.binding_role = 'asset'
          AND d.doc_type = 'distilled_asset'
          AND """
        + _build_active_backing_file_clause(doc_alias="d", file_alias="f")
        + """
          AND """
        + visibility_sql,
        tuple([skill_id, *visibility_params]),
    )
    return {str(row["doc_id"]) for row in rows}


def resolve_readable_reference_doc_options_for_skill(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    skill_id: str,
) -> list[dict[str, Any]]:
    """Return readable reference KB docs bound to a skill, shaped for setup UIs."""
    department = None if is_admin else _lookup_user_department(conn, user_id)
    visibility_sql, visibility_params = _build_kb_tier_visibility(
        user_id=user_id, is_admin=is_admin, department=department, table_alias="d"
    )
    clauses = [
        "b.skill_id = %s",
        "b.enabled = TRUE",
        "(b.binding_role IS NULL OR b.binding_role = 'reference')",
        _build_active_backing_file_clause(doc_alias="d", file_alias="f"),
        "d.is_searchable = TRUE",
        visibility_sql,
    ]
    params: list[Any] = [skill_id, *visibility_params]
    rows = fetch_all(
        conn,
        """
        SELECT
            d.doc_id,
            d.doc_title,
            d.doc_type,
            d.version_label,
            COALESCE(b.binding_role, 'reference') AS binding_role,
            COALESCE(b.priority, 0) AS priority
        FROM skill_kb_bindings b
        JOIN kb_documents d ON d.doc_id = b.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE """
        + " AND ".join(clauses)
        + """
        ORDER BY COALESCE(b.priority, 0) DESC, d.doc_title ASC, d.doc_id ASC
        """,
        tuple(params),
    )
    return [
        {
            "doc_id": row.get("doc_id"),
            "doc_title": row.get("doc_title"),
            "doc_type": row.get("doc_type"),
            "version_label": row.get("version_label"),
            "binding_role": row.get("binding_role") or "reference",
            "priority": row.get("priority") or 0,
        }
        for row in rows
    ]


def check_user_can_read_doc(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    doc_id: str,
) -> bool:
    """Check whether a specific doc is readable by the user."""
    department = None if is_admin else _lookup_user_department(conn, user_id)

    visibility_sql, visibility_params = _build_kb_tier_visibility(
        user_id=user_id, is_admin=is_admin, department=department, table_alias="d"
    )
    clauses = [
        "d.doc_id = %s",
        _build_active_backing_file_clause(doc_alias="d", file_alias="f"),
        "d.is_searchable = TRUE",
        visibility_sql,
    ]
    params: list = [doc_id, *visibility_params]

    sql = (
        "SELECT 1 FROM kb_documents d "
        "LEFT JOIN files f ON f.file_id = d.source_file_id "
        "WHERE "
        + " AND ".join(clauses)
        + " LIMIT 1"
    )

    rows = fetch_all(conn, sql, tuple(params))
    return len(rows) > 0
