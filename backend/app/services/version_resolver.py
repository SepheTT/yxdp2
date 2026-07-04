"""Version resolution for skill execution.

Provides unified version resolution for execution. For general_flexible
skills, personal installs grant run permission; system/default install rows
only pin versions for skills distributed with visibility_scope='system'.
medical_strict skills keep the historical latest-published behavior.
"""
from __future__ import annotations

from typing import Optional

from app.core.database import fetch_all, fetch_one
from app.services.skill_runtime_policy import resolve_runtime_policy


def resolve_installed_version(
    conn,
    skill_id: str,
    *,
    user_id: str = "system",
) -> Optional[dict]:
    """Resolve the caller's runnable general_flexible version.

    Current-user install pins win. System/default pins are honored only when
    the skill is system-distributed; they no longer unlock market/shared skills.
    """
    decision = resolve_runtime_policy(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=False,
        purpose="version_resolver",
        require_general=True,
        fetch_one_fn=fetch_one,
        fetch_all_fn=fetch_all,
    )
    if not decision.get("can_run"):
        return None
    return decision.get("version")


def resolve_effective_version(
    conn,
    skill_id: str,
    *,
    user_id: str = "system",
    execution_profile: str = "medical_strict",
) -> Optional[dict]:
    """Unified version resolution entry point.

    - general_flexible: Uses resolve_installed_version(). No personal install,
      owner/admin access, or system distribution → returns None.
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
