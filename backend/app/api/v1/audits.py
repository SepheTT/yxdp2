from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.run_result_status_projection import RunResultStatusKey, run_status_labels
from app.services.audit_service import (
    list_audit_skills,
    list_audits,
    list_general_task_audits,
    list_mcp_audits,
    list_review_document_access_audits,
)

router = APIRouter(prefix="/audits", tags=["audits"])


@router.get("")
def get_audits(
    status: Optional[str] = Query(default=None),
    skill_id: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(list_audits(
        conn, status=status, skill_id=skill_id,
        date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    ))


@router.get("/skills")
def get_audit_skills(
    kind: Literal["general", "review"],
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(list_audit_skills(conn, kind=kind))


@router.get("/mcp")
def get_mcp_audits(
    status: Optional[str] = Query(default=None),
    tool_name: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(list_mcp_audits(
        conn, status=status, tool_name=tool_name,
        date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    ))


@router.get("/general-tasks")
def get_general_task_audits(
    status: Optional[str] = Query(default=None),
    result_status: RunResultStatusKey | None = Query(default=None),
    skill_id: Optional[str] = Query(default=None),
    skill_version_id: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    result = list_general_task_audits(
        conn, status=status, result_status=result_status, skill_id=skill_id, skill_version_id=skill_version_id,
        date_from=date_from, date_to=date_to,
        page=page, page_size=page_size, user_id=_current_user.user_id,
    )
    return ok({**result, 'result_status_labels': run_status_labels()})


@router.get("/document-access")
def get_review_document_access_audits(
    run_id: Optional[str] = Query(default=None),
    user_id: Optional[str] = Query(default=None),
    source_kind: Optional[str] = Query(default=None),
    source_id: Optional[str] = Query(default=None),
    access_type: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(list_review_document_access_audits(
        conn,
        run_id=run_id,
        user_id=user_id,
        source_kind=source_kind,
        source_id=source_id,
        access_type=access_type,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    ))
