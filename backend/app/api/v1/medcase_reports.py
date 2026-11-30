"""病案智能体报告 API（工作台「智能体报告」）。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import medcase_report_service as service

router = APIRouter(prefix="/medcase-reports", tags=["medcase-reports"])


class ReportReview(BaseModel):
    """药师审核结果：content 是改过的正文，publish=true 表示发布（状态置为已审核）。"""

    model_config = ConfigDict(extra="forbid")
    content: str = Field(..., min_length=1, max_length=2_000_000)
    publish: bool = False


class ReportRemarkUpdate(BaseModel):
    """报告备注：表格行内编辑，允许为空串表示清空。"""

    model_config = ConfigDict(extra="forbid")
    remark: str = Field("", max_length=2_000)


@router.get("")
def list_reports(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    mine: bool = False,
    mcid: str | None = Query(None, max_length=100, description="病案号"),
    medcase_id: str | None = Query(None, max_length=40, description="精确病案主键"),
    title: str | None = Query(None, max_length=200, description="报告标题"),
    remark: str | None = Query(None, max_length=2000, description="备注"),
    agent_name: str | None = Query(None, max_length=200, description="智能体名称"),
    created_from: str | None = Query(None, max_length=30, description="创建时间起"),
    created_to: str | None = Query(None, max_length=30, description="创建时间止"),
    job_id: str | None = Query(None, max_length=40),
    job_item_id: str | None = Query(None, max_length=40),
    order_by: str = "created_at", order_dir: Literal["asc", "desc"] = "desc",
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    filters = dict(mine=mine, mcid=mcid, medcase_id=medcase_id, title=title, remark=remark, agent_name=agent_name,
                   created_from=created_from, created_to=created_to,
                   job_id=job_id, job_item_id=job_item_id)
    return ok(service.list_reports(conn, user, filters, page=page, page_size=page_size,
                                   order_by=order_by, order_dir=order_dir))


class ReportFromRun(BaseModel):
    """对话里保存报告：把一次运行已生成的正文存进报告表（正文取自运行，不接受调用方改写）。"""

    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(..., min_length=1, max_length=40)


@router.post("")
def save_from_run(
    body: ReportFromRun,
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    return ok(service.save_from_run(conn, user, body.run_id))


@router.get("/{report_id}")
def get_report(
    report_id: str,
    report_kind: Literal["summary", "item"] | None = Query(None),
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    return ok(service.get_report(conn, user, report_id, report_kind))


@router.post("/{report_id}/review")
def review_report(
    report_id: str,
    body: ReportReview,
    report_kind: Literal["summary", "item"] | None = Query(None),
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    return ok(service.review_report(conn, user, report_id, content=body.content,
                                    publish=body.publish, kind=report_kind))


@router.patch("/{report_id}/remark")
def update_remark(
    report_id: str,
    body: ReportRemarkUpdate,
    report_kind: Literal["summary", "item"] | None = Query(None),
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    return ok(service.update_remark(conn, user, report_id, remark=body.remark, kind=report_kind))


@router.delete("/{report_id}")
def delete_report(
    report_id: str,
    report_kind: Literal["summary", "item"] | None = Query(None),
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    service.delete_report(conn, user, report_id, report_kind)
    return ok({"deleted": True})
