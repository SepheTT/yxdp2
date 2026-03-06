"""Readable document resolver for the unified file library.

Provides a reusable service that answers: "which doc_ids can this user read?"

Visibility rules (based on visibility_scope + owner_user_id):
- system: visible to all authenticated users
- user + owner_user_id=<uid>: visible only to the owning user
- user + owner_user_id='legacy_default': visible only to administrators

Additional filters applied:
- lifecycle_status = 'active'  (archived/deleted docs excluded)
- is_searchable = true         (only fully indexed docs)
"""
from __future__ import annotations

from typing import Optional

from app.core.database import fetch_all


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
    clauses = [
        "lifecycle_status = 'active'",
        "is_searchable = TRUE",
    ]

    # owner_user_id='legacy_default' docs have visibility_scope='user'
    # but should only be visible to admins, not to the pseudo-user 'legacy_default'.
    visibility_parts = [
        "visibility_scope = 'system'",
        "(visibility_scope = 'user' AND owner_user_id = %s AND owner_user_id != 'legacy_default')",
    ]
    params: list = [user_id]

    if is_admin:
        visibility_parts.append(
            "(visibility_scope = 'user' AND owner_user_id = 'legacy_default')"
        )

    clauses.append(f"({' OR '.join(visibility_parts)})")

    sql = (
        "SELECT doc_id FROM kb_documents WHERE "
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
        "SELECT doc_id FROM skill_kb_bindings WHERE skill_id = %s AND enabled = TRUE",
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
    clauses = [
        "doc_id = %s",
        "lifecycle_status = 'active'",
        "is_searchable = TRUE",
    ]
    params: list = [doc_id]

    visibility_parts = [
        "visibility_scope = 'system'",
        "(visibility_scope = 'user' AND owner_user_id = %s AND owner_user_id != 'legacy_default')",
    ]
    params.append(user_id)

    if is_admin:
        visibility_parts.append(
            "(visibility_scope = 'user' AND owner_user_id = 'legacy_default')"
        )

    clauses.append(f"({' OR '.join(visibility_parts)})")

    sql = (
        "SELECT 1 FROM kb_documents WHERE "
        + " AND ".join(clauses)
        + " LIMIT 1"
    )

    rows = fetch_all(conn, sql, tuple(params))
    return len(rows) > 0
