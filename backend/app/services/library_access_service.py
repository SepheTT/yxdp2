"""Readable document resolver for the unified file library.

Provides a reusable service that answers: "which doc_ids can this user read?"

Visibility rules (based on kb_documents.visibility_scope + owner_user_id):
- system: visible to all authenticated users
- user + owner_user_id=<uid>: visible only to the owning user
- user + owner_user_id='legacy_default': visible only to administrators

Additional filters applied:
- backing file lifecycle_status = 'active' when source_file_id is present
- is_searchable = true (only fully indexed docs)
"""
from __future__ import annotations

from app.core.database import fetch_all


def _build_visibility_clause(*, user_id: str, is_admin: bool, table_alias: str = "d") -> tuple[str, list]:
    """Build the document visibility clause and its SQL params."""
    visibility_parts = [
        f"{table_alias}.visibility_scope = 'system'",
        # 'default' owner is treated as shared (web UI creates files under 'default')
        f"({table_alias}.visibility_scope = 'user' AND {table_alias}.owner_user_id = 'default')",
        (
            f"({table_alias}.visibility_scope = 'user' "
            f"AND {table_alias}.owner_user_id = %s "
            f"AND {table_alias}.owner_user_id != 'legacy_default')"
        ),
    ]
    params: list = [user_id]

    if is_admin:
        visibility_parts.append(
            f"({table_alias}.visibility_scope = 'user' AND {table_alias}.owner_user_id = 'legacy_default')"
        )

    return f"({' OR '.join(visibility_parts)})", params


def _build_active_backing_file_clause(*, doc_alias: str = "d", file_alias: str = "f") -> str:
    """Restrict file-backed docs to active files while allowing legacy docs without files."""
    return (
        f"({doc_alias}.source_file_id IS NULL OR "
        f"({file_alias}.file_id IS NOT NULL AND {file_alias}.lifecycle_status = 'active'))"
    )


def resolve_readable_doc_ids(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
) -> list[str]:
    """Return doc_ids the given user is allowed to read.

    Args:
        conn: psycopg connection (dict_row).
        user_id: authenticated user identity.
        is_admin: whether the caller has admin privileges.

    Returns:
        List of readable doc_id strings.
    """
    visibility_sql, params = _build_visibility_clause(
        user_id=user_id, is_admin=is_admin, table_alias="d"
    )
    clauses = [
        _build_active_backing_file_clause(doc_alias="d", file_alias="f"),
        "d.is_searchable = TRUE",
        visibility_sql,
    ]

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

    return list(readable & bound)


def check_user_can_read_doc(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    doc_id: str,
) -> bool:
    """Check whether a specific doc is readable by the user."""
    visibility_sql, visibility_params = _build_visibility_clause(
        user_id=user_id, is_admin=is_admin, table_alias="d"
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
