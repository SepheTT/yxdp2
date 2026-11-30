"""Auth API: login, user profile, password, API tokens."""
from __future__ import annotations

import psycopg

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user, get_db, require_role
from app.schemas.auth import (
    ChangePasswordRequest,
    CreateApiTokenRequest,
    CurrentUser,
    LoginRequest,
    UpdateMeRequest,
)
from app.core.database import fetch_one
from app.schemas.common import ok
from app.services.auth_service import (
    authenticate_user,
    create_api_token,
    create_jwt,
    get_user_by_id,
    list_api_tokens,
    normalize_access_profile,
    revoke_api_token,
    update_user_password,
    update_user_profile,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login")
def login(req: LoginRequest, conn=Depends(get_db)):
    """POST /auth/login — username + password → JWT token."""
    try:
        user = authenticate_user(conn, req.username, req.password)
    except ValueError as exc:
        raise HTTPException(401, str(exc))
    finally:
        if isinstance(conn, psycopg.Connection):
            conn.rollback()  # Password login only reads users.
    try:
        token = create_jwt(
            user["user_id"],
            user["role"],
            user.get("display_name") or user["username"],
        )
    except RuntimeError as exc:
        raise HTTPException(503, f"auth service misconfigured: {exc}")
    return ok(
        {
            "token": token,
            "user_id": user["user_id"],
            "username": user["username"],
            "display_name": user.get("display_name"),
            "role": user["role"],
            "access_profile": normalize_access_profile(user.get("role"), user.get("access_profile")),
            "department": user.get("department"),
            "is_department_head": bool(user.get("is_department_head")),
            "is_clinical_reviewer": bool(user.get("is_clinical_reviewer")),
        }
    )


@router.post("/logout")
def logout(current_user: CurrentUser = Depends(get_current_user)):
    """POST /auth/logout — client-side token cleanup.

    Server-side token blacklist is not implemented in PR1.
    Client is responsible for clearing localStorage.
    """
    return ok({"message": "logged out"})


@router.get("/me")
def me(
    current_user: CurrentUser = Depends(get_current_user),
    conn=Depends(get_db),
):
    """GET /auth/me — current user profile."""
    user = get_user_by_id(conn, current_user.user_id)
    if user:
        # Hospital medcase import binding; the pharmacist workstation reads it.
        binding = fetch_one(conn, "SELECT med_ext_id FROM users WHERE user_id = %s", (current_user.user_id,))
        user = {**user, "med_ext_id": (binding or {}).get("med_ext_id")}
    if not user:
        # Legacy static-token user not in DB → return synthetic profile.
        # The fixed debug principal is always persisted by get_current_user.
        return ok(
            {
                "user_id": current_user.user_id,
                "username": current_user.user_id,
                "display_name": current_user.display_name,
                "email": None,
                "med_ext_id": None,
                "role": current_user.role,
                "access_profile": normalize_access_profile(current_user.role, current_user.access_profile),
                "department": current_user.department,
                "is_department_head": current_user.is_department_head,
                "is_clinical_reviewer": current_user.is_clinical_reviewer,
                "created_at": "",
            }
        )
    return ok(
        {
            "user_id": user["user_id"],
            "username": user["username"],
            "display_name": user.get("display_name"),
            "email": user.get("email"),
            "med_ext_id": user.get("med_ext_id"),
            "role": user["role"],
            "access_profile": normalize_access_profile(user.get("role"), user.get("access_profile")),
            "department": user.get("department"),
            "is_department_head": bool(user.get("is_department_head")),
            "is_clinical_reviewer": bool(user.get("is_clinical_reviewer")),
            "created_at": user["created_at"],
        }
    )


@router.patch("/me")
def update_me(
    req: UpdateMeRequest,
    current_user: CurrentUser = Depends(get_current_user),
    conn=Depends(get_db),
):
    """PATCH /auth/me — update display_name, email."""
    try:
        user = update_user_profile(
            conn,
            current_user.user_id,
            display_name=req.display_name,
            email=req.email,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        # Catch DB unique constraint violations (e.g. duplicate email)
        exc_str = str(exc).lower()
        if "unique" in exc_str or "duplicate" in exc_str:
            raise HTTPException(409, "email already in use")
        raise
    return ok(
        {
            "user_id": user["user_id"],
            "username": user["username"],
            "display_name": user.get("display_name"),
            "email": user.get("email"),
        }
    )


@router.post("/change-password")
def change_password(
    req: ChangePasswordRequest,
    current_user: CurrentUser = Depends(get_current_user),
    conn=Depends(get_db),
):
    """POST /auth/change-password — verify old password, set new."""
    user = get_user_by_id(conn, current_user.user_id)
    if not user:
        raise HTTPException(404, "user not found")
    if not verify_password(req.old_password, user["password_hash"]):
        raise HTTPException(400, "incorrect current password")
    update_user_password(conn, current_user.user_id, req.new_password)
    return ok({"message": "password changed"})


# ── API Token CRUD ─────────────────────────────────────────────────


@router.get("/api-tokens")
def list_tokens(
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """GET /auth/api-tokens — list user's API tokens (masked)."""
    tokens = list_api_tokens(conn, current_user.user_id)
    return ok(tokens)


@router.post("/api-tokens")
def create_token(
    req: CreateApiTokenRequest,
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """POST /auth/api-tokens — create new API token, return plain text once."""
    # A debug actor is authenticated only by local configuration/header state.
    # Never turn that temporary trust into a durable bearer credential, even
    # though the fixed debug principal is now persisted for service-layer FK
    # and actor validation.
    if current_user.auth_method == "debug":
        raise HTTPException(400, "cannot create API tokens for debug users — log in first")

    # Legacy static-token identities still need a persisted user row.
    user = get_user_by_id(conn, current_user.user_id)
    if not user:
        raise HTTPException(400, "cannot create API tokens for synthetic users — log in first")
    token_id, plain_token = create_api_token(
        conn, current_user.user_id, req.name
    )
    return ok(
        {
            "token_id": token_id,
            "name": req.name,
            "token_prefix": plain_token[:8],
            "plain_token": plain_token,
        }
    )


@router.delete("/api-tokens/{token_id}")
def delete_token(
    token_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """DELETE /auth/api-tokens/{token_id} — revoke token."""
    if not revoke_api_token(conn, current_user.user_id, token_id):
        raise HTTPException(404, "token not found")
    return ok({"message": "token revoked"})
