"""Stable identity markers for historical and Pi Default Agent metadata.

These helpers own no loop, database bootstrap, or business effect.  Historical
hidden Skill rows remain excluded from product lists, while the same adapter
identity is validated on the synthetic Pi Tool Runtime metadata.
"""

from __future__ import annotations

from typing import Any

from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER


def default_agent_substrate_exclusion_sql(
    skill_alias: str = "s",
    *,
    version_alias: str = "sv_default_agent",
) -> str:
    prefix = f"{skill_alias}." if skill_alias else ""
    return (
        "NOT EXISTS ("
        f"SELECT 1 FROM skill_versions {version_alias} "
        f"WHERE {version_alias}.skill_id = {prefix}skill_id "
        f"AND {version_alias}.is_published = 1 "
        f"AND {version_alias}.runtime_adapter = '{DEFAULT_AGENT_RUNTIME_ADAPTER}'"
        ")"
    )


def is_default_agent_runtime_adapter(value: Any) -> bool:
    return str(value or "").strip() == DEFAULT_AGENT_RUNTIME_ADAPTER
