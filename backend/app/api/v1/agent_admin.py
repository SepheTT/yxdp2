from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_db, require_role
from app.core.database import fetch_one
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.agent_exposure_service import (
    evaluate_agent_exposure,
    list_agent_exposure_diagnostics,
)

router = APIRouter(prefix="/agent-admin", tags=["agent-admin"])


def _diagnostic_subject(conn, actor: CurrentUser, subject_user_id: Optional[str]) -> dict:
    requested = str(subject_user_id or "").strip()
    if not requested or requested == actor.user_id:
        return {
            "user_id": actor.user_id,
            "role": actor.role,
            "department": actor.department,
            "is_department_head": actor.is_department_head,
            "is_clinical_reviewer": actor.is_clinical_reviewer,
            "simulated": False,
            "simulation_authorizes_launch": False,
        }
    row = fetch_one(
        conn,
        """SELECT user_id, role, department, is_department_head, is_clinical_reviewer
             FROM users WHERE user_id = %s AND is_active IS TRUE""",
        (requested,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="subject_user_not_found")
    return {
        **dict(row),
        "simulated": True,
        "simulation_authorizes_launch": False,
    }


@router.get("/exposure-diagnostics")
def get_agent_exposure_diagnostics(
    subject_user_id: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    keyword: Optional[str] = Query(default=None),
    reason: Optional[str] = Query(default=None),
    eligible: Optional[bool] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    subject = _diagnostic_subject(conn, current_user, subject_user_id)
    return ok(
        list_agent_exposure_diagnostics(
            conn,
            subject=subject,
            page=page,
            page_size=page_size,
            keyword=keyword,
            reason=reason,
            eligible=eligible,
        )
    )


@router.get("/exposure-diagnostics/{skill_id}")
def get_agent_exposure_diagnostic(
    skill_id: str,
    subject_user_id: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    subject = _diagnostic_subject(conn, current_user, subject_user_id)
    result = evaluate_agent_exposure(conn, skill_id, subject=subject)
    if result.get("primary_reason") == "skill_not_found":
        raise HTTPException(status_code=404, detail="skill_not_found")
    return ok(result)
