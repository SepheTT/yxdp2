from __future__ import annotations

from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.core.database import execute, fetch_one
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import medcase_categories as service

router = APIRouter(prefix="/medcase-categories", tags=["medcase-categories"])


class CategoryName(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("分类名称不能为空")
        return value


class CategoryCreate(CategoryName):
    parent_id: UUID | None = None


class CategoryAssignment(BaseModel):
    medcase_ids: list[str] = Field(min_length=1, max_length=1000)
    category_ids: list[UUID] = Field(default_factory=list, max_length=100)
    mode: Literal["add", "remove", "replace", "move"] = "replace"
    source_category_id: UUID | None = None


@router.get("")
def list_categories(user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.list_categories(conn, service.identity(conn, user.user_id)["owner"]))


@router.post("")
def create_category(body: CategoryCreate, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    owner = service.identity(conn, user.user_id)["owner"]
    if body.parent_id:
        service.validate_categories(conn, owner, [body.parent_id])
    category_id = uuid4()
    execute(conn, "INSERT INTO medcase_user_categories(id,user_id,name,parent_id) VALUES (%s,%s,%s,%s)",
            (category_id, owner, body.name, body.parent_id))
    return ok({"id": category_id})


@router.post("/assign")
def assign_categories(body: CategoryAssignment, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    owner = service.identity(conn, user.user_id)["owner"]
    service.assign(conn, owner, body.medcase_ids, body.category_ids, body.mode,
                   source_category_id=body.source_category_id)
    return ok({"success": True})


@router.patch("/{category_id}")
def rename_category(category_id: UUID, body: CategoryName, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    owner = service.identity(conn, user.user_id)["owner"]
    row = fetch_one(conn, """UPDATE medcase_user_categories SET name=%s,updated_at=now()
        WHERE id=%s AND user_id=%s RETURNING id""", (body.name, category_id, owner))
    if not row:
        raise HTTPException(404, "分类不存在")
    return ok({"success": True})


@router.delete("/{category_id}")
def delete_category(category_id: UUID, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    owner = service.identity(conn, user.user_id)["owner"]
    row = fetch_one(conn, "DELETE FROM medcase_user_categories WHERE id=%s AND user_id=%s RETURNING id",
                    (category_id, owner))
    if not row:
        raise HTTPException(404, "分类不存在")
    return ok({"success": True})
