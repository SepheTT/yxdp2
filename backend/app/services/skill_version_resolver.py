from __future__ import annotations

from typing import Optional

from app.core.database import fetch_one


def resolve_latest_published(conn, skill_id: str) -> Optional[dict]:
    """Return the latest published version for public/non-authoring consumers."""
    return fetch_one(
        conn,
        """
        SELECT *
        FROM visible_skill_versions
        WHERE skill_id = %s
        ORDER BY created_at DESC, skill_version_id DESC
        LIMIT 1
        """,
        (skill_id,),
    )


def resolve_latest_for_authoring(
    conn,
    skill_id: str,
    *,
    viewer_user_id: str,
    is_admin: bool,
) -> Optional[dict]:
    """Return the latest visible version for an authoring viewer."""
    skill = fetch_one(
        conn,
        "SELECT owner_user_id, updated_by FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if not skill:
        return None

    owner_user_id = str(skill.get("owner_user_id") or skill.get("updated_by") or "")
    if not is_admin and owner_user_id != str(viewer_user_id or ""):
        return resolve_latest_published(conn, skill_id)

    return fetch_one(
        conn,
        """
        SELECT *
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY created_at DESC, skill_version_id DESC
        LIMIT 1
        """,
        (skill_id,),
    )


def resolve_version_for_run(conn, version_id: str, *, include_draft: bool) -> Optional[dict]:
    """Resolve an explicit version for runtime or dry-run execution."""
    if include_draft:
        return fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = %s",
            (version_id,),
        )
    return fetch_one(
        conn,
        """
        SELECT *
        FROM skill_versions
        WHERE skill_version_id = %s AND is_published = 1
        """,
        (version_id,),
    )
