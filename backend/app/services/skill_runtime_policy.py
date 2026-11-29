"""Central runtime access policy for general skill execution.

This policy separates distribution from install:
- user installs grant the current user run permission;
- visibility_scope='system' grants system distribution;
- visibility_scope='shared' grants shared distribution to authenticated members;
- system/default install rows are only version pins for system-distributed skills.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from app.core.database import fetch_all as _fetch_all, fetch_one as _fetch_one, loads_json
from app.services.clinical_method_bundle_service import CLINICAL_EVENT_RUNTIME_ADAPTER
from app.services.skill_predicates import is_skill_active_published, is_skill_drift

logger = logging.getLogger(__name__)

RuntimePolicyPurpose = str

_SYSTEM_INSTALL_USERS = {"system", "default"}
_RUNTIME_POLICY_MODES = {"off", "shadow", "enforce"}


def published_ready_pin_version_sql(*, skill_alias: str = "s", install_alias: str = "si") -> str:
    """SQL expression for list projections that mirrors runtime pin eligibility.

    If an active install is pinned, candidate lists must honor that pin exactly:
    invalid pins are blocked by the downstream skill_versions JOIN/WHERE instead
    of silently falling back to the latest published version. Only unpinned
    installs may fall back to the latest published version.
    """
    return f"""CASE
                WHEN {install_alias}.pin_version
                 AND NULLIF(BTRIM({install_alias}.installed_version_id), '') IS NOT NULL
                THEN {install_alias}.installed_version_id
              END"""


def invalid_pinned_install_exclusion_sql(*, skill_alias: str = "s", pin_alias: str = "si_pin") -> str:
    """SQL predicate that blocks candidate fallback when an active pin is invalid.

    The predicate has one `%s` placeholder: the current actor user_id. It checks
    current-user pins, plus system/default pins only for system-distributed skills.
    """
    return f"""NOT EXISTS (
                SELECT 1
                  FROM skill_installs {pin_alias}
                 WHERE {pin_alias}.installed_skill_id = {skill_alias}.skill_id
                   AND {pin_alias}.status = 'active'
                   AND {pin_alias}.pin_version
                   AND (
                        {pin_alias}.user_id = %s
                        OR ({skill_alias}.visibility_scope = 'system' AND {pin_alias}.user_id IN ('system', 'default'))
                   )
                   AND NOT EXISTS (
                        SELECT 1
                          FROM skill_versions sv_pin
                         WHERE sv_pin.skill_version_id = {pin_alias}.installed_version_id
                           AND sv_pin.skill_id = {skill_alias}.skill_id
                           AND sv_pin.is_published = 1
                           AND {_bundle_candidate_sql('sv_pin')}
                           AND (COALESCE(sv_pin.runtime_mode, 'default') <> 'deep_agent' OR sv_pin.runtime_status = 'ready')
                   )
              )"""


def _owner_id(skill: dict[str, Any]) -> str:
    return str(skill.get("owner_user_id") or skill.get("updated_by") or "system")


def _is_system_actor(user_id: str | None) -> bool:
    return str(user_id or "").strip() in _SYSTEM_INSTALL_USERS


def _install_priority(row: dict[str, Any], user_id: str) -> int:
    install_user = str(row.get("install_user_id") or row.get("user_id") or "")
    if install_user == user_id and not _is_system_actor(user_id):
        return 30
    if install_user == "system":
        return 20
    if install_user == "default":
        return 10
    return 0


def _pick_install(
    rows: list[dict[str, Any]],
    *,
    user_id: str,
    system_distribution: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    user_install: dict[str, Any] | None = None
    system_pin: dict[str, Any] | None = None

    for row in rows:
        install_user = str(row.get("install_user_id") or row.get("user_id") or "")
        if install_user == user_id and not _is_system_actor(user_id):
            if user_install is None or _install_priority(row, user_id) > _install_priority(user_install, user_id):
                user_install = row
        elif system_distribution and install_user in _SYSTEM_INSTALL_USERS:
            if system_pin is None or _install_priority(row, user_id) > _install_priority(system_pin, user_id):
                system_pin = row
    return user_install, system_pin


def _pick_legacy_system_install(rows: list[dict[str, Any]], *, user_id: str) -> dict[str, Any] | None:
    system_rows = [
        row for row in rows
        if str(row.get("install_user_id") or row.get("user_id") or "") in _SYSTEM_INSTALL_USERS
    ]
    if not system_rows:
        return None
    return sorted(system_rows, key=lambda row: _install_priority(row, user_id), reverse=True)[0]


def _runtime_policy_enforcement_mode() -> str:
    try:
        from app.core.config import get_settings

        mode = str(getattr(get_settings(), "runtime_policy_enforcement", "enforce") or "enforce").strip().lower()
    except Exception:  # noqa: BLE001 - policy must fail closed if settings cannot load.
        mode = "enforce"
    return mode if mode in _RUNTIME_POLICY_MODES else "enforce"


def _legacy_unbundled_content_workflow(version: dict[str, Any]) -> bool:
    """A historic publish left a no-bundle workflow in install staging."""
    meta = loads_json(version.get("authoring_meta_json"), {}) or {}
    definition = loads_json(version.get("compiled_dsl_json"), {}) or {}
    if not isinstance(meta, dict) or not isinstance(definition, dict) or not isinstance(meta.get("content_release", {}), dict):
        return False
    return bool(version.get("bundle_status") == "staging"
        and version.get("source_type") == "content_release"
        and version.get("runtime_mode") == "workflow"
        and not version.get("bundle_root_path") and not version.get("package_id")
        and version.get("is_published") and version.get("snapshot_digest")
        and definition.get("format") == "general_workflow_v2"
        and (meta.get("content_release") or {}).get("schema_version") == "content_release_general_install/v1")


def _bundle_candidate_sql(alias: str = "") -> str:
    a = alias + "." if alias else ""
    return f"""({a}bundle_status IS NULL OR {a}bundle_status = 'ready' OR (
        {a}bundle_status = 'staging' AND {a}source_type = 'content_release'
        AND {a}runtime_mode = 'workflow' AND {a}is_published = 1
        AND {a}bundle_root_path IS NULL AND {a}package_id IS NULL
        AND {a}snapshot_digest IS NOT NULL))"""


def _verify_legacy_content_workflow(conn: Any, version: dict[str, Any]) -> bool:
    if not _legacy_unbundled_content_workflow(version):
        return False
    from app.services.content_deployment_service import _check_general_batch_target
    release = loads_json(version.get("authoring_meta_json"), {})["content_release"]
    item = _fetch_one(conn, "SELECT * FROM content_deployment_items WHERE import_id=%s AND asset_key=%s",
                      (release.get("deployment_id"), release.get("asset_key")))
    refs = loads_json((item or {}).get("target_refs_json"), {}) or {}
    if (not item or item.get("family") != "general_workflow_v2"
            or refs.get("skill_version_id") != version.get("skill_version_id")):
        return False
    try:
        _check_general_batch_target(conn, item, refs, published=True)
    except (ValueError, KeyError, TypeError):
        return False
    return True


def _latest_published_version(
    conn: Any,
    skill_id: str,
    *,
    fetch_one_fn: Callable[..., Any],
) -> dict[str, Any] | None:
    return fetch_one_fn(
        conn,
        f"""SELECT *
           FROM skill_versions
           WHERE skill_id = %s AND is_published = 1
             AND {_bundle_candidate_sql()}
           ORDER BY created_at DESC, skill_version_id DESC LIMIT 1""",
        (skill_id,),
    )


def _version_by_id(
    conn: Any,
    version_id: str,
    skill_id: str,
    *,
    require_published: bool,
    fetch_one_fn: Callable[..., Any],
) -> dict[str, Any] | None:
    published_sql = "AND is_published = 1" if require_published else ""
    return fetch_one_fn(
        conn,
        f"""SELECT *
            FROM skill_versions
            WHERE skill_version_id = %s
              AND skill_id = %s
              {published_sql}
              AND {_bundle_candidate_sql()}
            LIMIT 1""",
        (version_id, skill_id),
    )


def resolve_runtime_policy(
    conn: Any,
    skill_id: str,
    *,
    user_id: str = "system",
    is_admin: bool = False,
    purpose: RuntimePolicyPurpose = "ordinary_run",
    require_general: bool = True,
    explicit_version_id: Optional[str] = None,
    require_published_version: bool = True,
    prefetched_skill: dict[str, Any] | None = None,
    fetch_one_fn: Callable[..., Any] = _fetch_one,
    fetch_all_fn: Callable[..., Any] = _fetch_all,
) -> dict[str, Any]:
    """Return the effective runtime authorization and version decision."""
    decision: dict[str, Any] = {
        "can_run": False,
        "skill": None,
        "version": None,
        "version_id": None,
        "relationship": None,
        "reason": None,
        "requires_install": False,
        "used_system_distribution_pin": False,
        "effective_install_source": None,
        "is_owner": False,
        "is_installed": False,
        "active_install_id": None,
        "active_installed_at": None,
        "purpose": purpose,
        "enforcement_mode": _runtime_policy_enforcement_mode(),
        "legacy_system_install_ignored": False,
        "legacy_runtime_policy_mismatch": False,
    }

    skill = prefetched_skill
    if skill is None:
        skill = fetch_one_fn(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        decision["reason"] = "skill_not_found"
        return decision
    decision["skill"] = skill

    owner_id = _owner_id(skill)
    is_owner = (owner_id == user_id) or bool(is_admin)
    decision["is_owner"] = is_owner

    if skill.get("status") == "archived":
        decision["reason"] = "archived"
        return decision
    if is_skill_drift(skill):
        decision["reason"] = "drift_repair_required"
        return decision
    if not is_skill_active_published(skill):
        decision["reason"] = "not_published"
        return decision

    visibility_scope = str(skill.get("visibility_scope") or "user")
    system_distribution = visibility_scope == "system"
    shared_distribution = visibility_scope == "shared"

    install_rows = fetch_all_fn(
        conn,
        """SELECT install_id, user_id AS install_user_id,
                  installed_version_id, pin_version, listing_id, installed_at
             FROM skill_installs
            WHERE installed_skill_id = %s
              AND user_id IN (%s, 'system', 'default')
              AND status = 'active'
            ORDER BY (user_id = %s) DESC, installed_at DESC NULLS LAST""",
        (skill_id, user_id, user_id),
    )
    install_rows_list = list(install_rows or [])
    user_install, system_pin = _pick_install(
        install_rows_list,
        user_id=user_id,
        system_distribution=system_distribution,
    )
    if user_install:
        decision["is_installed"] = True
        decision["active_install_id"] = user_install.get("install_id")
        decision["active_installed_at"] = user_install.get("installed_at")
    legacy_system_install = _pick_legacy_system_install(install_rows_list, user_id=user_id)
    legacy_mismatch = bool(
        legacy_system_install
        and not system_distribution
        and not shared_distribution
        and not user_install
        and not is_owner
    )
    decision["legacy_system_install_ignored"] = legacy_mismatch
    legacy_mode_allows = legacy_mismatch and decision["enforcement_mode"] in {"off", "shadow"}

    if is_admin:
        decision["relationship"] = "admin"
        decision["effective_install_source"] = "admin"
    elif owner_id == user_id:
        decision["relationship"] = "owner"
        decision["effective_install_source"] = "owner"
    elif user_install:
        decision["relationship"] = "user_install"
        decision["effective_install_source"] = "user"
    elif system_distribution:
        decision["relationship"] = "system_distribution"
        if system_pin:
            decision["used_system_distribution_pin"] = bool(system_pin.get("pin_version"))
            decision["effective_install_source"] = str(system_pin.get("install_user_id") or "system")
        else:
            decision["effective_install_source"] = "system_distribution"
    elif shared_distribution:
        decision["relationship"] = "shared_distribution"
        decision["effective_install_source"] = "shared_distribution"
    elif legacy_mode_allows and legacy_system_install:
        decision["relationship"] = "legacy_system_install"
        decision["effective_install_source"] = str(legacy_system_install.get("install_user_id") or "system")
        decision["legacy_runtime_policy_mismatch"] = True
        if decision["enforcement_mode"] == "shadow":
            logger.warning(
                "runtime_policy_shadow_mismatch path=%s actor_user_id=%s skill_id=%s "
                "old_decision=can_run new_decision=install_required reason=legacy_system_install_non_system_skill",
                purpose,
                user_id,
                skill_id,
            )
    else:
        decision["relationship"] = "install_required"
        decision["requires_install"] = True
        decision["reason"] = "install_required"
        return decision

    pinned_version_id = None
    if explicit_version_id:
        version = _version_by_id(
            conn,
            explicit_version_id,
            skill_id,
            require_published=require_published_version,
            fetch_one_fn=fetch_one_fn,
        )
    else:
        if user_install and user_install.get("pin_version"):
            pinned_version_id = str(user_install.get("installed_version_id") or "").strip() or None
            if not pinned_version_id:
                decision["reason"] = "no_published_version"
                return decision
        elif system_distribution and system_pin and system_pin.get("pin_version"):
            pinned_version_id = str(system_pin.get("installed_version_id") or "").strip() or None
            decision["used_system_distribution_pin"] = True
            if not pinned_version_id:
                decision["reason"] = "no_published_version"
                return decision
        elif legacy_mode_allows and legacy_system_install and legacy_system_install.get("pin_version"):
            pinned_version_id = str(legacy_system_install.get("installed_version_id") or "").strip() or None
            if not pinned_version_id:
                decision["reason"] = "no_published_version"
                return decision

        if pinned_version_id:
            version = _version_by_id(
                conn,
                pinned_version_id,
                skill_id,
                require_published=True,
                fetch_one_fn=fetch_one_fn,
            )
        else:
            version = _latest_published_version(conn, skill_id, fetch_one_fn=fetch_one_fn)

    if not version:
        decision["reason"] = "no_published_version"
        return decision
    from app.services.managed_workflow import private_step
    if private_step(version) is not None:
        decision['reason'] = 'no_published_version'
        return decision
    if str(version.get("bundle_status") or "ready") != "ready" and not _verify_legacy_content_workflow(conn, version):
        decision["reason"] = "no_published_version"
        return decision

    if require_general:
        runtime_adapter = str(version.get("runtime_adapter") or "").strip()
        if skill.get("execution_profile") != "general_flexible" and runtime_adapter != CLINICAL_EVENT_RUNTIME_ADAPTER:
            decision["reason"] = "not_general_flexible"
            return decision

    runtime_mode = version.get("runtime_mode") or "default"
    if runtime_mode == "deep_agent" and version.get("runtime_status") != "ready":
        decision["version"] = version
        decision["version_id"] = version.get("skill_version_id")
        decision["reason"] = "runtime_not_ready"
        return decision

    decision["can_run"] = True
    decision["version"] = version
    decision["version_id"] = version.get("skill_version_id")
    return decision


def has_active_user_install(
    conn: Any,
    skill_id: str,
    *,
    user_id: str,
    fetch_one_fn: Callable[..., Any] = _fetch_one,
) -> bool:
    """Return whether this exact user owns an active install for the Skill."""
    if _is_system_actor(user_id):
        return False
    return bool(fetch_one_fn(
        conn,
        """SELECT 1
             FROM skill_installs
            WHERE installed_skill_id = %s
              AND user_id = %s
              AND status = 'active'
            LIMIT 1""",
        (skill_id, user_id),
    ))


def batch_resolve_runtime_policies(
    conn: Any,
    skill_ids: list[str],
    *,
    user_id: str,
    is_admin: bool = False,
    purpose: RuntimePolicyPurpose = "capability_library",
    require_general: bool = False,
    prefetched_skills: dict[str, dict[str, Any]] | None = None,
    fetch_all_fn: Callable[..., Any] = _fetch_all,
) -> dict[str, dict[str, Any]]:
    """Resolve many Skills through ``resolve_runtime_policy`` with three batch reads.

    The authorization/version algorithm remains owned by the single resolver;
    only its database lookups are served from prefetched maps so list surfaces do
    not perform per-card database round trips.
    """
    ordered_ids = list(dict.fromkeys(str(value) for value in skill_ids if str(value).strip()))
    if not ordered_ids:
        return {}

    skill_map = dict(prefetched_skills or {})
    missing_ids = [skill_id for skill_id in ordered_ids if skill_id not in skill_map]
    if missing_ids:
        rows = fetch_all_fn(conn, "SELECT * FROM skills WHERE skill_id = ANY(%s)", (missing_ids,))
        skill_map.update({str(row["skill_id"]): dict(row) for row in rows or []})

    install_rows = fetch_all_fn(
        conn,
        """SELECT install_id, installed_skill_id, user_id AS install_user_id,
                  installed_version_id, pin_version, listing_id, installed_at
             FROM skill_installs
            WHERE installed_skill_id = ANY(%s)
              AND user_id IN (%s, 'system', 'default')
              AND status = 'active'
            ORDER BY installed_skill_id, (user_id = %s) DESC, installed_at DESC NULLS LAST""",
        (ordered_ids, user_id, user_id),
    )
    installs_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in install_rows or []:
        installs_by_skill.setdefault(str(row.get("installed_skill_id") or ""), []).append(dict(row))

    version_rows = fetch_all_fn(
        conn,
        """SELECT *
             FROM skill_versions
            WHERE skill_id = ANY(%s)
            ORDER BY skill_id, created_at DESC, skill_version_id DESC""",
        (ordered_ids,),
    )
    versions_by_skill: dict[str, list[dict[str, Any]]] = {}
    versions_by_id: dict[str, dict[str, Any]] = {}
    for row in version_rows or []:
        item = dict(row)
        versions_by_skill.setdefault(str(item.get("skill_id") or ""), []).append(item)
        versions_by_id[str(item.get("skill_version_id") or "")] = item

    results: dict[str, dict[str, Any]] = {}
    for skill_id in ordered_ids:
        skill = skill_map.get(skill_id)

        def prefetched_fetch_all(_conn: Any, _query: str, _params: Any = None) -> list[dict[str, Any]]:
            return list(installs_by_skill.get(skill_id, []))

        def prefetched_fetch_one(_conn: Any, query: str, params: Any = None) -> dict[str, Any] | None:
            sql = " ".join(str(query).split())
            values = tuple(params or ())
            if "WHERE skill_version_id = %s" in sql:
                row = versions_by_id.get(str(values[0] if values else ""))
                if not row or str(row.get("skill_id") or "") != skill_id:
                    return None
                if "AND is_published = 1" in sql and int(row.get("is_published") or 0) != 1:
                    return None
                if str(row.get("bundle_status") or "ready") != "ready" and not _legacy_unbundled_content_workflow(row):
                    return None
                return row
            if "FROM skill_versions" in sql:
                candidates = [
                    row for row in versions_by_skill.get(skill_id, [])
                    if int(row.get("is_published") or 0) == 1
                    and (str(row.get("bundle_status") or "ready") == "ready" or _legacy_unbundled_content_workflow(row))
                ]
                return candidates[0] if candidates else None
            if "FROM skills" in sql:
                return skill
            return None

        results[skill_id] = resolve_runtime_policy(
            conn,
            skill_id,
            user_id=user_id,
            is_admin=is_admin,
            purpose=purpose,
            require_general=require_general,
            prefetched_skill=skill,
            fetch_one_fn=prefetched_fetch_one,
            fetch_all_fn=prefetched_fetch_all,
        )
    return results


def enforce_runtime_policy(decision: dict[str, Any]) -> None:
    """Raise ValueError using the policy reason when a decision cannot run."""
    if decision.get("can_run"):
        return
    raise ValueError(str(decision.get("reason") or "skill_not_runnable"))
