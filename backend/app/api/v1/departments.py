"""Department management API — Phase 1 unified permission."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok

router = APIRouter(prefix="/departments", tags=["departments"])


# ── Request schemas ──────────────────────────────────────────────


class CreateDepartmentRequest(BaseModel):
    department_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)


class UpdateDepartmentRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    is_active: Optional[bool] = None


# ── Endpoints ────────────────────────────────────────────────────


@router.get("")
def list_departments(
    include_inactive: bool = Query(default=False),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    """GET /departments — list departments (viewer+). Admin can include inactive."""
    if include_inactive and current_user.is_admin:
        rows = fetch_all(
            conn,
            "SELECT department_id, name, is_active, created_at, updated_at "
            "FROM departments ORDER BY is_active DESC, name",
        )
    else:
        rows = fetch_all(
            conn,
            "SELECT department_id, name, is_active, created_at, updated_at "
            "FROM departments WHERE is_active = true ORDER BY name",
        )
    return ok({"items": [dict(r) for r in rows]})


@router.post("")
def create_department(
    payload: CreateDepartmentRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """POST /departments — create department (admin only)."""
    existing = fetch_one(
        conn,
        "SELECT department_id FROM departments WHERE department_id = %s",
        (payload.department_id,),
    )
    if existing:
        raise HTTPException(status_code=409, detail="department_id already exists")

    now = utc_now_iso()
    execute(
        conn,
        "INSERT INTO departments (department_id, name, is_active, created_at, updated_at) "
        "VALUES (%s, %s, true, %s, %s)",
        (payload.department_id, payload.name, now, now),
    )
    return ok({
        "department_id": payload.department_id,
        "name": payload.name,
        "is_active": True,
    })


@router.put("/{department_id}")
def update_department(
    department_id: str,
    payload: UpdateDepartmentRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """PUT /departments/{id} — update department (admin only)."""
    dept = fetch_one(
        conn,
        "SELECT department_id, name, is_active FROM departments WHERE department_id = %s",
        (department_id,),
    )
    if not dept:
        raise HTTPException(status_code=404, detail="department not found")

    # If deactivating, check references (users + department-level KB docs)
    if payload.is_active is False and dept["is_active"]:
        user_count = fetch_one(
            conn,
            "SELECT COUNT(*) AS cnt FROM users WHERE department = %s AND is_active = true",
            (department_id,),
        )
        if user_count and user_count["cnt"] > 0:
            raise HTTPException(
                status_code=409,
                detail=f"cannot deactivate: {user_count['cnt']} active users in this department",
            )
        kb_count = fetch_one(
            conn,
            "SELECT COUNT(*) AS cnt FROM kb_documents WHERE kb_tier = 'department' AND department_id = %s",
            (department_id,),
        )
        if kb_count and kb_count["cnt"] > 0:
            raise HTTPException(
                status_code=409,
                detail=f"cannot deactivate: {kb_count['cnt']} department-level KB documents reference this department",
            )

    updates: list[str] = []
    params: list = []
    if payload.name is not None:
        updates.append("name = %s")
        params.append(payload.name)
    if payload.is_active is not None:
        updates.append("is_active = %s")
        params.append(payload.is_active)

    if not updates:
        return ok(dict(dept))

    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(department_id)

    execute(
        conn,
        f"UPDATE departments SET {', '.join(updates)} WHERE department_id = %s",
        tuple(params),
    )
    updated = fetch_one(
        conn,
        "SELECT department_id, name, is_active, created_at, updated_at FROM departments WHERE department_id = %s",
        (department_id,),
    )
    return ok(dict(updated))
