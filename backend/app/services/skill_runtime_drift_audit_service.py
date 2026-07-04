"""Read-only drift audit for PR 1C runtime policy rollout."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.core.database import fetch_all

SKILL_RUNTIME_DRIFT_AUDIT_SCHEMA_VERSION = "skill-runtime-policy-drift-audit/v1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _rows(rows: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in (rows or [])]


def build_skill_runtime_drift_audit(conn: Any, *, limit: int = 500) -> dict[str, Any]:
    """Return legacy runtime-policy drift without mutating the database."""
    safe_limit = max(1, min(int(limit or 500), 5000))
    ignored_system_installs = _rows(
        fetch_all(
            conn,
            """
            SELECT s.skill_id, s.skill_name, s.status AS skill_status,
                   COALESCE(NULLIF(BTRIM(s.visibility_scope), ''), 'user') AS visibility_scope,
                   s.owner_user_id, s.updated_by,
                   si.install_id, si.user_id AS install_user_id,
                   si.installed_version_id, si.pin_version,
                   si.status AS install_status, si.listing_id,
                   l.status AS listing_status
              FROM skill_installs si
              JOIN skills s ON s.skill_id = si.installed_skill_id
              LEFT JOIN skill_market_listings l ON l.listing_id = si.listing_id
             WHERE si.status = 'active'
               AND si.user_id IN ('system', 'default')
               AND COALESCE(NULLIF(BTRIM(s.visibility_scope), ''), 'user') <> 'system'
             ORDER BY s.updated_at DESC NULLS LAST, s.skill_id, si.user_id
             LIMIT %s
            """,
            (safe_limit,),
        )
    )
    system_visibility_grandfather = _rows(
        fetch_all(
            conn,
            """
            SELECT s.skill_id, s.skill_name, s.status AS skill_status,
                   COALESCE(NULLIF(BTRIM(s.visibility_scope), ''), 'user') AS visibility_scope,
                   s.owner_user_id, s.updated_by,
                   COUNT(si.install_id) FILTER (
                       WHERE si.status = 'active' AND si.user_id IN ('system', 'default')
                   ) AS system_install_count,
                   COUNT(l.listing_id) FILTER (WHERE l.status = 'published') AS published_listing_count
              FROM skills s
              LEFT JOIN skill_installs si ON si.installed_skill_id = s.skill_id
              LEFT JOIN skill_market_listings l ON l.skill_id = s.skill_id
             WHERE COALESCE(NULLIF(BTRIM(s.visibility_scope), ''), 'user') = 'system'
             GROUP BY s.skill_id, s.skill_name, s.status, s.visibility_scope, s.owner_user_id, s.updated_by
             ORDER BY s.updated_at DESC NULLS LAST, s.skill_id
             LIMIT %s
            """,
            (safe_limit,),
        )
    )
    missing_visibility_values = _rows(
        fetch_all(
            conn,
            """
            SELECT s.skill_id, s.skill_name, s.status AS skill_status,
                   s.visibility_scope, s.owner_user_id, s.updated_by
              FROM skills s
             WHERE s.visibility_scope IS NULL OR NULLIF(BTRIM(s.visibility_scope), '') IS NULL
             ORDER BY s.updated_at DESC NULLS LAST, s.skill_id
             LIMIT %s
            """,
            (safe_limit,),
        )
    )
    invalid_runtime_pins = _rows(
        fetch_all(
            conn,
            """
            SELECT s.skill_id, s.skill_name, s.status AS skill_status,
                   COALESCE(NULLIF(BTRIM(s.visibility_scope), ''), 'user') AS visibility_scope,
                   si.install_id, si.user_id AS install_user_id,
                   si.installed_version_id, si.pin_version,
                   sv.skill_version_id,
                   sv.is_published,
                   sv.bundle_status
              FROM skill_installs si
              JOIN skills s ON s.skill_id = si.installed_skill_id
              LEFT JOIN skill_versions sv
                ON sv.skill_version_id = si.installed_version_id
               AND sv.skill_id = si.installed_skill_id
             WHERE si.status = 'active'
               AND si.pin_version = TRUE
               AND NULLIF(BTRIM(si.installed_version_id), '') IS NOT NULL
               AND (
                    sv.skill_version_id IS NULL
                    OR COALESCE(sv.is_published, 0) <> 1
                    OR (sv.bundle_status IS NOT NULL AND sv.bundle_status <> 'ready')
               )
             ORDER BY s.updated_at DESC NULLS LAST, s.skill_id, si.user_id
             LIMIT %s
            """,
            (safe_limit,),
        )
    )
    return {
        "schema_version": SKILL_RUNTIME_DRIFT_AUDIT_SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "limit": safe_limit,
        "summary": {
            "ignored_system_install_count": len(ignored_system_installs),
            "system_visibility_grandfather_count": len(system_visibility_grandfather),
            "missing_visibility_count": len(missing_visibility_values),
            "invalid_runtime_pin_count": len(invalid_runtime_pins),
        },
        "ignored_system_installs": ignored_system_installs,
        "system_visibility_grandfather": system_visibility_grandfather,
        "missing_visibility_values": missing_visibility_values,
        "invalid_runtime_pins": invalid_runtime_pins,
    }
