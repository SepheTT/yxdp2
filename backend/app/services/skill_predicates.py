from __future__ import annotations

from typing import Any, Mapping


def _col(name: str, alias: str | None) -> str:
    return f"{alias}.{name}" if alias else name


def active_published_sql(alias: str | None = None) -> str:
    status_col = _col("status", alias)
    archived_col = _col("archived_at", alias)
    return (
        f"({status_col} = 'published' "
        f"AND NULLIF(BTRIM({archived_col}), '') IS NULL)"
    )


def drift_sql(alias: str | None = None) -> str:
    status_col = _col("status", alias)
    archived_col = _col("archived_at", alias)
    return (
        f"({status_col} != 'archived' "
        f"AND NULLIF(BTRIM({archived_col}), '') IS NOT NULL)"
    )


def _non_empty(value: Any) -> bool:
    return bool(str(value or "").strip())


def is_skill_drift(skill: Mapping[str, Any] | None) -> bool:
    if not skill:
        return False
    return (skill.get("status") or "") != "archived" and _non_empty(skill.get("archived_at"))


def is_skill_active_published(skill: Mapping[str, Any] | None) -> bool:
    if not skill:
        return False
    return (skill.get("status") or "") == "published" and not _non_empty(skill.get("archived_at"))
