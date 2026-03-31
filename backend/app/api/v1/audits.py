from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_db
from app.schemas.common import ok
from app.services.audit_service import list_audits, list_mcp_audits, list_general_task_audits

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
):
    return ok(list_audits(
        conn, status=status, skill_id=skill_id,
        date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    ))


@router.get("/mcp")
def get_mcp_audits(
    status: Optional[str] = Query(default=None),
    tool_name: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    conn=Depends(get_db),
):
    return ok(list_mcp_audits(
        conn, status=status, tool_name=tool_name,
        date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    ))


@router.get("/general-tasks")
def get_general_task_audits(
    status: Optional[str] = Query(default=None),
    skill_id: Optional[str] = Query(default=None),
    skill_version_id: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    conn=Depends(get_db),
):
    return ok(list_general_task_audits(
        conn, status=status, skill_id=skill_id, skill_version_id=skill_version_id,
        date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    ))
