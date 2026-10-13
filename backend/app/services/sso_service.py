"""LOCAL（非上游）—— 统一登录（OIDC 授权码 + PKCE）客户端实现。

只用项目**已有**依赖：`httpx`（探端点）、`PyJWT` + `cryptography`（RS256 验签）、
`bcrypt`（影子用户口令占位）。不引入任何新依赖，也不读任何 SSO 环境变量。

安全要点（都按统一登录对接文档 §2/§4/§11 的口径）：
- PKCE 强制 S256；`code_verifier` 只存在于签名 cookie 里，不下发到浏览器脚本之外；
- `state` 一次性、与签名 cookie 绑定（回调时逐字比对），防登录 CSRF；
- `id_token` 必须验签（JWKS + kid）+ 校验 `iss`/`aud`/`exp`；传了 `nonce` 就比对；
- 绝不下发/采信角色与权限 —— 本地角色只由 `jit_default_role` 决定。
"""
from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
import uuid
from typing import Any

import httpx
import jwt
from psycopg.errors import UniqueViolation

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.services.auth_service import get_user_by_id, get_user_by_username, hash_password
from app.services.sso_local_schema import ensure_local_sso_schema

logger = logging.getLogger(__name__)

DISCOVERY_TTL_SECONDS = 300
HTTP_TIMEOUT_SECONDS = 8.0
FLOW_PURPOSE = "sso_flow"
FLOW_TTL_SECONDS = 600

_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_jwks_cache: dict[str, tuple[float, jwt.PyJWKClient]] = {}


class SsoError(Exception):
    """统一登录链路的稳定失败：`code` 给日志/页面，`message` 给人看。"""

    def __init__(self, code: str, message: str = "", http_status: int = 400) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.http_status = http_status


# ── PKCE / 随机串 ───────────────────────────────────────────────────


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def make_pkce() -> tuple[str, str]:
    """返回 (code_verifier, code_challenge)。"""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def new_state() -> str:
    return _b64url(secrets.token_bytes(16))


def new_nonce() -> str:
    return _b64url(secrets.token_bytes(16))


# ── discovery / JWKS ───────────────────────────────────────────────


def fetch_discovery(issuer: str) -> dict[str, Any]:
    issuer = issuer.rstrip("/")
    cached = _discovery_cache.get(issuer)
    now = time.time()
    if cached and now - cached[0] < DISCOVERY_TTL_SECONDS:
        return cached[1]
    url = f"{issuer}/.well-known/openid-configuration"
    try:
        response = httpx.get(url, timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=True)
    except Exception as exc:  # 网络不可达 / DNS / 超时
        raise SsoError("issuer_unreachable", f"无法访问统一登录服务地址：{exc}", 502) from exc
    if response.status_code != 200:
        raise SsoError("issuer_unreachable", f"统一登录服务地址返回 HTTP {response.status_code}", 502)
    try:
        document = response.json()
    except Exception as exc:
        raise SsoError("issuer_invalid", "统一登录服务地址返回的不是 discovery 文档", 502) from exc
    if not isinstance(document, dict) or not document.get("authorization_endpoint") or not document.get("token_endpoint"):
        raise SsoError("issuer_invalid", "discovery 文档缺少必需端点", 502)
    advertised = str(document.get("issuer") or "").rstrip("/")
    if advertised and advertised != issuer:
        # 地址配错时后面所有校验都会失败，这里就明确报出来。
        raise SsoError("issuer_mismatch", f"discovery 里的 issuer（{advertised}）与填写的地址不一致", 502)
    _discovery_cache[issuer] = (now, document)
    return document


def _jwks_client(jwks_uri: str) -> jwt.PyJWKClient:
    cached = _jwks_cache.get(jwks_uri)
    now = time.time()
    if cached and now - cached[0] < DISCOVERY_TTL_SECONDS:
        return cached[1]
    client = jwt.PyJWKClient(jwks_uri, cache_keys=True, lifespan=DISCOVERY_TTL_SECONDS)
    _jwks_cache[jwks_uri] = (now, client)
    return client


def clear_caches() -> None:
    _discovery_cache.clear()
    _jwks_cache.clear()


# ── 授权请求 / 换票 / 验票 ──────────────────────────────────────────


def build_authorize_url(
    *,
    discovery: dict[str, Any],
    client_id: str,
    redirect_uri: str,
    scopes: str,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    params = httpx.QueryParams(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{discovery['authorization_endpoint']}?{params}"


def exchange_code(
    *,
    discovery: dict[str, Any],
    client_id: str,
    client_secret: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
) -> dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    try:
        response = httpx.post(
            discovery["token_endpoint"],
            data=data,
            auth=(client_id, client_secret),
            timeout=HTTP_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        raise SsoError("token_endpoint_unreachable", f"换取令牌失败：{exc}", 502) from exc
    if response.status_code == 401:
        raise SsoError("invalid_client", "统一登录拒绝了本系统的客户端凭证，请核对客户端编号与密钥", 502)
    if response.status_code != 200:
        detail = ""
        try:
            payload = response.json()
            detail = str(payload.get("error_description") or payload.get("error") or "")
        except Exception:
            detail = response.text[:200]
        raise SsoError("invalid_grant", f"换取令牌失败（HTTP {response.status_code}）：{detail}", 400)
    payload = response.json()
    if not payload.get("id_token"):
        raise SsoError("invalid_grant", "统一登录没有返回 id_token", 502)
    return payload


def verify_id_token(
    *,
    discovery: dict[str, Any],
    id_token: str,
    issuer: str,
    client_id: str,
    nonce: str | None = None,
) -> dict[str, Any]:
    jwks_uri = str(discovery.get("jwks_uri") or "")
    if not jwks_uri:
        raise SsoError("issuer_invalid", "discovery 文档缺少 jwks_uri", 502)
    try:
        signing_key = _jwks_client(jwks_uri).get_signing_key_from_jwt(id_token).key
    except Exception as exc:
        raise SsoError("jwks_unavailable", f"取统一登录公钥失败：{exc}", 502) from exc
    try:
        claims = jwt.decode(
            id_token,
            signing_key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=issuer.rstrip("/"),
            options={"require": ["exp", "iat", "iss", "aud"]},
        )
    except jwt.PyJWTError as exc:
        raise SsoError("invalid_id_token", f"id_token 校验失败：{exc}", 401) from exc
    if nonce is not None and claims.get("nonce") != nonce:
        raise SsoError("nonce_mismatch", "id_token 的 nonce 与本系统发出的不一致", 401)
    if not claims.get("sub"):
        raise SsoError("identity_incomplete", "id_token 里没有 sub", 400)
    return claims


# ── 流程 cookie（签名，不需 Redis；Host 级作用域，端口无关） ────────


def encode_flow(state: str, verifier: str, nonce: str, next_path: str) -> str:
    settings = get_settings()
    if not settings.jwt_secret:
        raise SsoError("misconfigured", "JWT_SECRET 未配置，无法开始统一登录", 503)
    now = int(time.time())
    payload = {
        "purpose": FLOW_PURPOSE,
        "state": state,
        "verifier": verifier,
        "nonce": nonce,
        "next": next_path,
        "iat": now,
        "exp": now + FLOW_TTL_SECONDS,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_flow(token: str) -> dict[str, Any]:
    settings = get_settings()
    if not settings.jwt_secret:
        raise SsoError("misconfigured", "JWT_SECRET 未配置", 503)
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise SsoError("flow_expired", f"登录流程已过期，请重新登录：{exc}", 401) from exc
    if payload.get("purpose") != FLOW_PURPOSE:
        raise SsoError("flow_invalid", "登录流程凭证无效", 401)
    return payload


def safe_next_path(value: object, *, default: str = "/") -> str:
    """只允许站内路径，避免被拿来做开放重定向。"""
    path = str(value or "").strip()
    if not path.startswith("/") or path.startswith("//") or "\\" in path:
        return default
    if len(path) > 500:
        return default
    return path


# ── 身份落地：绑定 / JIT ───────────────────────────────────────────


def _touch_login(conn: Any, *, provider: str, subject: str, id_token: str | None = None) -> None:
    if id_token:
        execute(
            conn,
            """UPDATE sso_identities SET last_login_at = %s, last_id_token = %s
               WHERE provider = %s AND subject = %s""",
            (utc_now_iso(), id_token, provider, subject),
        )
        return
    execute(
        conn,
        "UPDATE sso_identities SET last_login_at = %s WHERE provider = %s AND subject = %s",
        (utc_now_iso(), provider, subject),
    )


def id_token_hint_for(conn: Any, *, provider: str, user_id: str) -> str | None:
    """该本地账号最近一次登录的 `id_token`，登出时作为 `id_token_hint` 回给统一登录。

    只用于登出（对接文档 §6）：不带它 Keycloak 会弹「您确定要注销吗？」确认页、
    SSO 会话不结束，用户点退出后又被免密送回来。
    """
    ensure_local_sso_schema(conn)
    row = fetch_one(
        conn,
        """SELECT last_id_token FROM sso_identities
           WHERE provider = %s AND user_id = %s AND last_id_token IS NOT NULL
           ORDER BY last_login_at DESC NULLS LAST LIMIT 1""",
        (provider, user_id),
    )
    token = str((row or {}).get("last_id_token") or "").strip()
    return token or None


def _binding(conn: Any, *, provider: str, subject: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        "SELECT user_id FROM sso_identities WHERE provider = %s AND subject = %s",
        (provider, subject),
    )


def _free_username(conn: Any, base: str) -> str:
    """登录账号已被占用时，给新影子账号找一个没被占用的后缀名。"""
    for n in range(2, 21):
        candidate = f"{base}-{n}"
        if not get_user_by_username(conn, candidate):
            return candidate
    return f"{base}-{uuid.uuid4().hex[:6]}"


def authenticate_identity(
    conn: Any,
    *,
    provider: str,
    claims: dict[str, Any],
    jit_enabled: bool,
    jit_default_role: str,
    id_token: str | None = None,
) -> dict[str, Any]:
    """把统一登录身份映射成本系统用户行。

    口径（2026-10-02，与对接文档 §11.2 一致）：
    - **`sub` 是唯一身份键**：先按 `(provider, sub)` 查绑定，命中即复用该本地账号；
    - 没命中 ⇒ 建影子账号。账号名优先用**统一登录的登录账号**；
      **登录账号已被占用就加后缀新建（`test001` → `test001-2`），绝不覆盖旧记录**——
      登录账号可能被回收复用，覆盖等于让新人继承旧人的历史数据、权限与审计。
    - 未绑定且 `jit_enabled=false` 时仍然拒绝（不自动建号）。
    - **科室不从这里来**：科室决定「能看什么」，权威在本系统自己的组织架构，
      影子用户建号时 `department` 留空，由管理员在用户管理里分配。
    - 只按 sub 与登录账号认人，**不采信任何角色/权限 claim**。
    - 应急超管的固定 `sub` 属于**事先登记**（见对接文档 §11.2）：登记过就走第一条路径，
      不会被这里建成普通影子账号。
    """
    ensure_local_sso_schema(conn)
    subject = str(claims.get("sub") or "")
    bound = _binding(conn, provider=provider, subject=subject)
    if bound:
        user = get_user_by_id(conn, str(bound["user_id"]))
        if not user:
            raise SsoError("identity_orphaned", "该统一登录身份绑定的本地账号已不存在，请联系信息中心", 409)
        if not user.get("is_active"):
            raise SsoError("account_disabled", "该账号在本系统中已被停用", 403)
        _touch_login(conn, provider=provider, subject=subject, id_token=id_token)
        return user

    if not jit_enabled:
        raise SsoError("not_provisioned", "本系统未开放自动建号，请联系信息中心开通账号", 403)

    login_account = str(claims.get("preferred_username") or "").strip()
    display_name = str(claims.get("name") or "").strip() or login_account or subject
    department = None
    now = utc_now_iso()

    # 影子账号名：优先用统一登录的登录账号；被占用则加后缀新建（**不覆盖旧记录**）。
    # 依据对接文档 §11.2「登录账号重复了怎么办」：登录账号可能被回收复用，
    # 一旦按登录账号去覆盖旧记录的绑定，等于让新人继承旧人的历史数据、权限与审计。
    username = login_account or subject
    taken = get_user_by_username(conn, username) if login_account else None
    if taken:
        suffixed = _free_username(conn, username)
        logger.warning(
            "sso_login_account_taken provider=%s subject=%s login_account=%s existing_user=%s"
            " new_username=%s",
            provider, subject, username, taken.get("user_id"), suffixed,
        )
        username = suffixed

    user_id = str(uuid.uuid4())
    role = jit_default_role if jit_default_role in {"viewer", "member"} else "viewer"
    # 影子用户的口令是一个随机生成的 bcrypt 哈希，谁都拿不到明文：
    # 既满足 users.password_hash NOT NULL，又让本地密码登录对它永远失败。
    shadow_hash = hash_password(secrets.token_urlsafe(32))
    try:
        with conn.transaction():
            execute(
                conn,
                """INSERT INTO users(user_id, username, display_name, email,
                   password_hash, role, access_profile, department, is_active, created_at, updated_at)
                   VALUES (%s, %s, %s, NULL, %s, %s, 'standard', %s, true, %s, %s)""",
                (user_id, username, display_name, shadow_hash, role, department, now, now),
            )
            execute(
                conn,
                """INSERT INTO sso_identities(provider, subject, user_id, created_at, last_login_at, last_id_token)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (provider, subject, user_id, now, now, id_token),
            )
    except UniqueViolation:
        # 并发首次登录：另一个请求先建成功了，回读它的绑定。
        bound = _binding(conn, provider=provider, subject=subject)
        if bound:
            user = get_user_by_id(conn, str(bound["user_id"]))
            if user:
                _touch_login(conn, provider=provider, subject=subject, id_token=id_token)
                return user
        raise SsoError("identity_conflict", "账号创建冲突，请重试", 409) from None

    logger.info(
        "sso_shadow_user_created provider=%s subject=%s username=%s role=%s",
        provider, subject, username, role,
    )
    user = get_user_by_id(conn, user_id)
    if not user:
        raise SsoError("identity_conflict", "账号创建后读取失败，请重试", 500)
    return user
