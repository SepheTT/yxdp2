"""病案批量智能体任务 API（病历管理提交，任务监控查看）。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import batch_job_service as service

router = APIRouter(prefix="/batch-jobs", tags=["batch-jobs"])


class BatchJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_name: str = Field(..., min_length=1, max_length=255)
    medcase_ids: list[str] = Field(..., min_length=1, max_length=service.MAX_ITEMS)
    agent_id: str | None = None
    group_id: str | None = None
    concurrency: int = Field(2, ge=1, le=10)
    scheduled_at: datetime | None = None
    request_id: str = Field(..., min_length=1, max_length=80)

    @model_validator(mode="after")
    def _checks(self):
        if bool(self.agent_id) == bool(self.group_id):
            raise ValueError("agent_id 和 group_id 必须且只能提供一个")
        if self.scheduled_at and self.scheduled_at.tzinfo is None:
            raise ValueError("定时时间必须带时区")
        return self


class BatchJobPrecheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    medcase_ids: list[str] = Field(..., min_length=1, max_length=service.MAX_ITEMS)
    agent_id: str | None = None
    group_id: str | None = None


def _filters(job_name: str = "", group_name: str = "", status: str | None = None,
             is_scheduled: bool | None = None,
             created_from: datetime | None = None, created_to: datetime | None = None,
             started_from: datetime | None = None, started_to: datetime | None = None,
             completed_from: datetime | None = None, completed_to: datetime | None = None,
             scheduled_from: datetime | None = None, scheduled_to: datetime | None = None) -> dict:
    return locals()


@router.post("")
def create_job(body: BatchJobCreate, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.create_job(conn, user, body.model_dump()))


@router.post("/precheck")
def precheck_job(body: BatchJobPrecheck, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    """提交前检查：列出不能由所选智能体运行的病案及原因，供提交框标出。"""
    return ok(service.precheck_job(conn, user, body.model_dump()))


@router.get("")
def list_jobs(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), filters=Depends(_filters),
              user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.list_jobs(conn, user, filters, page=page, page_size=page_size))


@router.get("/statistics")
def statistics(filters=Depends(_filters), user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.statistics(conn, user, filters))


@router.get("/reports")
def recent_reports(limit: int = Query(5, ge=1, le=50), user: CurrentUser = Depends(_writer),
                   conn=Depends(get_db)):
    """最近的分析报告（工作台用）。"""
    return ok(service.recent_reports(conn, user, limit=limit))


@router.get("/reports/count")
def report_count(day: date | None = Query(None), user: CurrentUser = Depends(_writer),
                 conn=Depends(get_db)):
    """报告计数；不传 day 统计全部，给 day 按上海时区自然日统计。"""
    return ok(service.report_count(conn, user, day=day))


@router.get("/{job_id}")
def get_job(job_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.owned_job(conn, user, job_id))


@router.get("/{job_id}/items")
def items(job_id: str, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
          user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.children(conn, user, job_id, "batch_job_items", page=page, page_size=page_size))


@router.get("/{job_id}/patients")
def patients(job_id: str, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
             user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.children(conn, user, job_id, "batch_job_patients", page=page, page_size=page_size))


@router.get("/{job_id}/patients/{patient_record_id}/report")
def patient_report(job_id: str, patient_record_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.patient_report(conn, user, job_id, patient_record_id))


@router.post("/{job_id}/{action}")
def control(job_id: str, action: Literal["pause", "continue", "stop"],
            user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.control_job(conn, user, job_id, action))
