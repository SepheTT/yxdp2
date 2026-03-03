from __future__ import annotations

import logging
import uuid
from typing import Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso

logger = logging.getLogger(__name__)

# Single-tenant user_id constant
_DEFAULT_USER = "system"


# ─── Listing CRUD ────────────────────────────────────────────────────


def create_listing(conn, payload: dict) -> dict:
    """Create a new market listing (status=draft). Validates that skill_id exists."""
    skill = fetch_one(conn, "SELECT skill_id, skill_name FROM skills WHERE skill_id = %s", (payload["skill_id"],))
    if not skill:
        raise ValueError(f"skill not found: {payload['skill_id']}")

    now = utc_now_iso()
    listing_id = str(uuid.uuid4())
    tags_json = dumps_json(payload.get("tags", []))

    try:
        execute(
            conn,
            """INSERT INTO skill_market_listings
               (listing_id, skill_id, version_id, publisher_id, source_type,
                source_repo, source_path, source_ref,
                status, trust_level, display_name, display_description, tags,
                install_count, extra_meta_json, created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s)""",
            (
                listing_id,
                payload["skill_id"],
                payload.get("version_id"),
                "system",
                payload.get("source_type", "local"),
                payload.get("source_repo"),
                payload.get("source_path"),
                payload.get("source_ref"),
                "draft",
                payload.get("trust_level", "untrusted"),
                payload.get("display_name") or skill["skill_name"],
                payload.get("display_description"),
                tags_json,
                payload.get("extra_meta_json"),
                now,
                now,
            ),
        )
    except Exception as exc:
        is_unique = False
        try:
            import psycopg.errors
            is_unique = isinstance(exc, psycopg.errors.UniqueViolation)
        except Exception:
            pass
        if not is_unique:
            is_unique = "unique" in str(exc).lower()
        if is_unique:
            raise ValueError("github source already imported") from exc
        raise
    return {"listing_id": listing_id}


def update_listing(conn, listing_id: str, payload: dict) -> dict:
    """Patch listing fields. Sets published_at when status transitions to published."""
    existing = fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (listing_id,))
    if not existing:
        raise ValueError(f"listing not found: {listing_id}")

    sets: list[str] = []
    params: list = []

    for field in ("display_name", "display_description", "trust_level", "version_id", "status", "extra_meta_json"):
        val = payload.get(field)
        if val is not None:
            sets.append(f"{field} = %s")
            params.append(val)

    if "tags" in payload and payload["tags"] is not None:
        sets.append("tags = %s")
        params.append(dumps_json(payload["tags"]))

    # Set published_at on first publish
    new_status = payload.get("status")
    if new_status == "published" and existing.get("status") != "published":
        sets.append("published_at = %s")
        params.append(utc_now_iso())

    if not sets:
        return existing

    sets.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(listing_id)

    execute(conn, f"UPDATE skill_market_listings SET {', '.join(sets)} WHERE listing_id = %s", tuple(params))

    return fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (listing_id,))


def list_listings(
    conn,
    *,
    status: Optional[str] = None,
    tag: Optional[str] = None,
    keyword: Optional[str] = None,
    include_all: bool = False,
) -> list[dict]:
    """List listings with optional filters. include_all=False returns only published."""
    query = """
        SELECT l.*, s.skill_name, s.skill_code, s.skill_category
        FROM skill_market_listings l
        JOIN skills s ON s.skill_id = l.skill_id
        WHERE 1=1
    """
    params: list = []

    if not include_all:
        query += " AND l.status = 'published'"
    elif status:
        query += " AND l.status = %s"
        params.append(status)

    if keyword:
        query += " AND (l.display_name ILIKE %s OR l.display_description ILIKE %s OR s.skill_name ILIKE %s)"
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        params.extend([like, like, like])

    if tag:
        # Exact tag match via jsonb containment (not substring ILIKE)
        query += " AND l.tags::jsonb @> %s::jsonb"
        params.append(dumps_json([tag]))

    query += " ORDER BY l.install_count DESC, l.created_at DESC"
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        row["tags"] = loads_json(row.get("tags"), [])
        row["extra_meta"] = loads_json(row.get("extra_meta_json"), {})
    return rows


def get_listing(conn, listing_id: str) -> Optional[dict]:
    """Get a single listing with skill info."""
    row = fetch_one(
        conn,
        """SELECT l.*, s.skill_name, s.skill_code, s.skill_category
           FROM skill_market_listings l
           JOIN skills s ON s.skill_id = l.skill_id
           WHERE l.listing_id = %s""",
        (listing_id,),
    )
    if row:
        row["tags"] = loads_json(row.get("tags"), [])
        row["extra_meta"] = loads_json(row.get("extra_meta_json"), {})
    return row


# ─── Install / Uninstall ─────────────────────────────────────────────


def install_skill(conn, listing_id: str, pin_version: bool = False) -> dict:
    """Idempotent, concurrency-safe install with re-activation support.

    The upsert only updates rows that are currently non-active, so repeated
    installs on already-active rows are true no-ops and do not inflate count.
    """
    user_id = _DEFAULT_USER

    # Verify listing exists and is published
    listing = fetch_one(conn, "SELECT * FROM skill_market_listings WHERE listing_id = %s", (listing_id,))
    if not listing:
        raise ValueError(f"listing not found: {listing_id}")
    if listing["status"] != "published":
        raise ValueError("can only install published listings")
    skill = fetch_one(conn, "SELECT status FROM skills WHERE skill_id = %s", (listing["skill_id"],))
    if not skill:
        raise ValueError(f"skill not found: {listing['skill_id']}")
    if skill.get("status") != "published":
        raise ValueError("can only install published skills")

    now = utc_now_iso()
    install_id = str(uuid.uuid4())

    # Atomic upsert:
    # - INSERT for first-time installs
    # - UPDATE only when existing row is non-active (reactivation path)
    # - No row returned when conflicting row is already active (idempotent no-op)
    upserted = fetch_one(
        conn,
        """INSERT INTO skill_installs
           (install_id, user_id, listing_id, installed_skill_id,
            installed_version_id, pin_version, status, installed_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, 'active', %s, %s)
           ON CONFLICT ON CONSTRAINT uq_installs_user_listing
           DO UPDATE SET status = 'active',
                         installed_skill_id = EXCLUDED.installed_skill_id,
                         installed_version_id = EXCLUDED.installed_version_id,
                         pin_version = EXCLUDED.pin_version,
                         updated_at = EXCLUDED.updated_at
           WHERE skill_installs.status <> 'active'
           RETURNING *""",
        (
            install_id,
            user_id,
            listing_id,
            listing["skill_id"],
            listing.get("version_id"),
            pin_version,
            now,
            now,
        ),
    )

    if upserted:
        # Only new insert or archived->active reactivation reaches here.
        execute(
            conn,
            "UPDATE skill_market_listings SET install_count = install_count + 1 WHERE listing_id = %s",
            (listing_id,),
        )
        return upserted

    # Idempotent path: already active row existed; read and return it.
    actual = fetch_one(
        conn,
        "SELECT * FROM skill_installs WHERE user_id = %s AND listing_id = %s",
        (user_id, listing_id),
    )
    if not actual:
        raise ValueError("install upsert failed: install record missing after conflict no-op")
    return actual


def uninstall_skill(conn, install_id: str) -> dict:
    """Soft delete: set status to archived, decrement install_count."""
    existing = fetch_one(conn, "SELECT * FROM skill_installs WHERE install_id = %s", (install_id,))
    if not existing:
        raise ValueError(f"install not found: {install_id}")

    if existing["status"] == "archived":
        return {"install_id": install_id, "status": "archived"}

    now = utc_now_iso()
    execute(
        conn,
        "UPDATE skill_installs SET status = 'archived', updated_at = %s WHERE install_id = %s",
        (now, install_id),
    )
    # Decrement install_count (floor at 0)
    execute(
        conn,
        """UPDATE skill_market_listings
           SET install_count = GREATEST(install_count - 1, 0)
           WHERE listing_id = %s""",
        (existing["listing_id"],),
    )
    return {"install_id": install_id, "status": "archived"}


def list_installs(conn, user_id: str, *, status: Optional[str] = None) -> list[dict]:
    """List installs for a user, joined with listing and skill info."""
    query = """
        SELECT i.*, l.display_name, l.display_description, l.trust_level, l.tags,
               s.skill_name, s.skill_code, s.skill_category, s.execution_profile
        FROM skill_installs i
        JOIN skill_market_listings l ON l.listing_id = i.listing_id
        JOIN skills s ON s.skill_id = i.installed_skill_id
        WHERE i.user_id = %s
          AND s.status = 'published'
    """
    params: list = [user_id]

    if status:
        query += " AND i.status = %s"
        params.append(status)
    else:
        query += " AND i.status = 'active'"

    query += " ORDER BY i.installed_at DESC"
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        row["tags"] = loads_json(row.get("tags"), [])
    return rows
