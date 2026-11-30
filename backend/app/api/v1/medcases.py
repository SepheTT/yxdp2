"""病案主数据管理 API（工作台「病历管理」）。"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import medcase_service as service
from app.schemas.skill_runs import BATCH_OBJECT_MAX
from app.services import medcase_auto_read_service as reads
from app.services.medcase_read_state import ReadStatusFilter

router = APIRouter(prefix="/medcases", tags=["medcases"])


class MedcaseUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    patient_code: str | None = Field(None, max_length=50)
    patient_name: str | None = Field(None, max_length=100)
    visit_type: Literal[1, 2] = 1
    visit_number: str | None = Field(None, max_length=100)
    visit_date: date | None = None
    note: str | None = Field(None, max_length=100)
    mc_code: str | None = Field(None, max_length=40)
    category_ids: list[UUID] = Field(default_factory=list, max_length=100)


class MedcaseReadBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    medcase_ids: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(
        min_length=1, max_length=BATCH_OBJECT_MAX,
    )


@router.get("")
def list_medcases(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    patient_code: str | None = None, patient_name: str | None = None,
    visit_number: str | None = None, mc_code: str | None = None,
    q: str | None = Query(None, max_length=100),
    admission: Literal["inpatient", "discharged", "outpatient"] | None = None,
    visit_type: int | None = None,
    gender: Literal["男", "女", "无"] | None = None,
    age_min: int | None = Query(None, ge=0),
    age_max: int | None = Query(None, ge=0),
    department: str | None = None, diagnosis: str | None = None,
    created_from: date | None = None, created_to: date | None = None,
    visit_from: date | None = None, visit_to: date | None = None,
    order_by: str = "created_at", order_dir: str = "desc",
    category_id: str | None = Query(None, max_length=36),
    read_status: ReadStatusFilter | None = None,
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    if age_min is not None and age_max is not None and age_min > age_max:
        raise HTTPException(422, "年龄下限不能大于上限")
    dates = dict(created_from=created_from, created_to=created_to, visit_from=visit_from, visit_to=visit_to)
    filters = dict(patient_code=patient_code, patient_name=patient_name, visit_number=visit_number, category_id=category_id,
                   mc_code=mc_code, visit_type=visit_type, read_status=read_status,
                   gender=gender, age_min=age_min, age_max=age_max, department=department, diagnosis=diagnosis,
                   q=q, admission=admission,
                   **{key: value.isoformat() if value else None for key, value in dates.items()})
    return ok(service.list_medcases(conn, user, filters, page=page, page_size=page_size,
                                    order_by=order_by, order_dir=order_dir))


@router.post("")
def create_medcase(body: MedcaseUpsert, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.create_medcase(conn, user, body.model_dump()))


@router.get("/{medcase_id}/workspace")
def medcase_workspace(medcase_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.medcase_workspace(conn, user, medcase_id))


@router.post("/{medcase_id}/read", status_code=202)
def read_medcase(medcase_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(reads.enqueue_manual_read(conn, user, medcase_id))


@router.post("/read-batch", status_code=202)
def read_medcase_batch(body: MedcaseReadBatch, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(reads.enqueue_manual_read_batch(conn, user, body.medcase_ids))


@router.get("/{medcase_id}/details")
def list_medcase_details(
    medcase_id: str, category: str | None = Query(None, max_length=50), keyword: str | None = Query(None, max_length=100),
    visit_date: date | None = None, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200),
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    return ok(service.list_medcase_details(conn, user, medcase_id, category=category, keyword=keyword,
                                           visit_date=visit_date.isoformat() if visit_date else None,
                                           offset=offset, limit=limit))


@router.get("/{medcase_id}/clinical-details")
def list_clinical_details(
    medcase_id: str, tab: Literal["orders", "diagnosis", "labs", "course"],
    filter: str = "all", page: int = Query(1, ge=1), group_by: Literal["start_date"] | None = None,
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    return ok(service.list_clinical_details(conn, user, medcase_id, tab=tab, filter_key=filter, page=page, group_by=group_by))


@router.get("/{medcase_id}/details/{detail_id}")
def get_medcase_detail(medcase_id: str, detail_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.get_medcase_detail(conn, user, medcase_id, detail_id))


@router.delete("/{medcase_id}")
def delete_medcase(medcase_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    service.delete_medcase(conn, user, medcase_id)
    return ok({"deleted": True})
