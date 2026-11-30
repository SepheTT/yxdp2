"""药库管理 API：药房基础数据、药品近效期分析报表。"""
from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import pharmacy_service as service
from app.services.pharmacy_service import PharmacyValidationError

router = APIRouter(prefix="/pharmacy", tags=["pharmacy"])
logger = logging.getLogger(__name__)

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class RoomPayload(BaseModel):
    name: Optional[str] = Field(default=None, max_length=128)
    manager_user_id: Optional[str] = None
    senior_manager_user_id: Optional[str] = None
    is_active: Optional[bool] = None


class ReportPayload(BaseModel):
    title: str = Field(min_length=1, max_length=200)


def _xlsx_response(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        },
    )


# ── 药房基础数据 ──────────────────────────────────────────────────

@router.get("/rooms")
def list_rooms(
    include_inactive: bool = Query(default=False),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    return ok({"items": service.list_rooms(conn, include_inactive=include_inactive)})


@router.get("/users")
def list_responsible_users(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """负责人下拉数据：只返回用户 ID 与显示名，不暴露账号敏感字段。"""
    return ok({"items": service.list_selectable_users(conn)})


@router.post("/rooms")
def create_room(
    payload: RoomPayload,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(service.create_room(
            conn,
            name=payload.name or "",
            manager_user_id=payload.manager_user_id or None,
            senior_manager_user_id=payload.senior_manager_user_id or None,
        ))
    except PharmacyValidationError as exc:
        service.raise_http(exc)


@router.put("/rooms/{room_id}")
def update_room(
    room_id: str,
    payload: RoomPayload,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(service.update_room(
            conn,
            room_id,
            name=payload.name,
            manager_user_id=payload.manager_user_id,
            senior_manager_user_id=payload.senior_manager_user_id,
            is_active=payload.is_active,
        ))
    except PharmacyValidationError as exc:
        service.raise_http(exc)


# ── 模板下载 ──────────────────────────────────────────────────────

@router.get("/templates/{kind}")
def download_template(
    kind: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        content, filename = service.template_workbook(kind)
    except PharmacyValidationError as exc:
        service.raise_http(exc)
    return _xlsx_response(content, filename)


# ── 报表 ──────────────────────────────────────────────────────────

@router.get("/reports")
def list_reports(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    return ok({"items": service.list_reports(conn)})


@router.post("/reports")
def create_report(
    payload: ReportPayload,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(service.create_report(conn, title=payload.title, created_by=current_user.user_id))
    except PharmacyValidationError as exc:
        service.raise_http(exc)


@router.get("/reports/{report_id}")
def get_report(
    report_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(service.build_report_result(conn, report_id))
    except PharmacyValidationError as exc:
        service.raise_http(exc)


@router.delete("/reports/{report_id}")
def delete_report(
    report_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        service.delete_report(conn, report_id)
    except PharmacyValidationError as exc:
        service.raise_http(exc)
    return ok({"deleted": True})


@router.get("/reports/{report_id}/export")
def export_report(
    report_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        content, filename = service.build_report_workbook(conn, report_id)
    except PharmacyValidationError as exc:
        service.raise_http(exc)
    return _xlsx_response(content, filename)


@router.post("/reports/{report_id}/uploads")
async def upload_files(
    report_id: str,
    room_id: Optional[str] = Form(default=None),
    kind: str = Form(...),
    files: list[UploadFile] = File(...),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not files:
        raise HTTPException(status_code=400, detail="请选择要上传的文件")
    created: list[dict] = []
    for file in files:
        content = await file.read()
        try:
            created.append(service.add_upload(
                conn,
                report_id=report_id,
                room_id=room_id or None,
                kind=kind,
                file_name=file.filename or "未命名文件",
                content=content,
            ))
        except PharmacyValidationError as exc:
            service.raise_http(exc)
    return ok({"items": created})


@router.delete("/reports/{report_id}/uploads/{upload_id}")
def delete_upload(
    report_id: str,
    upload_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        service.delete_upload(conn, report_id, upload_id)
    except PharmacyValidationError as exc:
        service.raise_http(exc)
    return ok({"deleted": True})
