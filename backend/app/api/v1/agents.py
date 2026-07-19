from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_current_user, get_db
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.agent_catalog_service import get_agent_catalog_detail, list_agent_catalog

router = APIRouter(prefix="/agents", tags=["agents"])


def _require_agent_catalog() -> None:
    if not get_settings().feature_agent_catalog_v1:
        raise HTTPException(status_code=404, detail="agent_catalog_disabled")


def _subject(current_user: CurrentUser) -> dict:
    return {
        "user_id": current_user.user_id,
        "role": current_user.role,
        "department": current_user.department,
        "is_department_head": current_user.is_department_head,
        "is_clinical_reviewer": current_user.is_clinical_reviewer,
        "simulated": False,
        "simulation_authorizes_launch": False,
    }


@router.get("", dependencies=[Depends(_require_agent_catalog)])
def list_agents_endpoint(
    q: Optional[str] = Query(default=None, max_length=120),
    category: Optional[str] = Query(default=None, max_length=64),
    catalog_filter: str = Query(default="all", alias="filter"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=60),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        result = list_agent_catalog(
            conn,
            subject=_subject(current_user),
            page=page,
            page_size=page_size,
            query=q,
            category=category,
            catalog_filter=catalog_filter,
        )
    except ValueError as exc:
        if str(exc) == "agent_catalog_filter_invalid":
            raise HTTPException(status_code=422, detail="agent_catalog_filter_invalid") from exc
        raise
    return ok(result)


@router.get("/{skill_id}", dependencies=[Depends(_require_agent_catalog)])
def get_agent_endpoint(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    result = get_agent_catalog_detail(conn, skill_id, subject=_subject(current_user))
    if not result:
        raise HTTPException(status_code=404, detail="agent_not_available")
    return ok(result)
