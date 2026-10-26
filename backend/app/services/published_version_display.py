"""Read-only numbering of published Skill versions for ordinary-user entries."""
from app.core.database import fetch_all


def published_version_numbers(conn, skill_ids: list[str]) -> dict[str, int]:
    if not skill_ids:
        return {}
    # is_published is the current pointer, not publication history. Publishing
    # retains release_note and the immutable snapshot on superseded versions.
    rows = fetch_all(conn, """
        SELECT skill_version_id,
               ROW_NUMBER() OVER (
                   PARTITION BY skill_id ORDER BY created_at, skill_version_id
               ) AS published_version_number
        FROM skill_versions
        WHERE skill_id = ANY(%s)
          AND (is_published = 1 OR release_note IS NOT NULL
               OR NULLIF(BTRIM(snapshot_digest), '') IS NOT NULL)
        """, (skill_ids,))
    return {row['skill_version_id']: int(row['published_version_number']) for row in rows}
