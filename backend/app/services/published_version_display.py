"""Read-only numbering of published Skill versions for ordinary-user entries."""
from typing import TypedDict

from app.core.database import fetch_all


class PublishedVersionDisplay(TypedDict):
    version_number: int
    created_at: str


def published_version_display_map(conn, skill_ids: list[str]) -> dict[str, PublishedVersionDisplay]:
    if not skill_ids:
        return {}
    # is_published is the current pointer, not publication history. Publishing
    # retains release_note and the immutable snapshot on superseded versions.
    rows = fetch_all(conn, """
        SELECT skill_version_id, created_at,
               ROW_NUMBER() OVER (
                   PARTITION BY skill_id ORDER BY created_at, skill_version_id
               ) AS published_version_number
        FROM skill_versions
        WHERE skill_id = ANY(%s)
          AND (is_published = 1 OR release_note IS NOT NULL
               OR NULLIF(BTRIM(snapshot_digest), '') IS NOT NULL)
        """, (skill_ids,))
    return {
        row["skill_version_id"]: PublishedVersionDisplay(
            version_number=int(row["published_version_number"]), created_at=row["created_at"]
        )
        for row in rows
    }


def published_version_numbers(conn, skill_ids: list[str]) -> dict[str, int]:
    return {
        version_id: value["version_number"]
        for version_id, value in published_version_display_map(conn, skill_ids).items()
    }
