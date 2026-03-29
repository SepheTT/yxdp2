"""Unified visibility policy for multi-user data isolation.

All data access paths MUST use this module's helpers instead of
building visibility SQL inline. This ensures consistent behavior
across reviews, skills, KB, files, chat attachments, and runtime.

Visibility scopes:
  - "system": visible to all authenticated users
  - "shared": visible to all authenticated users (read-only for non-owner)
  - "user": visible only to the owner
  - legacy "default" owner: treated as shared (web UI legacy)
"""
from __future__ import annotations

from typing import Any


def visibility_where(
    *,
    user_id: str,
    role: str,
    table_alias: str = "",
    is_department_head: bool = False,
    department: str | None = None,
) -> tuple[str, list[Any]]:
    """Build a WHERE clause fragment enforcing visibility rules.

    Args:
        user_id: Current user's ID.
        role: Current user's role ("admin" / "member" / "viewer").
        table_alias: Optional table alias prefix (e.g. "f" → "f.visibility_scope").
        is_department_head: Whether user is a department head.
        department: User's department ID (for department head visibility).

    Returns:
        (sql_fragment, params) tuple to be injected into a WHERE clause.

    Rules:
        admin  → see everything
        department_head → own + shared + system + same department skills
        member → own data + shared + system + legacy 'default' owner
        viewer → shared + system only
    """
    prefix = f"{table_alias}." if table_alias else ""

    if role == "admin":
        return "TRUE", []

    if role == "viewer":
        # Include legacy 'default' owner data (treated as shared)
        return (
            f"({prefix}visibility_scope IN ('shared', 'system')"
            f" OR {prefix}owner_user_id = 'default')",
            [],
        )

    # member: own + shared + system + legacy 'default' owner
    # + department head: same department skills
    base = (
        f"({prefix}owner_user_id = %s"
        f" OR {prefix}visibility_scope IN ('shared', 'system')"
        f" OR {prefix}owner_user_id = 'default')"
    )
    params: list[Any] = [user_id]

    if is_department_head and department:
        base = (
            f"({prefix}owner_user_id = %s"
            f" OR {prefix}visibility_scope IN ('shared', 'system')"
            f" OR {prefix}owner_user_id = 'default'"
            f" OR {prefix}department_id = %s)"
        )
        params = [user_id, department]

    return base, params


def visibility_where_for_files(
    *,
    user_id: str,
    is_admin: bool = False,
    table_alias: str = "f",
) -> tuple[str, list[Any]]:
    """File-specific visibility (backward compat with library_file_service pattern).

    Handles legacy 'default' and 'legacy_default' owners.
    """
    prefix = f"{table_alias}." if table_alias else ""
    parts = [
        f"{prefix}visibility_scope = 'system'",
        f"{prefix}visibility_scope = 'shared'",
        f"({prefix}visibility_scope = 'user' AND {prefix}owner_user_id = 'default')",
        (
            f"({prefix}visibility_scope = 'user'"
            f" AND {prefix}owner_user_id = %s"
            f" AND {prefix}owner_user_id != 'legacy_default')"
        ),
    ]
    params: list[Any] = [user_id]

    if is_admin:
        parts.append(
            f"({prefix}visibility_scope = 'user'"
            f" AND {prefix}owner_user_id = 'legacy_default')"
        )

    return f"({' OR '.join(parts)})", params
