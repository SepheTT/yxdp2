"""Public skill run endpoints: run-config and run-stream.

These endpoints power the /skills/{skillId}/run page. They follow formal
run semantics aligned with general_task_service, NOT editor test-prompt.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.core.config import get_settings
from app.llm.data_stream_format import data_stream_headers
from app.schemas.auth import CurrentUser
from app.services.launch_input_validator import LaunchInputValidationError
from app.services.skill_run_service import (
    build_run_config,
    get_run_config_v2,
    resolve_public_run_target,
    stream_skill_run,
    validate_inputs,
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
    )
    if target["skill"] is None:
        raise HTTPException(status_code=404, detail="skill not found")

    return build_run_config(target)


@router.get("/{skill_id}/run-config-v2")
def api_run_config_v2(
    skill_id: str,
    version_id: str | None = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    config = get_run_config_v2(
        conn,
        skill_id,
        user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
        version_id=version_id,
    )
    if config is None:
        raise HTTPException(status_code=404, detail="skill not found")
    return config


# ─── POST /skills/{skill_id}/run-stream ──────────────────────────────


class RunStreamRequest(BaseModel):
    inputs: dict[str, str] = {}
    input_files: list[str] = []


@router.post("/{skill_id}/run-stream", dependencies=[Depends(_require_general_engine)])
async def api_run_stream(
    skill_id: str,
    payload: RunStreamRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    user_id = current_user.user_id
    is_admin = current_user.role == "admin"

    target = resolve_public_run_target(conn, skill_id, user_id=user_id, is_admin=is_admin)

    skill = target["skill"]
    version = target["version"]

    if skill is None:
        raise HTTPException(status_code=404, detail="skill not found")

    if not target["can_run"]:
        reason = target["block_reason"] or "unknown"
        message = target["block_message"] or "无法运行"
        # Map block reasons to status codes (aligned with general_tasks)
        if reason in ("runtime_not_ready", "no_bound_files"):
            raise HTTPException(status_code=400, detail={"error": reason, "message": message})
        if reason == "medical_strict":
            raise HTTPException(status_code=422, detail={"error": reason, "message": message})
        if reason in ("install_required", "not_published", "no_published_version"):
            raise HTTPException(status_code=422, detail={"error": reason, "message": message})
        raise HTTPException(status_code=422, detail={"error": reason, "message": message})

    # Validate required inputs
    missing = validate_inputs(version, payload.inputs)
    if missing:
        raise HTTPException(
            status_code=422,
            detail={"error": "missing_required_fields", "fields": missing,
                     "message": f"缺少必填字段: {', '.join(missing)}"},
        )

    try:
        run_id, stream = await stream_skill_run(
            conn, skill, version,
            user_id=user_id,
            is_admin=is_admin,
            inputs=payload.inputs,
            input_files=payload.input_files,
        )
    except LaunchInputValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    headers = data_stream_headers()
    headers["X-Run-Id"] = run_id
    return StreamingResponse(stream, headers=headers)
