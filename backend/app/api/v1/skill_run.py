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
        **(dict(record_version_ids=[v for v in record_version_ids.split(',') if v]) if record_version_ids else {}),
    )
    if config is None:
        raise HTTPException(status_code=404, detail="skill not found")
    return config
