"""Ordinary Agent catalog projections over existing Skill contracts.

This service never treats Published Skill as Agent. It narrows candidates to
explicitly enabled Product Profiles, then reuses the canonical exposure and
runtime resolver before returning business-facing fields.
"""
from __future__ import annotations

from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.agent_exposure_service import evaluate_agent_exposure

CATALOG_FILTERS = {"all", "created", "installed", "system"}


def _candidate_rows(conn: Any, *, user_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT s.skill_id, s.owner_user_id, s.visibility_scope, s.updated_at,
               EXISTS (
                   SELECT 1
                     FROM skill_installs i
                    WHERE i.installed_skill_id = s.skill_id
                      AND i.user_id = %s
                      AND i.status = 'active'
               ) AS installed
          FROM skills s
         WHERE s.agent_product_profile_json IS NOT NULL
           AND s.agent_product_profile_json->>'agent_enabled' = 'true'
         ORDER BY s.updated_at DESC, s.skill_id ASC
        """,
        (user_id,),
    )


def _candidate_row(conn: Any, skill_id: str, *, user_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.owner_user_id, s.visibility_scope, s.updated_at,
               EXISTS (
                   SELECT 1
                     FROM skill_installs i
                    WHERE i.installed_skill_id = s.skill_id
                      AND i.user_id = %s
                      AND i.status = 'active'
               ) AS installed
          FROM skills s
         WHERE s.skill_id = %s
           AND s.agent_product_profile_json IS NOT NULL
           AND s.agent_product_profile_json->>'agent_enabled' = 'true'
        """,
        (user_id, skill_id),
    )


def _projection(
    exposure: dict[str, Any],
    candidate: dict[str, Any],
    *,
    subject: dict[str, Any],
) -> dict[str, Any]:
    validation = ((exposure.get("profile") or {}).get("validation") or {})
    profile = validation.get("profile") or {}
    launch_contract = exposure.get("launch_contract") or {}
    result = {
        "agent_key": exposure["skill_id"],
        "profile": profile,
        "distribution_scope": exposure.get("visibility_scope"),
        "relations": {
            "created_by_me": str(candidate.get("owner_user_id") or "") == str(subject.get("user_id") or ""),
            "installed": bool(candidate.get("installed")),
            "system": exposure.get("visibility_scope") == "system",
            "shared": exposure.get("visibility_scope") == "shared",
        },
        "availability": {
            "can_browse": bool(exposure.get("can_browse")),
            "can_launch": bool(exposure.get("can_launch")),
            "mode": "launch" if exposure.get("can_launch") else "browse_only",
        },
        "launch_contract": launch_contract,
        "entry_shell_policy": exposure.get("entry_shell_policy"),
        "output_object_types": list(exposure.get("output_object_types") or []),
        "updated_at": candidate.get("updated_at"),
    }
    if str(subject.get("role") or "") == "admin":
        result["operations"] = {
            "resolved_version_id": exposure.get("resolved_version_id"),
            "relationship": exposure.get("relationship"),
        }
    return result


def _matches_filter(item: dict[str, Any], selected: str) -> bool:
    if selected == "all":
        return True
    relation = {
        "created": "created_by_me",
        "installed": "installed",
        "system": "system",
    }[selected]
    return bool((item.get("relations") or {}).get(relation))


def _matches_query(item: dict[str, Any], query: str | None) -> bool:
    needle = str(query or "").strip().lower()
    if not needle:
        return True
    profile = item.get("profile") or {}
    haystack = [
        profile.get("display_name"),
        profile.get("short_description"),
        *(profile.get("use_cases") or []),
        *(profile.get("tags") or []),
    ]
    return any(needle in str(value or "").lower() for value in haystack)


def list_agent_catalog(
    conn: Any,
    *,
    subject: dict[str, Any],
    page: int = 1,
    page_size: int = 24,
    query: str | None = None,
    category: str | None = None,
    catalog_filter: str = "all",
) -> dict[str, Any]:
    if catalog_filter not in CATALOG_FILTERS:
        raise ValueError("agent_catalog_filter_invalid")

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in _candidate_rows(conn, user_id=str(subject.get("user_id") or "")):
        skill_id = str(candidate.get("skill_id") or "")
        if not skill_id or skill_id in seen:
            continue
        seen.add(skill_id)
        exposure = evaluate_agent_exposure(conn, skill_id, subject=subject)
        if not exposure.get("can_browse"):
            continue
        item = _projection(exposure, candidate, subject=subject)
        if category and (item.get("profile") or {}).get("product_category") != category:
            continue
        if not _matches_filter(item, catalog_filter) or not _matches_query(item, query):
            continue
        items.append(item)

    total = len(items)
    start = (page - 1) * page_size
    return {
        "items": items[start : start + page_size],
        "page": page,
        "page_size": page_size,
        "total": total,
        "filter": catalog_filter,
    }


def get_agent_catalog_detail(
    conn: Any,
    skill_id: str,
    *,
    subject: dict[str, Any],
) -> dict[str, Any] | None:
    candidate = _candidate_row(
        conn,
        skill_id,
        user_id=str(subject.get("user_id") or ""),
    )
    if not candidate:
        return None
    exposure = evaluate_agent_exposure(conn, skill_id, subject=subject)
    if not exposure.get("can_browse"):
        return None
    return _projection(exposure, candidate, subject=subject)
