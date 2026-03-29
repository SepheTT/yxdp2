"""AI Writing draft service — single-draft-per-user CRUD."""

from __future__ import annotations

import re

from app.core.database import execute, fetch_one, utc_now_iso


class DraftConflictError(Exception):
    """Raised when a client tries to update a stale draft generation."""


def compute_character_count(markdown: str) -> int:
    """Count non-whitespace characters in Markdown source text."""
    return len(re.sub(r"\s", "", markdown))


def get_or_create_draft(conn, user_id: str) -> dict:
    """Return the user's draft, creating an empty one if none exists."""
    row = fetch_one(
        conn,
        "SELECT user_id, title, content, character_count, generation, created_at, updated_at "
        "FROM writing_drafts WHERE user_id = %s",
        (user_id,),
    )
    if row:
        return dict(row)

    now = utc_now_iso()
    execute(
        conn,
        "INSERT INTO writing_drafts (user_id, title, content, character_count, generation, created_at, updated_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (user_id, "无标题草稿", "", 0, 0, now, now),
    )
    conn.commit()
    return {
        "user_id": user_id,
        "title": "无标题草稿",
        "content": "",
        "character_count": 0,
        "generation": 0,
        "created_at": now,
        "updated_at": now,
    }


def update_draft(
    conn,
    user_id: str,
    *,
    title: str | None = None,
    content: str | None = None,
    expected_generation: int | None = None,
) -> dict:
    """Partially update draft fields. Returns the full draft after update."""
    row = fetch_one(
        conn,
        "SELECT generation FROM writing_drafts WHERE user_id = %s",
        (user_id,),
    )
    if row is None:
        if expected_generation is not None:
            raise DraftConflictError("draft generation changed")
        row = get_or_create_draft(conn, user_id)

    current_generation = int(row["generation"])
    if expected_generation is not None and current_generation != expected_generation:
        raise DraftConflictError("draft generation changed")

    sets: list[str] = []
    params: list = []

    if title is not None:
        sets.append("title = %s")
        params.append(title)

    if content is not None:
        sets.append("content = %s")
        params.append(content)
        sets.append("character_count = %s")
        params.append(compute_character_count(content))

    if not sets:
        return get_or_create_draft(conn, user_id)

    now = utc_now_iso()
    sets.append("updated_at = %s")
    params.append(now)
    params.append(user_id)

    execute(
        conn,
        f"UPDATE writing_drafts SET {', '.join(sets)} WHERE user_id = %s",
        tuple(params),
    )
    conn.commit()
    return get_or_create_draft(conn, user_id)


def clear_draft(conn, user_id: str) -> bool:
    """Reset the user's draft to blank content and bump its generation."""
    row = fetch_one(
        conn,
        "SELECT generation FROM writing_drafts WHERE user_id = %s",
        (user_id,),
    )
    now = utc_now_iso()
    next_generation = (int(row["generation"]) + 1) if row else 1
    if row:
        execute(
            conn,
            """UPDATE writing_drafts
               SET title = %s,
                   content = %s,
                   character_count = %s,
                   generation = %s,
                   created_at = %s,
                   updated_at = %s
               WHERE user_id = %s""",
            ("无标题草稿", "", 0, next_generation, now, now, user_id),
        )
    else:
        execute(
            conn,
            """INSERT INTO writing_drafts
               (user_id, title, content, character_count, generation, created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (user_id, "无标题草稿", "", 0, next_generation, now, now),
        )
    conn.commit()
    return True
