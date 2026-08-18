"""Single truthful Agent exposure diagnostic over existing Skill runtime policy."""
from __future__ import annotations

from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.agent_product_profile_service import validate_agent_product_profile
from app.services.default_agent_substrate_marker import is_default_agent_runtime_adapter
from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_predicates import is_skill_drift
from app.services.skill_runtime_policy import resolve_runtime_policy
from app.services.skill_service import _normalize_output_object_types

LEGAL_VISIBILITY_SCOPES = {"system", "shared", "user"}
REASON_PRECEDENCE = (
    "skill_not_found",
    "hidden_platform_substrate",
    "skill_archived",
    "skill_drift_repair_required",
    "skill_not_published",
    "invalid_visibility_scope",
    "agent_profile_missing",
    "agent_profile_invalid",
    "agent_disabled",
    "permission_denied",
    "multiple_published_versions",
    "stale_version_pin",
    "no_published_version",
    "install_required",
    "bundle_not_ready",
    "runtime_not_ready",
    "launch_contract_unavailable",
    "output_contract_unavailable",
)
REMEDIATION = {
    "agent_profile_missing": "由作者填写 Product Profile，并由有发布权者显式启用。",
    "agent_profile_invalid": "按 agent_product_profile_v1 的精确字段错误修正后重新校验。",
    "agent_disabled": "完成校验后由有发布权者显式启用。",
    "skill_not_found": "修复悬空引用，不要用同名 Skill 替代。",
    "skill_not_published": "通过现有 Skill 生命周期发布后重新诊断。",
    "skill_archived": "保持排除，或通过现有恢复流程恢复。",
    "skill_drift_repair_required": "先修复现有 Skill/Runtime Policy 漂移。",
    "permission_denied": "通过现有可见性、安装或分发流程授权。",
    "multiple_published_versions": "只保留一个 Published Version，并复核版本固定。",
    "invalid_visibility_scope": "改为 system、shared 或 user；不要映射成部门智能体。",
    "stale_version_pin": "取消固定，或改为同一 Skill 的 Published Version。",
    "no_published_version": "发布唯一且可运行的 Skill Version。",
    "bundle_not_ready": "修复或重建运行包，达到 ready 后再启用。",
    "runtime_not_ready": "修复运行环境，达到 ready 后再启用。",
    "launch_contract_unavailable": "补齐可验证的 Launch Contract，不由前端猜测。",
    "output_contract_unavailable": "补齐非空 Output Object Types。",
    "hidden_platform_substrate": "保持平台底座隐藏，禁止进入产品目录。",
    "install_required": "通过现有应用安装或 system 分发流程授权。",
}
RESOLVER_REASON_MAP = {
    "skill_not_found": "skill_not_found",
    "archived": "skill_archived",
    "drift_repair_required": "skill_drift_repair_required",
    "not_published": "skill_not_published",
    "install_required": "install_required",
    "no_published_version": "no_published_version",
    "runtime_not_ready": "runtime_not_ready",
    "not_general_flexible": "launch_contract_unavailable",
}


def _can_read_skill(
    skill: dict[str, Any],
    subject: dict[str, Any],
    *,
    has_active_install: bool = False,
) -> bool:
    role = str(subject.get("role") or "viewer")
    if role == "admin":
        return True
    # Match visibility_policy.visibility_where exactly. Runtime ownership has
    # legacy fallbacks, but those must not widen read visibility.
    owner = str(skill.get("owner_user_id") or "")
    user_id = str(subject.get("user_id") or "")
    visibility = str(skill.get("visibility_scope") or "user")
    if role == "viewer":
        return visibility in {"shared", "system"} or owner == "default"
    if owner == user_id or visibility in {"shared", "system"} or owner == "default" or has_active_install:
        return True
    return bool(
        subject.get("is_department_head")
        and subject.get("department")
        and skill.get("department_id") == subject.get("department")
    )


def _primary_reason(reasons: list[str]) -> str | None:
    reason_set = set(reasons)
    return next((reason for reason in REASON_PRECEDENCE if reason in reason_set), None)


def _stable_resolver_reason(raw_reason: Any, *, stale_pin: bool) -> str:
    raw = str(raw_reason or "")
    if raw == "no_published_version" and stale_pin:
        return "stale_version_pin"
    stable = RESOLVER_REASON_MAP.get(raw)
    if stable is None:
        raise RuntimeError(f"unmapped Agent resolver reason: {raw!r}")
    return stable


def evaluate_agent_exposure(
    conn: Any,
    skill_id: str,
    *,
    subject: dict[str, Any],
) -> dict[str, Any]:
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        return {
            "skill_id": skill_id,
            "eligible": False,
            "reason_codes": ["skill_not_found"],
            "primary_reason": "skill_not_found",
            "remediation": [REMEDIATION["skill_not_found"]],
            "subject": dict(subject),
        }

    published_versions = fetch_all(
        conn,
        """SELECT * FROM skill_versions
             WHERE skill_id = %s AND is_published = 1
             ORDER BY created_at DESC, skill_version_id DESC""",
        (skill_id,),
    )
    diagnostic_version = published_versions[0] if published_versions else None
    reasons: list[str] = []

    if any(is_default_agent_runtime_adapter(row.get("runtime_adapter")) for row in published_versions):
        reasons.append("hidden_platform_substrate")
    if skill.get("status") == "archived":
        reasons.append("skill_archived")
    elif is_skill_drift(skill):
        reasons.append("skill_drift_repair_required")
    elif skill.get("status") != "published":
        reasons.append("skill_not_published")

    visibility = str(skill.get("visibility_scope") or "user")
    if visibility not in LEGAL_VISIBILITY_SCOPES:
        reasons.append("invalid_visibility_scope")

    profile_validation = validate_agent_product_profile(skill.get("agent_product_profile_json"))
    precise_profile_errors = list(profile_validation.get("errors") or [])
    profile_error_codes = {str(item.get("code")) for item in precise_profile_errors}
    if "agent_profile_missing" in profile_error_codes:
        reasons.append("agent_profile_missing")
    elif not profile_validation.get("valid"):
        reasons.append("agent_profile_invalid")
    elif not bool((profile_validation.get("profile") or {}).get("agent_enabled")):
        reasons.append("agent_disabled")

    installs = fetch_all(
        conn,
        """SELECT installed_version_id, pin_version, user_id
             FROM skill_installs
            WHERE installed_skill_id = %s
              AND status = 'active'
              AND (user_id = %s OR (%s = 'system' AND user_id IN ('system', 'default')))""",
        (skill_id, str(subject.get("user_id") or ""), str(skill.get("visibility_scope") or "user")),
    )
    role = str(subject.get("role") or "viewer")
    active_user_install = role in {"member", "admin"} and any(
        str(row.get("user_id") or "") == str(subject.get("user_id") or "")
        for row in installs
    )
    can_read = _can_read_skill(skill, subject, has_active_install=active_user_install)
    can_launch_role = role in {"member", "admin"}
    if not can_read or not can_launch_role:
        reasons.append("permission_denied")
    if len(published_versions) > 1:
        reasons.append("multiple_published_versions")
    if not published_versions:
        reasons.append("no_published_version")

    published_ids = {str(row.get("skill_version_id") or "") for row in published_versions}
    stale_pin = any(
        bool(row.get("pin_version"))
        and str(row.get("installed_version_id") or "") not in published_ids
        for row in installs
    )
    if stale_pin:
        reasons.append("stale_version_pin")

    launch_contract: dict[str, Any] | None = None
    output_object_types: list[str] = []
    if diagnostic_version:
        if str(diagnostic_version.get("bundle_status") or "ready") != "ready":
            reasons.append("bundle_not_ready")
        runtime_mode = str(diagnostic_version.get("runtime_mode") or "default")
        if runtime_mode == "deep_agent" and diagnostic_version.get("runtime_status") != "ready":
            reasons.append("runtime_not_ready")
        launch_contract = infer_launch_contract(skill=skill, version=diagnostic_version)
        if not isinstance(launch_contract, dict) or not launch_contract.get("mode"):
            reasons.append("launch_contract_unavailable")
        output_object_types = _normalize_output_object_types(
            diagnostic_version.get("output_object_types_json"),
            execution_profile=str(skill.get("execution_profile") or ""),
            runtime_mode=runtime_mode,
        )
        if not output_object_types:
            reasons.append("output_contract_unavailable")

    require_general = not (
        isinstance(launch_contract, dict)
        and str(launch_contract.get("runner_scope") or "").strip() == "case"
    )
    runtime = resolve_runtime_policy(
        conn,
        skill_id,
        user_id=str(subject.get("user_id") or "system"),
        is_admin=str(subject.get("role") or "") == "admin",
        purpose="agent_exposure_diagnostics",
        require_general=require_general,
        prefetched_skill=skill,
    )
    if not runtime.get("can_run"):
        reasons.append(_stable_resolver_reason(runtime.get("reason"), stale_pin=stale_pin))
    if runtime.get("legacy_runtime_policy_mismatch"):
        reasons.append("skill_drift_repair_required")

    reason_codes = [reason for reason in REASON_PRECEDENCE if reason in set(reasons)]
    browse_blockers = [reason for reason in reason_codes if reason != "permission_denied"]
    can_browse = can_read and not browse_blockers
    can_launch = can_browse and can_launch_role
    return {
        "skill_id": skill_id,
        "skill_name": skill.get("skill_name"),
        "skill_code": skill.get("skill_code"),
        "status": skill.get("status"),
        "visibility_scope": visibility,
        "eligible": not reason_codes,
        "can_browse": can_browse,
        "can_launch": can_launch,
        "reason_codes": reason_codes,
        "primary_reason": _primary_reason(reason_codes),
        "remediation": [REMEDIATION[reason] for reason in reason_codes if reason in REMEDIATION],
        "profile": {
            "value": skill.get("agent_product_profile_json"),
            "validation": profile_validation,
        },
        "published_version_count": len(published_versions),
        "diagnostic_version_id": diagnostic_version.get("skill_version_id") if diagnostic_version else None,
        "resolved_version_id": runtime.get("version_id"),
        "relationship": runtime.get("relationship"),
        "runtime_can_run": bool(runtime.get("can_run")),
        "raw_resolver_reason": runtime.get("reason"),
        "launch_contract": launch_contract,
        "entry_shell_policy": diagnostic_version.get("entry_shell_policy") if diagnostic_version else None,
        "output_object_types": output_object_types,
        "subject": dict(subject),
    }


def list_agent_exposure_diagnostics(
    conn: Any,
    *,
    subject: dict[str, Any],
    page: int = 1,
    page_size: int = 50,
    keyword: str | None = None,
    reason: str | None = None,
    eligible: bool | None = None,
) -> dict[str, Any]:
    rows = fetch_all(
        conn,
        "SELECT skill_id FROM skills ORDER BY updated_at DESC, skill_id ASC",
    )
    items = [evaluate_agent_exposure(conn, str(row["skill_id"]), subject=subject) for row in rows]
    if keyword:
        needle = keyword.strip().lower()
        items = [
            item for item in items
            if needle in str(item.get("skill_name") or "").lower()
            or needle in str(item.get("skill_code") or "").lower()
            or needle in str(item.get("skill_id") or "").lower()
        ]
    if reason:
        items = [item for item in items if reason in item.get("reason_codes", [])]
    if eligible is not None:
        items = [item for item in items if bool(item.get("eligible")) is eligible]
    total = len(items)
    start = (page - 1) * page_size
    return {
        "items": items[start : start + page_size],
        "page": page,
        "page_size": page_size,
        "total": total,
        "subject": dict(subject),
    }
