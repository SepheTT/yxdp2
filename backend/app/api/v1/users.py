"""Admin-only user management CRUD API."""
from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field, field_validator

from app.api.deps import get_db, require_role
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.auth_service import (
    VALID_ACCESS_PROFILES,
    create_user,
    get_user_by_id,
    get_user_by_username,
    normalize_access_profile,
    update_user_password,
)

router = APIRouter(prefix="/users", tags=["users"])
logger = logging.getLogger(__name__)


# ── Request / Response schemas ────────────────────────────────────


class MedcaseBindingRequest(BaseModel):
    med_ext_id: str | None = Field(default=None, max_length=40)

    @field_validator("med_ext_id", mode="before")
    @classmethod
    def normalize_med_ext_id(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if any(not " " <= char <= "~" for char in value):
                raise ValueError("病案导入外部用户 ID 仅支持可打印的 ASCII 字符")
            return value or None
        return value


class CreateUserRequest(MedcaseBindingRequest):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: str = "member"
    access_profile: str = Field(default="standard")
    display_name: Optional[str] = None
    email: Optional[str] = None
    department: Optional[str] = None
    is_department_head: Optional[bool] = None
    is_clinical_reviewer: bool = False
    clinical_reviewer_reason: Optional[str] = Field(default=None, max_length=500)


class UpdateUserRequest(MedcaseBindingRequest):
    role: Optional[str] = None
    access_profile: Optional[str] = None
    display_name: Optional[str] = None
    email: Optional[str] = None
    department: Optional[str] = None
    is_active: Optional[bool] = None
    is_department_head: Optional[bool] = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=6, max_length=128)


class ClinicalReviewerGrantRequest(BaseModel):
    granted: bool
    reason: str = Field(min_length=3, max_length=500)


# ── Helpers ───────────────────────────────────────────────────────

VALID_ROLES = {"admin", "member", "viewer"}


def _set_clinical_reviewer(
    conn,
    *,
    user_id: str,
    granted: bool,
    reason: str,
    granted_by: str,
) -> None:
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE users SET is_clinical_reviewer = %s, updated_at = %s WHERE user_id = %s",
        (bool(granted), now, user_id),
    )
    execute(
        conn,
        """
        INSERT INTO permission_grant_audit(
          grant_audit_id, user_id, capability, granted_by, granted, reason, ts
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            f"pga_{uuid.uuid4().hex}",
            user_id,
            "clinical_reviewer",
            granted_by,
            bool(granted),
            reason.strip(),
            now,
        ),
    )


def _validate_role_and_access_profile(role: str, access_profile: str) -> None:
    if role not in VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"invalid role: {role}")
    if access_profile not in VALID_ACCESS_PROFILES:
        raise HTTPException(status_code=400, detail=f"invalid access_profile: {access_profile}")
    # TODO(chat-only-phase2): revisit the admin restriction before allowing
    # any non-standard admin access_profile combinations in later phases.
    if role == "admin" and access_profile != "standard":
        raise HTTPException(
            status_code=400,
            detail="admin users must use standard access_profile in phase 1",
        )


def _user_row_to_dict(row: dict) -> dict:
    """Strip password_hash and normalise for API response."""
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "display_name": row.get("display_name"),
        "email": row.get("email"),
        "med_ext_id": row.get("med_ext_id"),
        "role": row["role"],
        "access_profile": normalize_access_profile(
            row.get("role"),
            row.get("access_profile"),
            emit_warning=False,
        ),
        "department": row.get("department"),
        "is_department_head": bool(row.get("is_department_head")),
        "is_clinical_reviewer": bool(row.get("is_clinical_reviewer")),
        "is_active": row["is_active"],
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
    }


def _user_with_med_ext_id(conn, user_id: str) -> dict | None:
    """Mainline user row plus the hospital import binding (users.med_ext_id)."""
    user = get_user_by_id(conn, user_id)
    if user is not None:
        row = fetch_one(conn, "SELECT med_ext_id FROM users WHERE user_id = %s", (user_id,))
        user = {**user, "med_ext_id": (row or {}).get("med_ext_id")}
    return user


def _update_user_fields(conn, user_id: str, fields: list[str], values: list) -> None:
    try:
        execute(conn, f"UPDATE users SET {', '.join(fields)} WHERE user_id = %s", (*values, user_id))
    except UniqueViolation as exc:
        if exc.diag.constraint_name == "uq_users_med_ext_id":
            raise HTTPException(409, "该病案导入外部用户 ID 已绑定其他账号") from exc
        raise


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
        f"SELECT user_id, username, display_name, email, role, access_profile, department, "
        f"is_department_head, is_clinical_reviewer, is_active, created_at, med_ext_id, "
        f"EXISTS (SELECT 1 FROM user_filex_bindings AS binding WHERE binding.user_id = users.user_id) "
        f"AS has_filex_binding "
        f"FROM users{where_sql} ORDER BY created_at DESC LIMIT %s OFFSET %s",
        tuple(params) + (page_size, offset),
    )

    return ok({
        "items": [{**_user_row_to_dict(r), "has_filex_binding": bool(r.get("has_filex_binding"))} for r in rows],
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
    access_profile = payload.access_profile
    _validate_role_and_access_profile(payload.role, access_profile)
    if payload.is_clinical_reviewer and payload.role == "viewer":
        raise HTTPException(status_code=400, detail="clinical reviewer requires member or admin role")
    if payload.is_clinical_reviewer and len(str(payload.clinical_reviewer_reason or "").strip()) < 3:
        raise HTTPException(status_code=400, detail="clinical reviewer grant reason is required")

    # Check duplicate username
    if get_user_by_username(conn, payload.username):
        raise HTTPException(status_code=409, detail="username already exists")

    try:
        user_id = create_user(
            conn,
            username=payload.username,
            password=payload.password,
            role=payload.role,
            access_profile=access_profile,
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
    if payload.med_ext_id is not None:
        _extra_updates.append("med_ext_id = %s")
        _extra_params.append(payload.med_ext_id)
    if _extra_updates:
        _update_user_fields(conn, user_id, _extra_updates, _extra_params)

    if payload.is_clinical_reviewer:
        _set_clinical_reviewer(
            conn,
            user_id=user_id,
            granted=True,
            reason=str(payload.clinical_reviewer_reason),
            granted_by=current_user.user_id,
        )

    user = _user_with_med_ext_id(conn, user_id)
    return ok(_user_row_to_dict(user))


@router.patch("/{user_id}")
def update_user_endpoint(
    user_id: str,
    payload: UpdateUserRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """PATCH /users/{id} -- update user role/status (admin only)."""
    user = _user_with_med_ext_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    stored_access_profile = user.get("access_profile")
    normalized_stored_access_profile = normalize_access_profile(
        user.get("role"),
        stored_access_profile,
        emit_warning=False,
    )
    effective_current_access_profile = stored_access_profile or "standard"
    should_repair_access_profile = (
        payload.role is None
        and payload.access_profile is None
        and normalized_stored_access_profile != effective_current_access_profile
    )

    next_role = payload.role if payload.role is not None else user["role"]
    next_access_profile = (
        payload.access_profile
        if payload.access_profile is not None
        else (
            normalized_stored_access_profile
            if should_repair_access_profile
            else effective_current_access_profile
        )
    )
    _validate_role_and_access_profile(next_role, next_access_profile)
    revoke_clinical_reviewer = (
        next_role == "viewer" and bool(user.get("is_clinical_reviewer"))
    )

    if should_repair_access_profile:
        logger.info(
            "Auto-repaired dirty access_profile during user update: user_id=%s role=%r stored=%r repaired=%r",
            user_id,
            user.get("role"),
            stored_access_profile,
            next_access_profile,
        )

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
    if payload.access_profile is not None:
        updates.append("access_profile = %s")
        params.append(payload.access_profile)
    elif should_repair_access_profile:
        updates.append("access_profile = %s")
        params.append(next_access_profile)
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
    if "med_ext_id" in payload.model_fields_set:
        updates.append("med_ext_id = %s")
        params.append(payload.med_ext_id)

    if not updates:
        return ok(_user_row_to_dict(user))

    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    try:
        _update_user_fields(conn, user_id, updates, params)
        if revoke_clinical_reviewer:
            _set_clinical_reviewer(
                conn,
                user_id=user_id,
                granted=False,
                reason="role demoted to viewer",
                granted_by=current_user.user_id,
            )
    except Exception as exc:
        exc_str = str(exc).lower()
        if "unique" in exc_str or "duplicate" in exc_str:
            raise HTTPException(status_code=409, detail="email already in use")
        raise

    updated = _user_with_med_ext_id(conn, user_id)
    response_payload = _user_row_to_dict(updated)
    if should_repair_access_profile:
        response_payload["access_profile_repaired"] = True
    return ok(response_payload)


@router.post("/{user_id}/clinical-reviewer")
def set_clinical_reviewer_endpoint(
    user_id: str,
    payload: ClinicalReviewerGrantRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Grant or revoke the clinical reviewer capability with an audit row."""
    user = _user_with_med_ext_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")
    if payload.granted and user.get("role") == "viewer":
        raise HTTPException(status_code=400, detail="clinical reviewer requires member or admin role")

    _set_clinical_reviewer(
        conn,
        user_id=user_id,
        granted=payload.granted,
        reason=payload.reason,
        granted_by=current_user.user_id,
    )
    updated = _user_with_med_ext_id(conn, user_id)
    return ok(_user_row_to_dict(updated))


@router.post("/{user_id}/reset-password")
def reset_password_endpoint(
    user_id: str,
    payload: ResetPasswordRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """POST /users/{id}/reset-password (admin only)."""
    user = _user_with_med_ext_id(conn, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="user not found")

    update_user_password(conn, user_id, payload.new_password)
    return ok({"user_id": user_id, "password_reset": True})
