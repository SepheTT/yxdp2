"""Verify and store personal FileX credentials for the corresponding SaaS account."""
from __future__ import annotations

import os

import httpx

from app.core.config import get_settings
from app.core.database import execute, fetch_one
from app.llm.key_manager import EncryptionKeyMalformed, EncryptionKeyMissing, get_key_manager


class FilexBindingError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def _filex_base_url(origin: str | None) -> str:
    settings = get_settings()
    configured = settings.filex_api_base_url
    if not configured:
        # This URL receives a bearer credential. Only use explicitly trusted
        # SaaS origins, independently of the general CORS regex and Host.
        if not origin or origin not in settings.cors_allow_origins:
            raise FilexBindingError(503, "请将当前 SaaS 页面来源加入 CORS_ALLOW_ORIGINS")
        try:
            url = httpx.URL(origin)
        except httpx.InvalidURL:
            raise FilexBindingError(503, "当前 SaaS 页面来源格式无效") from None
        if url.scheme not in {"http", "https"} or not url.host or str(url).removesuffix("/") != origin:
            raise FilexBindingError(503, "当前 SaaS 页面来源格式无效")
        if url.userinfo or url.raw_path != b"/" or "?" in origin or "#" in origin:
            raise FilexBindingError(503, "当前 SaaS 页面来源格式无效")
        port = 5173 if os.getenv("APP_ENV", "").strip().lower() == "development" else 8134
        return str(url.copy_with(port=port)).removesuffix("/")

    try:
        url = httpx.URL(configured)
    except httpx.InvalidURL:
        raise FilexBindingError(503, "FileX 服务地址配置无效") from None
    if (
        url.scheme not in {"http", "https"}
        or not url.host
        or url.userinfo
        or "?" in configured
        or "#" in configured
    ):
        raise FilexBindingError(503, "请配置 FileX 服务地址")
    return str(url).rstrip("/")


def _request_filex(client: httpx.Client, url: str, token: str) -> dict:
    # FileX also accepts login sessions in Authorization: Bearer and reports
    # caller_kind=user for anonymous requests. The dedicated header lets the
    # protected /api/auth/me route authenticate only the API token supplied.
    try:
        response = client.get(url, headers={"X-Filex-Token": token})
        if response.status_code in {401, 403}:
            raise FilexBindingError(400, "FileX 令牌无效或缺少读取权限")
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError):
        raise FilexBindingError(502, "暂时无法验证 FileX 令牌") from None
    if not isinstance(data, dict):
        raise FilexBindingError(502, "FileX 返回的验证数据无效")
    return data


def verify_filex_personal_token(token: str, *, origin: str | None) -> int:
    base_url = _filex_base_url(origin)
    with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
        me = _request_filex(client, f"{base_url}/api/auth/me", token)
        user = me.get("user")
        actual_id = user.get("id") if isinstance(user, dict) else None
        client.cookies.clear()
        capabilities = _request_filex(client, f"{base_url}/api/files/capabilities", token)
        if capabilities.get("caller_kind") != "user":
            raise FilexBindingError(400, "请使用 FileX 个人令牌")
        if type(actual_id) is not int or not 0 < actual_id <= 2**63 - 1:
            raise FilexBindingError(502, "FileX 返回的账号信息无效")
        return actual_id


def get_filex_token(conn, user_id: str) -> str:
    binding = fetch_one(
        conn,
        "SELECT encrypted_token FROM user_filex_bindings WHERE user_id = %s",
        (user_id,),
    )
    if binding is None:
        raise FilexBindingError(404, "尚未开通办公文档管理")
    return get_key_manager().decrypt(binding["encrypted_token"])


def save_filex_binding(conn, user_id: str, token: str, *, origin: str | None) -> None:
    try:
        manager = get_key_manager()
    except (EncryptionKeyMalformed, EncryptionKeyMissing):
        raise FilexBindingError(503, "请配置持久化凭据加密密钥") from None
    if manager.temporary_key_data_volatile:
        raise FilexBindingError(503, "请配置持久化凭据加密密钥")
    filex_user_id = verify_filex_personal_token(token, origin=origin)
    with conn.transaction():
        binding = fetch_one(
            conn,
            """
            INSERT INTO user_filex_bindings (user_id, filex_user_id, encrypted_token)
            SELECT user_id, %s, %s FROM users WHERE user_id = %s
            ON CONFLICT (user_id) DO UPDATE
            SET filex_user_id = EXCLUDED.filex_user_id,
                filex_token_id = NULL,
                encrypted_token = EXCLUDED.encrypted_token
            RETURNING user_id
            """,
            (filex_user_id, manager.encrypt(token), user_id),
        )
        if binding is None:
            raise FilexBindingError(404, "用户不存在")


def clear_filex_binding(conn, user_id: str) -> None:
    with conn.transaction():
        execute(conn, "DELETE FROM user_filex_bindings WHERE user_id = %s", (user_id,))
