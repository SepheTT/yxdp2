"""Admin-only user management CRUD API."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.auth_service import (
    create_user,
    get_user_by_id,
    get_user_by_username,
    update_user_password,
)

router = APIRouter(prefix="/users", tags=["users"])


# ── Request / Response schemas ────────────────────────────────────


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: str = "member"
    display_name: Optional[str] = None
    email: Optional[str] = None
    department: Optional[str] = None
    is_department_head: Optional[bool] = None


class UpdateUserRequest(BaseModel):
    role: Optional[str] = None
    display_name: Optional[str] = None
    email: Optional[str] = None
    department: Optional[str] = None
    is_active: Optional[bool] = None
    is_department_head: Optional[bool] = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=6, max_length=128)


# ── Helpers ───────────────────────────────────────────────────────

VALID_ROLES = {"admin", "member", "viewer"}


def _user_row_to_dict(row: dict) -> dict:
    """Strip password_hash and normalise for API response."""
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "display_name": row.get("display_name"),
        "email": row.get("email"),
        "role": row["role"],
        "department": row.get("department"),
        "is_department_head": bool(row.get("is_department_head")),
        "is_active": row["is_active"],
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
    }


# ── Endpoints ─────────────────────────────────────────────────────


@router.get("")
def list_users(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    q: str = Query(default="", description="Search username / display_name"),
    role: str = Query(default="", description="Filter by role"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    """GET /users -- list all users (admin only)."""
    where_clauses: list[str] = []
    params: list = []

    if q:
        where_clauses.append("(username ILIKE %s OR display_name ILIKE %s)")
        like = f"%{q}%"
        params.extend([like, like])

    if role:
        where_clauses.append("role = %s")
        params.append(role)

    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    # Total count
    count_row = fetch_one(conn, f"SELECT COUNT(*) AS cnt FROM users{where_sql}", tuple(params))
    total = count_row["cnt"] if count_row else 0

    # Paginated rows
    offset = (page - 1) * page_size
    rows = fetch_all(
        conn,
        f"SELECT user_id, username, display_name, email, role, department, is_department_head, is_active, created_at "
        f"FROM users{where_sql} ORDER BY created_at DESC LIMIT %s OFFSET %s",
        tuple(params) + (page_size, offset),
    )

    return ok({
        "items": [_user_row_to_dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.post("")
def create_user_endpoint(
    payload: CreateUserRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """POST /users -- create user (admin only)."""
    if payload.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"invalid role: {payload.role}")

    # Check duplicate username
    if get_user_by_username(conn, payload.username):
        raise HTTPException(status_code=409, detail="username already exists")

    try:
        user_id = create_user(
            conn,
            username=payload.username,
            password=payload.password,
            role=payload.role,
            display_name=payload.display_name or None,
            email=payload.email.strip() if payload.email and payload.email.strip() else None,
        )
    except Exception as exc:
        exc_str = str(exc).lower()
        if "unique" in exc_str or "duplicate" in exc_str:
            raise HTTPException(status_code=409, detail="email already in use")
        raise

    # Set department / is_department_head if provided (create_user doesn't support them directly)
    _extra_updates: list[str] = []
    _extra_params: list = []
    if payload.department:
        _extra_updates.append("department = %s")
        _extra_params.append(payload.department)
    if payload.is_department_head is not None:
        _extra_updates.append("is_department_head = %s")
        _extra_params.append(payload.is_department_head)
    if _extra_updates:
        _extra_params.append(user_id)
        execute(
            conn,
            f"UPDATE users SET {', '.join(_extra_updates)} WHERE user_id = %s",
            tuple(_extra_params),
        )

    user = get_user_by_id(conn, user_id)
    return ok(_user_row_to_dict(user))


@router.patch("/{user_id}")
def update_user_endpoint(
    user_id: str,
    payload: UpdateUserRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """PATCH /users/{id} -- update user role/status (admin only)."""
    user = get_user_by_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    if payload.role is not None and payload.role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"invalid role: {payload.role}")

    # Prevent admin from demoting themselves
    if user_id == current_user.user_id and payload.role and payload.role != "admin":
        raise HTTPException(status_code=400, detail="cannot demote yourself")

    # Prevent admin from deactivating themselves
    if user_id == current_user.user_id and payload.is_active is False:
        raise HTTPException(status_code=400, detail="cannot deactivate yourself")

    updates: list[str] = []
    params: list = []

    if payload.role is not None:
        updates.append("role = %s")
        params.append(payload.role)
    if payload.display_name is not None:
        updates.append("display_name = %s")
        params.append(payload.display_name)
    if payload.email is not None:
        updates.append("email = %s")
        params.append(payload.email.strip() if payload.email.strip() else None)
    if payload.department is not None:
        updates.append("department = %s")
        params.append(payload.department)
    if payload.is_active is not None:
        updates.append("is_active = %s")
        params.append(payload.is_active)
    if payload.is_department_head is not None:
        updates.append("is_department_head = %s")
        params.append(payload.is_department_head)

    if not updates:
        return ok(_user_row_to_dict(user))

    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(user_id)

    try:
        execute(
            conn,
            f"UPDATE users SET {', '.join(updates)} WHERE user_id = %s",
            tuple(params),
        )
    except Exception as exc:
        exc_str = str(exc).lower()
        if "unique" in exc_str or "duplicate" in exc_str:
            raise HTTPException(status_code=409, detail="email already in use")
        raise

    updated = get_user_by_id(conn, user_id)
    return ok(_user_row_to_dict(updated))


@router.post("/{user_id}/reset-password")
def reset_password_endpoint(
    user_id: str,
    payload: ResetPasswordRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """POST /users/{id}/reset-password (admin only)."""
    user = get_user_by_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    update_user_password(conn, user_id, payload.new_password)
    return ok({"user_id": user_id, "password_reset": True})
