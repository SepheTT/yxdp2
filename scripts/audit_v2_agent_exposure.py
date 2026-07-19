#!/usr/bin/env python3
"""Generate the Phase 0 Agent exposure audit from the live PostgreSQL data.

The script is intentionally read-only. It evaluates the current Skill rows,
published versions, installs, listings, launch/output contracts, hidden platform
substrate and the existing runtime resolver for one representative member.
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_runtime_policy import resolve_runtime_policy
from app.services.skill_service import _normalize_output_object_types
from app.services.visibility_policy import visibility_where


REMEDIATION = {
    "agent_profile_missing": "Epic 001 后由作者填写 Product Profile，并由有发布权者显式启用。",
    "agent_profile_invalid": "按 agent_product_profile_v1 修正字段、长度和枚举后重新校验。",
    "agent_disabled": "由有发布权者在完整校验通过后显式启用；不得由迁移或脚本自动启用。",
    "skill_not_found": "修复悬空引用；审计不得以当前同名 Skill 替代。",
    "skill_not_published": "通过现有 Skill 生命周期发布后重新审计。",
    "skill_archived": "保持排除，或通过现有恢复流程恢复后重新审计。",
    "skill_drift_repair_required": "先完成现有 Skill/Runtime Policy 漂移修复；Agent 不继承兼容放行。",
    "permission_denied": "保持排除；只通过现有可见性/分发流程授权，不新增 Agent 权限捷径。",
    "multiple_published_versions": "在事务中只保留一个 Published Version，并复核 install pin。",
    "invalid_visibility_scope": "迁移为 system/shared/user 之一；不要映射为 Department Agent。",
    "stale_version_pin": "取消 pin 或改为同一 Skill 的当前 Published Version。",
    "no_published_version": "发布唯一、可运行的 Skill Version。",
    "bundle_not_ready": "修复/重建 bundle，达到 ready 后再启用 Agent。",
    "runtime_not_ready": "修复 Deep Agent runtime，达到 ready 后再启用 Agent。",
    "launch_contract_unavailable": "补齐可验证的 Launch Contract；不得由前端猜测。",
    "output_contract_unavailable": "补齐非空 Output Object Types；不得由 Agent UI 猜测。",
    "hidden_platform_substrate": "保持平台底座隐藏，禁止进入 Agent 目录。",
    "install_required": "通过 Marketplace 安装或改为经批准的 system 分发；不要绕过 resolver。",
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

PROFILE_REQUIRED_WHEN_ENABLED = {
    "schema_version",
    "agent_enabled",
    "display_name",
    "short_description",
    "use_cases",
    "product_category",
    "tags",
}
PROFILE_ALLOWED_FIELDS = PROFILE_REQUIRED_WHEN_ENABLED
PROFILE_CATEGORIES = {
    "medication_review",
    "clinical_quality",
    "knowledge_assistance",
    "content_creation",
    "data_analysis",
    "workflow_automation",
    "general_productivity",
    "other",
}


def _json_value(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _profile_reasons(profile_column_exists: bool, raw: Any) -> list[str]:
    if not profile_column_exists or raw is None:
        return ["agent_profile_missing"]
    profile = _json_value(raw, None)
    if not isinstance(profile, dict):
        return ["agent_profile_invalid"]
    if not set(profile).issubset(PROFILE_ALLOWED_FIELDS):
        return ["agent_profile_invalid"]
    if profile.get("schema_version") != "agent_product_profile_v1":
        return ["agent_profile_invalid"]
    enabled = profile.get("agent_enabled")
    if not isinstance(enabled, bool):
        return ["agent_profile_invalid"]
    if enabled and not PROFILE_REQUIRED_WHEN_ENABLED.issubset(profile):
        return ["agent_profile_invalid"]

    string_bounds = {
        "display_name": (2, 80),
        "short_description": (10, 240),
    }
    for field, (minimum, maximum) in string_bounds.items():
        if field not in profile:
            continue
        value = profile[field]
        if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
            return ["agent_profile_invalid"]

    list_bounds = {
        "use_cases": (1, 5, 2, 80),
        "tags": (0, 8, 1, 30),
    }
    for field, (min_items, max_items, min_length, max_length) in list_bounds.items():
        if field not in profile:
            continue
        values = profile[field]
        if not isinstance(values, list) or not min_items <= len(values) <= max_items:
            return ["agent_profile_invalid"]
        if any(
            not isinstance(value, str)
            or not min_length <= len(value.strip()) <= max_length
            for value in values
        ):
            return ["agent_profile_invalid"]
        normalized_values = [value.strip() for value in values]
        if len(normalized_values) != len(set(normalized_values)):
            return ["agent_profile_invalid"]

    if "product_category" in profile:
        category = profile["product_category"]
        if not isinstance(category, str) or category not in PROFILE_CATEGORIES:
            return ["agent_profile_invalid"]
    if not enabled:
        return ["agent_disabled"]
    return []


def build_audit(conn: Any, representative_user_id: str) -> dict[str, Any]:
    representative_user = conn.execute(
        "SELECT user_id, role, department, is_department_head FROM users WHERE user_id = %s",
        (representative_user_id,),
    ).fetchone()
    if not representative_user:
        raise ValueError("representative user does not exist")
    if representative_user.get("role") != "member":
        raise ValueError("representative user must have role=member")

    visibility_sql, visibility_params = visibility_where(
        user_id=representative_user_id,
        role=str(representative_user.get("role") or "member"),
        table_alias="s",
        is_department_head=bool(representative_user.get("is_department_head")),
        department=representative_user.get("department"),
    )
    visible_skill_ids = {
        str(row["skill_id"])
        for row in conn.execute(
            f"SELECT s.skill_id FROM skills s WHERE {visibility_sql}",
            visibility_params,
        ).fetchall()
    }
    profile_column_exists = bool(
        conn.execute(
            """SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema()
                 AND table_name = 'skills'
                 AND column_name = 'agent_product_profile_json'"""
        ).fetchone()
    )
    profile_select = "s.agent_product_profile_json" if profile_column_exists else "NULL::jsonb"
    skills = conn.execute(
        f"""SELECT s.*, {profile_select} AS agent_product_profile_json
              FROM skills s
             WHERE s.status = 'published'
               AND NULLIF(BTRIM(COALESCE(s.archived_at, '')), '') IS NULL
             ORDER BY s.skill_id"""
    ).fetchall()
    versions = conn.execute(
        """SELECT * FROM skill_versions
            WHERE is_published = 1
            ORDER BY skill_id, created_at DESC, skill_version_id DESC"""
    ).fetchall()
    installs = conn.execute(
        """SELECT install_id, installed_skill_id, user_id, installed_version_id,
                  pin_version, status, listing_id
             FROM skill_installs
            WHERE status = 'active'"""
    ).fetchall()
    listings = conn.execute(
        """SELECT listing_id, skill_id, status
             FROM skill_market_listings"""
    ).fetchall()

    versions_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in versions:
        versions_by_skill.setdefault(str(row["skill_id"]), []).append(dict(row))
    installs_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in installs:
        installs_by_skill.setdefault(str(row["installed_skill_id"]), []).append(dict(row))
    listing_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in listings:
        listing_by_skill.setdefault(str(row["skill_id"]), []).append(dict(row))

    details: list[dict[str, Any]] = []
    reason_counts: Counter[str] = Counter()
    for raw_skill in skills:
        skill = dict(raw_skill)
        skill_id = str(skill["skill_id"])
        published_versions = versions_by_skill.get(skill_id, [])
        diagnostic_version = published_versions[0] if published_versions else None
        reasons = _profile_reasons(
            profile_column_exists,
            skill.get("agent_product_profile_json"),
        )

        visibility = str(skill.get("visibility_scope") or "user")
        if visibility not in {"system", "shared", "user"}:
            reasons.append("invalid_visibility_scope")
        if skill_id not in visible_skill_ids:
            reasons.append("permission_denied")
        if not published_versions:
            reasons.append("no_published_version")
        elif len(published_versions) > 1:
            reasons.append("multiple_published_versions")

        active_installs = installs_by_skill.get(skill_id, [])
        published_ids = {str(version["skill_version_id"]) for version in published_versions}
        stale_pins = [
            row
            for row in active_installs
            if bool(row.get("pin_version"))
            and str(row.get("installed_version_id") or "") not in published_ids
        ]
        if stale_pins:
            reasons.append("stale_version_pin")

        launch_contract = None
        output_object_types: list[str] = []
        if diagnostic_version:
            bundle_status = str(diagnostic_version.get("bundle_status") or "ready")
            if bundle_status != "ready":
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
            if str(diagnostic_version.get("runtime_adapter") or "") == "default_chat_agent":
                reasons.append("hidden_platform_substrate")

        require_general = not (
            isinstance(launch_contract, dict)
            and str(launch_contract.get("runner_scope") or "").strip() == "case"
        )
        runtime_decision = resolve_runtime_policy(
            conn,
            skill_id,
            user_id=representative_user_id,
            is_admin=False,
            purpose="phase0_agent_exposure_audit",
            require_general=require_general,
        )
        runtime_reason = runtime_decision.get("reason")
        if not runtime_decision.get("can_run"):
            mapped_reason = RESOLVER_REASON_MAP.get(str(runtime_reason or ""))
            if mapped_reason is None:
                raise RuntimeError(f"unmapped resolver reason: {runtime_reason!r}")
            reasons.append(mapped_reason)
        if runtime_decision.get("legacy_runtime_policy_mismatch"):
            reasons.append("skill_drift_repair_required")

        reasons = sorted(set(reasons))
        reason_counts.update(reasons)
        details.append(
            {
                "skill_id": skill_id,
                "skill_name": skill.get("skill_name"),
                "status": skill.get("status"),
                "visibility_scope": visibility,
                "published_version_count": len(published_versions),
                "resolved_version_id": runtime_decision.get("version_id"),
                "diagnostic_version_id": (
                    str(diagnostic_version.get("skill_version_id")) if diagnostic_version else None
                ),
                "runtime_mode": diagnostic_version.get("runtime_mode") if diagnostic_version else None,
                "runtime_adapter": diagnostic_version.get("runtime_adapter") if diagnostic_version else None,
                "entry_shell_policy": diagnostic_version.get("entry_shell_policy") if diagnostic_version else None,
                "bundle_status": diagnostic_version.get("bundle_status") if diagnostic_version else None,
                "runtime_status": diagnostic_version.get("runtime_status") if diagnostic_version else None,
                "launch_contract": launch_contract,
                "output_object_types": output_object_types,
                "active_install_count": len(active_installs),
                "stale_pin_count": len(stale_pins),
                "published_listing_count": sum(
                    1 for listing in listing_by_skill.get(skill_id, []) if listing.get("status") == "published"
                ),
                "representative_member_policy": {
                    "can_run": bool(runtime_decision.get("can_run")),
                    "reason": runtime_reason,
                    "relationship": runtime_decision.get("relationship"),
                    "requires_install": bool(runtime_decision.get("requires_install")),
                },
                "eligible_now": not reasons,
                "reason_codes": reasons,
                "remediation": [REMEDIATION[reason] for reason in reasons if reason in REMEDIATION],
            }
        )

    total = len(details)
    summary = {
        "active_published_skill_count": total,
        "eligible_now_count": sum(1 for row in details if row["eligible_now"]),
        "profile_column_exists": profile_column_exists,
        "published_listing_skill_count": sum(1 for row in details if row["published_listing_count"] > 0),
        "representative_member_read_visible_count": sum(
            1 for row in details if "permission_denied" not in row["reason_codes"]
        ),
        "representative_member_can_run_count": sum(
            1 for row in details if row["representative_member_policy"]["can_run"]
        ),
        "reason_counts": dict(sorted(reason_counts.items())),
    }
    assert summary["active_published_skill_count"] == len(details)
    assert summary["eligible_now_count"] == sum(1 for row in details if not row["reason_codes"])
    for reason, count in summary["reason_counts"].items():
        assert count == sum(1 for row in details if reason in row["reason_codes"])

    return {
        "schema_version": "v2_agent_exposure_audit_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database_dsn_redacted": True,
        "read_only": True,
        "representative_member_user_id": representative_user_id,
        "selection_scope": "active published skills (status=published and archived_at blank)",
        "summary": summary,
        "skills": details,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dsn",
        default=os.environ.get(
            "PG_DSN",
            "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review",
        ),
    )
    parser.add_argument("--representative-user-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        audit = build_audit(conn, args.representative_user_id)
    args.output.write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
