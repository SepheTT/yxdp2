"""LOCAL（非上游）—— 统一登录模块的 HTTP 接口。

对外三条（登录页/回调用，不要求登录态）：
  GET  /sso/status    是否开启、入口地址、没生效的原因
  GET  /sso/start     开始授权码登录（302 到统一登录，带签名流程 cookie）
  POST /sso/callback  回调：换票 → 验票 → 绑定/JIT → 签发现有的本地 JWT
  GET  /sso/logout    跳统一登录的登出端点（登出后回到本系统登录页）

管理三条（仅管理员，供管理后台「单点登录」页面）：
  GET  /sso/settings        读配置（密钥只回「已配置/未配置」）
  PUT  /sso/settings        保存配置（密钥加密入库，永不明文回显）
  POST /sso/settings/test   测试连接（只读 discovery，不碰任何账号）

配置**全部在数据库**（见 `sso_settings_service`），本模块不读任何 SSO 环境变量。
"""
from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.api.deps import get_current_user, get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import fail, ok
from app.services import sso_service as sso
from app.services.auth_service import create_jwt, normalize_access_profile
from app.services.sso_settings_service import (
    get_sso_settings,
    public_sso_status,
    resolve_sso_login_config,
    update_sso_settings,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sso", tags=["sso"])

FLOW_COOKIE_NAME = "yxdp2_sso_flow"
FLOW_COOKIE_MAX_AGE = sso.FLOW_TTL_SECONDS


class SsoCallbackRequest(BaseModel):
    code: str
    state: str


class SsoSettingsUpdate(BaseModel):
    enabled: bool = False
    app_base_url: str = ""
    issuer: str = ""
    client_id: str = ""
    # None 或空串 = 不改动已保存的密钥
    client_secret: str | None = None
    post_logout_redirect_uri: str = ""
    jit_enabled: bool = True
    jit_default_role: str = "viewer"
    allow_local_admin: bool = True
    version: int = 0


class SsoTestRequest(BaseModel):
    issuer: str = ""


def _login_response(user: dict, *, next_path: str) -> dict:
    """与 `POST /auth/login` 完全同构的登录响应，前端复用同一套登录态写入。"""
    token = create_jwt(
        user["user_id"],
        user["role"],
        user.get("display_name") or user["username"],
    )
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
            "next": next_path,
        }
    )


# ── 登录页用的公开接口 ─────────────────────────────────────────────


@router.get("/status")
def sso_status(conn=Depends(get_db)):
    """登录页据此决定：显示密码表单，还是直接跳统一登录。"""
    return ok(public_sso_status(conn))


@router.get("/start")
def sso_start(next: str = "/", conn=Depends(get_db)):
    config = resolve_sso_login_config(conn)
    next_path = sso.safe_next_path(next)
    if not config.ready:
        if config.app_base_url:
            # 已填过对外地址：把人送回登录页并带上原因，别丢一个 JSON 给浏览器。
            return RedirectResponse(f"{config.app_base_url}/login?sso=unavailable", status_code=302)
        raise HTTPException(409, "统一登录尚未配置完成，请联系信息中心")

    try:
        discovery = sso.fetch_discovery(config.issuer)
    except sso.SsoError as exc:
        # 统一登录不可达 / 配错地址时**不要抛 500**（实测过：容器后端连不到 SSO 时
        # 会直接 Internal Server Error，用户只看到错误页）。送回登录页并给中文提示。
        logger.warning("sso_start_failed code=%s detail=%s", exc.code, exc.message)
        if config.app_base_url:
            return RedirectResponse(f"{config.app_base_url}/login?sso=unavailable", status_code=302)
        raise HTTPException(exc.http_status, exc.message) from exc

    state = sso.new_state()
    nonce = sso.new_nonce()
    verifier, challenge = sso.make_pkce()
    authorize_url = sso.build_authorize_url(
        discovery=discovery,
        client_id=config.client_id,
        redirect_uri=config.redirect_uri,
        scopes=config.scopes,
        state=state,
        nonce=nonce,
        code_challenge=challenge,
    )
    response = RedirectResponse(authorize_url, status_code=302)
    response.set_cookie(
        key=FLOW_COOKIE_NAME,
        value=sso.encode_flow(state, verifier, nonce, next_path),
        max_age=FLOW_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=config.app_base_url.startswith("https://"),
        path="/",
    )
    return response


@router.get("/logout")
def sso_logout(conn=Depends(get_db)):
    """本系统登出后把浏览器送到统一登录的登出端点（一处登出全退）。

    未鉴权路径：拿不到 `id_token_hint`，属于对接文档 §6 里说的**降级**方式
    （Keycloak 会先弹一张「您确定要注销吗？」确认页）。前端正常情况下走
    `/sso/logout-url`（带鉴权）以拿到带 hint 的地址。
    """
    return _logout_redirect(conn, hint=None)


@router.get("/logout-url")
def sso_logout_url(
    current_user: CurrentUser = Depends(get_current_user),
    conn=Depends(get_db),
):
    """带鉴权地返回登出地址，并带上 `id_token_hint`（对接文档 §6 要求）。

    `id_token_hint` 只用于让 Keycloak 确认"是本人要登出"：不带它会先弹确认页、
    SSO 会话不结束，用户点退出后又被免密送回来（上游实测踩过的坑）。
    """
    config = resolve_sso_login_config(conn)
    hint = (
        sso.id_token_hint_for(conn, provider=config.issuer, user_id=current_user.user_id)
        if config.issuer
        else None
    )
    response = _logout_redirect(conn, hint=hint)
    location = response.headers.get("location", "")
    return ok({"url": location, "id_token_hint": bool(hint)})


def _logout_redirect(conn, *, hint: str | None) -> RedirectResponse:
    config = resolve_sso_login_config(conn)
    if not config.ready:
        raise HTTPException(409, "统一登录未启用")
    try:
        discovery = sso.fetch_discovery(config.issuer)
    except sso.SsoError as exc:
        # 同上：不可达时给明确错误，不要 500。
        logger.warning("sso_logout_failed code=%s detail=%s", exc.code, exc.message)
        raise HTTPException(exc.http_status, exc.message) from exc
    endpoint = str(discovery.get("end_session_endpoint") or "")
    if not endpoint:
        raise HTTPException(502, "统一登录没有提供登出端点")
    params = {
        "client_id": config.client_id,
        "post_logout_redirect_uri": config.post_logout_redirect_uri,
    }
    if hint:
        params["id_token_hint"] = hint
    return RedirectResponse(f"{endpoint}?{httpx.QueryParams(params)}", status_code=302)


@router.post("/callback")
def sso_callback(request: Request, payload: SsoCallbackRequest, conn=Depends(get_db)):
    """回调换票。失败一律返回 200 + `success:false`（避免前端的 401 处理把用户又踢回登录页形成回环）。"""
    config = resolve_sso_login_config(conn)
    if not config.enabled:
        return fail("统一登录未启用", "sso_disabled")
    if not config.ready:
        return fail("统一登录尚未配置完成，请联系信息中心", "sso_incomplete")

    raw_flow = request.cookies.get(FLOW_COOKIE_NAME) or ""
    try:
        if not raw_flow:
            raise sso.SsoError("flow_missing", "登录流程已失效，请重新登录", 401)
        flow = sso.decode_flow(raw_flow)
        if flow.get("state") != payload.state:
            raise sso.SsoError("state_mismatch", "登录流程状态不匹配，请重新登录", 401)
        discovery = sso.fetch_discovery(config.issuer)
        token_payload = sso.exchange_code(
            discovery=discovery,
            client_id=config.client_id,
            client_secret=config.client_secret,
            code=payload.code,
            code_verifier=str(flow.get("verifier") or ""),
            redirect_uri=config.redirect_uri,
        )
        claims = sso.verify_id_token(
            discovery=discovery,
            id_token=str(token_payload["id_token"]),
            issuer=config.issuer,
            client_id=config.client_id,
            nonce=str(flow.get("nonce") or "") or None,
        )
        user = sso.authenticate_identity(
            conn,
            provider=config.issuer,
            claims=claims,
            jit_enabled=config.jit_enabled,
            jit_default_role=config.jit_default_role,
            # 存一份 id_token：登出时要作为 id_token_hint 回给统一登录（文档 §6）
            id_token=str(token_payload.get("id_token") or "") or None,
        )
    except sso.SsoError as exc:
        logger.warning("sso_callback_failed code=%s detail=%s", exc.code, exc.message)
        return fail(exc.message, exc.code)

    next_path = sso.safe_next_path(flow.get("next"))
    response_data = _login_response(user, next_path=next_path)
    return response_data


# ── 管理后台：单点登录配置 ─────────────────────────────────────────


@router.get("/settings")
def read_sso_settings(
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    return ok(get_sso_settings(conn))


@router.put("/settings")
def write_sso_settings(
    payload: SsoSettingsUpdate,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    try:
        settings_view = update_sso_settings(
            conn,
            enabled=payload.enabled,
            app_base_url=payload.app_base_url,
            issuer=payload.issuer,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
            post_logout_redirect_uri=payload.post_logout_redirect_uri,
            jit_enabled=payload.jit_enabled,
            jit_default_role=payload.jit_default_role,
            allow_local_admin=payload.allow_local_admin,
            version=payload.version,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ok(settings_view)


@router.post("/settings/test")
def test_sso_settings(
    payload: SsoTestRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """只做只读探测：取一次 discovery，确认地址可用、issuer 一致。不碰任何账号。"""
    stored = get_sso_settings(conn)
    issuer = (payload.issuer or stored.get("issuer") or "").strip().rstrip("/")
    if not issuer:
        return ok({"ok": False, "message": "请先填写统一登录服务地址"})
    try:
        discovery = sso.fetch_discovery(issuer)
    except sso.SsoError as exc:
        return ok({"ok": False, "message": exc.message, "code": exc.code})
    return ok(
        {
            "ok": True,
            "message": "连接正常",
            "issuer": str(discovery.get("issuer") or issuer),
            "authorization_endpoint": str(discovery.get("authorization_endpoint") or ""),
            "token_endpoint": str(discovery.get("token_endpoint") or ""),
            "jwks_uri": str(discovery.get("jwks_uri") or ""),
            "end_session_endpoint": str(discovery.get("end_session_endpoint") or ""),
            "scopes_supported": discovery.get("scopes_supported") or [],
        }
    )
