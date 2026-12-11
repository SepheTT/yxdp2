"""Auth API: login, user profile, password, API tokens."""
from __future__ import annotations

import logging

import psycopg

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import get_current_user, get_db, require_role
from app.schemas.auth import (
    ChangePasswordRequest,
    CreateApiTokenRequest,
    CurrentUser,
    LoginRequest,
    UpdateMeRequest,
)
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
# LOCAL（非上游）：SSO 开启时把本地登录收敛成"管理员应急通道"
from app.services.sso_settings_service import (
    local_login_policy,
    resolve_sso_login_config,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    """审计用来源 IP（反代场景取 X-Forwarded-For 第一段；仅记日志，不参与鉴权）。"""
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"



@router.post("/login")
def login(req: LoginRequest, request: Request, conn=Depends(get_db)):
    """POST /auth/login — username + password → JWT token.

    LOCAL（非上游）：SSO 开启时，本地登录退化为**管理员应急通道**
    （见 sso_settings_service.local_login_policy）：
      · allow_local_admin=false → 一律拒绝（连管理员也不行）
      · allow_local_admin=true  → 只放行 role=admin，其余返回 403 并提示走统一登录
    SSO 关闭时，本接口的行为与本改动之前**完全一致**。
    """
    config = resolve_sso_login_config(conn)

    # 第一道：配置层（不需要校验口令）
    allowed, reason = local_login_policy(config)
    if not allowed:
        logger.warning(
            "local_login_rejected stage=config username=%s ip=%s",
            req.username, _client_ip(request),
        )
        raise HTTPException(403, reason)

    try:
        user = authenticate_user(conn, req.username, req.password)
    except ValueError as exc:
        raise HTTPException(401, str(exc))
    finally:
        if isinstance(conn, psycopg.Connection):
            conn.rollback()  # Password login only reads users.

    # 第二道：角色层（口令已通过，这里才判角色，不泄露账号是否存在）
    allowed, reason = local_login_policy(config, user.get("role"))
    if not allowed:
        logger.warning(
            "local_login_rejected stage=role user=%s role=%s ip=%s",
            user.get("username"), user.get("role"), _client_ip(request),
        )
        raise HTTPException(403, reason)

    if config.enabled:
        # 审计：谁、何时、来源 IP、以什么身份走了应急通道
        logger.info(
            "local_admin_fallback_login user=%s role=%s ip=%s sso_issuer=%s",
            user.get("username"), user.get("role"), _client_ip(request), config.issuer,
        )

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
    if not user:
        # Legacy static-token user not in DB → return synthetic profile.
        # The fixed debug principal is always persisted by get_current_user.
        return ok(
            {
                "user_id": current_user.user_id,
                "username": current_user.user_id,
                "display_name": current_user.display_name,
                "email": None,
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
