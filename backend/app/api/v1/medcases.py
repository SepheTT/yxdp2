"""病案主数据管理 API（工作台「病历管理」）。"""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import medcase_service as service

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


@router.get("")
def list_medcases(
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
    patient_code: str | None = None, patient_name: str | None = None,
    visit_number: str | None = None, mc_code: str | None = None,
    visit_type: int | None = None,
    created_from: date | None = None, created_to: date | None = None,
    visit_from: date | None = None, visit_to: date | None = None,
    order_by: str = "created_at", order_dir: str = "desc",
    user: CurrentUser = Depends(_writer), conn=Depends(get_db),
):
    dates = dict(created_from=created_from, created_to=created_to, visit_from=visit_from, visit_to=visit_to)
    filters = dict(patient_code=patient_code, patient_name=patient_name, visit_number=visit_number,
                   mc_code=mc_code, visit_type=visit_type,
                   **{key: value.isoformat() if value else None for key, value in dates.items()})
    return ok(service.list_medcases(conn, user, filters, page=page, page_size=page_size,
                                    order_by=order_by, order_dir=order_dir))


@router.post("")
def create_medcase(body: MedcaseUpsert, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.create_medcase(conn, user, body.model_dump()))


@router.put("/{medcase_id}")
def update_medcase(medcase_id: str, body: MedcaseUpsert,
                   user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.update_medcase(conn, user, medcase_id, body.model_dump(exclude_unset=True)))


@router.delete("/{medcase_id}")
def delete_medcase(medcase_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    service.delete_medcase(conn, user, medcase_id)
    return ok({"deleted": True})
