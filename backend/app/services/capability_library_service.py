"""Read-only unified Agent/Skill capability projection.

The projection owns no lifecycle or authorization state. It composes existing
Skill, Version, install, Product Profile and Runtime Resolver facts with a
constant number of database reads and returns only ordinary product fields.
"""
from __future__ import annotations

import re
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all, loads_json
from app.services.agent_product_profile_service import validate_agent_product_profile
from app.services.default_agent_chat_service import default_agent_substrate_exclusion_sql
from app.services.default_agent_capability_service import (
    evaluate_default_agent_auto_select,
    resolve_default_agent_execution_route,
)
from app.services.launch_contract_service import (
    infer_launch_contract,
    resolve_version_completion_contract,
)
from app.services.skill_runtime_policy import batch_resolve_runtime_policies
from app.services.skill_service import _normalize_output_object_types, resolve_preferred_entry_shell

PRESENTATIONS = {"all", "agent", "skill"}
RELATIONS = {"all", "created", "installed", "system", "shared"}

_PUBLIC_LAUNCH_CONTRACT_FIELDS = {
    "contract_schema_version",
    "mode",
    "entry_label",
    "result_surface",
    "supports_inline_edit",
    "export_formats",
    "history_mode",
    "runner_scope",
    "accepts_file_types",
    "requires_upload",
    "max_files_per_run",
    "max_file_size_mb",
    "needs_kb_docs",
    "needs_rule_assets",
    "generates_rule_assets",
    "needs_case_pdf",
    "input_mode",
    "inline_input_key",
}

# Default Agent delegation is gated on the completion contract, not on the
# launch entry. Legacy versions stay browsable and manually launchable; they
# just cannot be handed to a Child run until they declare a v3 completion.
_DELEGATE_REASON_MAP = {
    "legacy_v2": "completion_contract_legacy",
    "missing": "completion_contract_missing",
    "invalid": "completion_contract_invalid",
    "validator_unavailable": "completion_validator_unavailable",
}

_PUBLIC_REASON_MAP = {
    "archived": "unavailable",
    "drift_repair_required": "unavailable",
    "not_published": "unavailable",
    "no_published_version": "version_unavailable",
    "runtime_not_ready": "runtime_unavailable",
    "not_general_flexible": "launch_unavailable",
    "install_required": "install_required",
    "skill_not_found": "permission_denied",
}


def _owner_id(skill: dict[str, Any]) -> str:
    return str(skill.get("owner_user_id") or skill.get("updated_by") or "system")


def _candidate_rows(conn: Any, *, subject: dict[str, Any]) -> list[dict[str, Any]]:
    role = str(subject.get("role") or "viewer")
    user_id = str(subject.get("user_id") or "")
    params: list[Any] = []
    if role == "admin":
        entitlement_sql = "TRUE"
    elif role == "viewer":
        entitlement_sql = "s.visibility_scope IN ('system', 'shared')"
    else:
        entitlement_sql = """(
            COALESCE(NULLIF(BTRIM(s.owner_user_id), ''), NULLIF(BTRIM(s.updated_by), ''), 'system') = %s
            OR s.visibility_scope IN ('system', 'shared')
            OR EXISTS (
                SELECT 1 FROM skill_installs entitlement_install
                 WHERE entitlement_install.installed_skill_id = s.skill_id
                   AND entitlement_install.user_id = %s
                   AND entitlement_install.status = 'active'
            )
        )"""
        params.extend([user_id, user_id])

    return list(fetch_all(
        conn,
        f"""SELECT s.*,
                   (SELECT COUNT(*) FROM skill_versions published_count
                     WHERE published_count.skill_id = s.skill_id
                       AND published_count.is_published = 1) AS published_version_count
              FROM skills s
             WHERE s.status = 'published'
               AND NULLIF(BTRIM(COALESCE(s.archived_at, '')), '') IS NULL
               AND NULLIF(BTRIM(COALESCE(s.replaced_by_skill_id, '')), '') IS NULL
               AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_capability_hidden')}
               AND {entitlement_sql}
             ORDER BY s.updated_at DESC, s.skill_id ASC""",
        tuple(params),
    ) or [])


def _listing_map(conn: Any, skill_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not skill_ids:
        return {}
    rows = fetch_all(
        conn,
        """SELECT DISTINCT ON (skill_id)
                  skill_id, display_name, display_description, tags, status, updated_at
             FROM skill_market_listings
            WHERE skill_id = ANY(%s)
            ORDER BY skill_id, (status = 'published') DESC, updated_at DESC NULLS LAST""",
        (skill_ids,),
    )
    return {str(row.get("skill_id") or ""): dict(row) for row in rows or []}


def _safe_tags(value: Any) -> list[str]:
    parsed = value if isinstance(value, list) else loads_json(value, [])
    if not isinstance(parsed, list):
        return []
    return list(dict.fromkeys(str(item).strip() for item in parsed if str(item or "").strip()))


def _public_launch_contract(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {key: value[key] for key in _PUBLIC_LAUNCH_CONTRACT_FIELDS if key in value}


def _matches_query(item: dict[str, Any], query: str) -> bool:
    needles = [
        token for token in re.split(r"[\s,，;；|/]+", query.strip().lower())
        if token
    ]
    if not needles:
        return True
    display = item["display"]
    haystack = [
        display.get("name"),
        display.get("description"),
        display.get("category"),
        *display.get("tags", []),
        *item.get("_search_terms", []),
    ]
    searchable = "\n".join(str(value or "").lower() for value in haystack)
    return any(needle in searchable for needle in needles)


def _matches_relation(item: dict[str, Any], relation: str) -> bool:
    if relation == "all":
        return True
    key = {
        "created": "created_by_me",
        "installed": "installed",
        "system": "system",
        "shared": "shared",
    }[relation]
    return bool(item["relations"].get(key))


def _facet_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "all": len(items),
        "agent": sum(item["presentation"] == "agent" for item in items),
        "skill": sum(item["presentation"] == "skill" for item in items),
        "created": sum(bool(item["relations"]["created_by_me"]) for item in items),
        "installed": sum(bool(item["relations"]["installed"]) for item in items),
        "system": sum(bool(item["relations"]["system"]) for item in items),
        "shared": sum(bool(item["relations"]["shared"]) for item in items),
    }


def list_capability_library(
    conn: Any,
    *,
    subject: dict[str, Any],
    presentation: str = "all",
    relation: str = "all",
    query: str | None = None,
    category: str | None = None,
    page: int = 1,
    page_size: int = 24,
) -> dict[str, Any]:
    if presentation not in PRESENTATIONS:
        raise ValueError("capability_presentation_invalid")
    if relation not in RELATIONS:
        raise ValueError("capability_relation_invalid")

    candidates = _candidate_rows(conn, subject=subject)
    # Defensive de-duplication protects the product contract even if future SQL
    # joins accidentally multiply a Skill row.
    skill_map = {
        str(row.get("skill_id") or ""): dict(row)
        for row in candidates
        if str(row.get("skill_id") or "").strip()
    }
    skill_ids = list(skill_map)
    runtime_map = batch_resolve_runtime_policies(
        conn,
        skill_ids,
        user_id=str(subject.get("user_id") or ""),
        is_admin=str(subject.get("role") or "") == "admin",
        purpose="capability_library",
        require_general=False,
        prefetched_skills=skill_map,
    )
    listings = _listing_map(conn, skill_ids)
    role = str(subject.get("role") or "viewer")
    user_id = str(subject.get("user_id") or "")
    agent_detail_flag = bool(get_settings().feature_agent_catalog_v1)

    projected: list[dict[str, Any]] = []
    for skill_id in skill_ids:
        skill = skill_map[skill_id]
        runtime = runtime_map.get(skill_id, {})
        version = runtime.get("version") or {}
        listing = listings.get(skill_id, {})
        profile_validation = validate_agent_product_profile(skill.get("agent_product_profile_json"))
        profile = profile_validation.get("profile") or {}
        is_agent = bool(profile_validation.get("valid") and profile.get("agent_enabled"))

        inferred_contract = infer_launch_contract(skill=skill, version=version or None)
        launch_contract = _public_launch_contract(inferred_contract)
        output_types = _normalize_output_object_types(
            loads_json(version.get("output_object_types_json"), version.get("output_object_types_json")),
            execution_profile=str(skill.get("execution_profile") or ""),
            runtime_mode=str(version.get("runtime_mode") or "default"),
        ) if version else []
        entry_shell_policy = str(version.get("entry_shell_policy") or "").strip() or None
        preferred_entry_shell = resolve_preferred_entry_shell(
            skill,
            version or None,
            launch_contract=inferred_contract,
        )
        execution_route = resolve_default_agent_execution_route(preferred_entry_shell)
        listing_tags = _safe_tags(listing.get("tags"))
        display = {
            "name": str(profile.get("display_name") if is_agent else skill.get("skill_name") or "未命名能力"),
            "description": (
                str(profile.get("short_description") or "").strip() or None
                if is_agent
                else str(
                    listing.get("display_description")
                    or version.get("clinical_intent")
                    or ""
                ).strip() or None
            ),
            "category": str(
                profile.get("product_category") if is_agent else skill.get("skill_category") or ""
            ).strip() or None,
            "tags": _safe_tags(profile.get("tags")) if is_agent else listing_tags,
        }
        relations = {
            "created_by_me": _owner_id(skill) == user_id,
            "installed": bool(runtime.get("is_installed")),
            "system": str(skill.get("visibility_scope") or "user") == "system",
            "shared": str(skill.get("visibility_scope") or "user") == "shared",
        }
        can_launch = role != "viewer" and bool(runtime.get("can_run"))
        reason = "viewer_browse_only" if role == "viewer" else (
            None if can_launch else _PUBLIC_REASON_MAP.get(str(runtime.get("reason") or ""), "unavailable")
        )
        # The authoritative resolver reads the raw persisted contract, so a row
        # that slipped past a write-side gate is still refused here.
        completion = resolve_version_completion_contract(version or None, skill=skill)
        if execution_route == "child_run":
            can_delegate = can_launch and completion.is_valid_v3
            delegate_reason = (
                None
                if can_delegate
                else (
                    _DELEGATE_REASON_MAP.get(completion.status, "completion_contract_invalid")
                    if can_launch
                    else reason
                )
            )
        else:
            # Entry Shell capabilities are a hand-off, not a Child run, so they
            # carry no Child completion obligation.
            can_delegate = can_launch
            delegate_reason = None if can_delegate else reason
        can_manage = role != "viewer" and (role == "admin" or relations["created_by_me"])
        published_version_count = int(skill.get("published_version_count") or 0)
        auto_select = evaluate_default_agent_auto_select(
            skill=skill,
            version=version or None,
            published_version_count=published_version_count,
            role=role,
            can_run=can_launch,
            display_name=str(display.get("name") or ""),
            display_description=str(display.get("description") or ""),
            execution_route=execution_route,
            require_opt_in=True,
        )
        agent_detail_available = bool(
            is_agent
            and agent_detail_flag
            and runtime.get("can_run")
            and published_version_count == 1
            and launch_contract.get("mode")
            and output_types
        )
        projected.append({
            "skill_id": skill_id,
            "presentation": "agent" if is_agent else "skill",
            "display": display,
            "relations": relations,
            "install": {
                "install_id": runtime.get("active_install_id"),
                "installed_at": runtime.get("active_installed_at"),
            },
            "availability": {
                "can_browse": True,
                "can_launch": can_launch,
                "reason": reason,
                "can_delegate": can_delegate,
                "delegate_reason": delegate_reason,
                "can_auto_select": bool(auto_select["eligible"]),
                "auto_select_reason": auto_select["reason"],
            },
            "completion_contract": {
                "status": completion.status,
                "kind": completion.kind,
                "formats": completion.formats,
            },
            "lifecycle": {
                "status": "published",
                "can_edit": can_manage,
                "can_share": can_manage,
                "can_archive": can_manage,
                "can_delete": can_manage,
                "can_uninstall": role in {"member", "admin"} and relations["installed"],
            },
            "launch_contract": launch_contract,
            "resolved_version_id": version.get("skill_version_id") or None,
            "execution_route": execution_route,
            "entry_shell_policy": entry_shell_policy,
            "preferred_entry_shell": preferred_entry_shell,
            "output_object_types": output_types,
            "agent_detail_available": agent_detail_available,
            "_search_terms": [
                skill.get("skill_name"),
                version.get("clinical_intent"),
                listing.get("display_name"),
                listing.get("display_description"),
                *(profile.get("use_cases") or []),
            ],
        })

    normalized_query = str(query or "").strip()
    normalized_category = str(category or "").strip()
    scoped = [
        item for item in projected
        if (not normalized_category or item["display"].get("category") == normalized_category)
        and _matches_query(item, normalized_query)
    ]
    facets = _facet_counts(scoped)
    filtered = [
        item for item in scoped
        if (presentation == "all" or item["presentation"] == presentation)
        and _matches_relation(item, relation)
    ]
    for item in filtered:
        item.pop("_search_terms", None)
    total = len(filtered)
    start = (page - 1) * page_size
    return {
        "items": filtered[start:start + page_size],
        "facets": facets,
        "page": page,
        "page_size": page_size,
        "total": total,
    }
