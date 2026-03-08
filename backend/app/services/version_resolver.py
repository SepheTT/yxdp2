"""Version resolution for skill execution.

Provides unified version resolution that respects install records
for general_flexible skills and falls back to latest published for
medical_strict skills.
"""
from __future__ import annotations

from typing import Optional

from app.core.database import fetch_one


def resolve_installed_version(
    conn,
    skill_id: str,
    *,
    user_id: str = "system",
) -> Optional[dict]:
    """Resolve version from skill_installs.installed_version_id.

    Only for general_flexible skills.

    Priority (hardcoded, unified across all paths):
    1. Caller's personal install (user_id=caller, status='active') → preferred
    2. System install (user_id='system', status='active') → fallback
    3. Neither → return None

    With uq_installs_user_skill constraint, each priority level has at most
    one record, so there's no ambiguity.
    """
    # Find the best install record (caller > system)
    install = fetch_one(
        conn,
        """SELECT i.installed_version_id, i.pin_version, i.install_id, i.user_id, i.listing_id
           FROM skill_installs i
           WHERE i.installed_skill_id = %s
             AND i.user_id IN (%s, 'system')
             AND i.status = 'active'
           ORDER BY (i.user_id = %s) DESC
           LIMIT 1""",
        (skill_id, user_id, user_id),
    )
    if not install:
        return None

    # pin_version=true → use installed_version_id; otherwise → latest published
    pinned_vid = install.get("installed_version_id") if install.get("pin_version") else None
    if pinned_vid:
        version = fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = %s",
            (pinned_vid,),
        )
        if not version:
            return None
        # Bundle readiness check
        if version.get("bundle_status") is not None and version.get("bundle_status") != "ready":
            return None
        return version

    # Not pinned → latest published
    return fetch_one(
        conn,
        """SELECT * FROM skill_versions
           WHERE skill_id = %s AND is_published = 1
             AND (bundle_status IS NULL OR bundle_status = 'ready')
           ORDER BY created_at DESC, skill_version_id DESC LIMIT 1""",
        (skill_id,),
    )


def resolve_effective_version(
    conn,
    skill_id: str,
    *,
    user_id: str = "system",
    execution_profile: str = "medical_strict",
) -> Optional[dict]:
    """Unified version resolution entry point.

    - general_flexible: Uses resolve_installed_version() with caller > system
      priority. No install → returns None (skill not executable).
    - medical_strict: Always latest published version (unchanged behavior).
    """
    if execution_profile == "general_flexible":
        return resolve_installed_version(conn, skill_id, user_id=user_id)

    # medical_strict: latest published (original behavior, unchanged)
    return fetch_one(
        conn,
        """SELECT * FROM skill_versions
           WHERE skill_id = %s AND is_published = 1
           ORDER BY created_at DESC LIMIT 1""",
        (skill_id,),
    )
