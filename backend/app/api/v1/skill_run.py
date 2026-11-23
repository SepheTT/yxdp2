"""Public skill run endpoints: run-config and run-stream.

These endpoints power the /skills/{skillId}/run page. They follow formal
run semantics aligned with general_task_service, NOT editor test-prompt.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db, require_role
from app.core.config import get_settings
from app.schemas.common import ok
from app.schemas.auth import CurrentUser
from app.services.skill_run_service import (
    build_run_config,
    get_run_config_v2,
    resolve_public_run_target,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skill-run"])


def _require_general_engine() -> None:
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


# ─── GET /skills/{skill_id}/run-config ────────────────────────────────


@router.get("/{skill_id}/run-config", dependencies=[Depends(_require_general_engine)])
def api_run_config(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    target = resolve_public_run_target(
        conn, skill_id,
        user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
        head_department=current_user.department if current_user.is_department_head else None,
    )
    if target["skill"] is None:
        raise HTTPException(status_code=404, detail="skill not found")

    return build_run_config(target)


@router.get("/{skill_id}/run-config-v2")
def api_run_config_v2(
    skill_id: str,
    version_id: str | None = None,
    record_version_ids: str | None = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    config = get_run_config_v2(
        conn,
        skill_id,
        user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
        version_id=version_id,
        head_department=current_user.department if current_user.is_department_head else None,
        allow_install=current_user.role == "member",
        **(dict(record_version_ids=[v for v in record_version_ids.split(',') if v]) if record_version_ids else {}),
    )
    if config is None:
        raise HTTPException(status_code=404, detail="skill not found")
    return config


@router.get("/{skill_id}/run-rule-collections")
def api_run_rule_collections(
    skill_id: str,
    version_id: str | None = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.rule_asset_service import list_runtime_rule_collections

    is_admin = current_user.role == "admin"
    config = get_run_config_v2(
        conn, skill_id, version_id=version_id, user_id=current_user.user_id, is_admin=is_admin,
        head_department=current_user.department if current_user.is_department_head else None,
        published_request_only=True,
    )
    if config is None:
        raise HTTPException(404, "skill version not found")
    if not config["can_run"]:
        raise HTTPException(403, "skill version cannot be run")

    scope = config["skill_scope"]
    skill_config = config.get("skill_config_json") or {}
    launch = config.get("launch_contract") or {}
    run_contract = skill_config.get("run_contract") or {}
    dedicated = scope == "case" or config.get("preferred_entry_shell") == "case_workspace"
    needs_selector = (
        scope == "general"
        or run_contract.get("needs_rule_selector")
        or launch.get("needs_rule_assets")
        or "rule_assets" in (skill_config.get("required_assets") or [])
    )
    if (not dedicated or not needs_selector
            or config.get("workflow_format") == "general_workflow_v2"
            or not (config.get("capability_family") or config.get("capability_type"))):
        raise HTTPException(404, "rule collection selector not available")
    return ok({"skill_version_id": config["selected_version_id"], "items": list_runtime_rule_collections(
        conn, user_id=current_user.user_id, is_admin=is_admin,
    )})
