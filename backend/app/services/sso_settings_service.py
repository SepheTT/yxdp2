"""LOCAL（非上游）—— 单点登录配置：**唯一真源在数据库**，全部由管理页面维护，零 env。

存储沿用项目既有做法（与 `reranker_settings_service` 同一套）：
- 一条 `system_settings` 记录（key = `sso_identity_v1`），JSON 存公开字段；
- `client_secret` 只以密文存在 `client_secret_cipher`（AES-GCM，走 `key_manager`），
  **永不回显**，页面上只能看到「已配置 / 未配置」；
- `version` 做乐观锁，写入前取 advisory lock，避免两个管理员同时保存互相覆盖；
- 本模块不读任何 `SSO_*` 环境变量 —— 配置项只存在于数据库。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.llm.key_manager import get_key_manager
from app.services.sso_local_schema import ensure_local_sso_schema

SETTING_KEY = "sso_identity_v1"
SCHEMA_VERSION = 1
JIT_ROLES = ("viewer", "member")
MAX_TEXT_LEN = 300

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SsoLoginConfig:
    """登录链路要用的解析结果（含明文密钥，仅进程内使用）。"""

    enabled: bool
    issuer: str
    client_id: str
    client_secret: str = field(repr=False, default="")
    jit_enabled: bool = True
    jit_default_role: str = "viewer"
    allow_local_admin: bool = True
    app_base_url: str = ""
    redirect_uri: str = ""
    post_logout_redirect_uri: str = ""
    config_unavailable: bool = False
    @property
    def scopes(self) -> str:
        # 决策（2026-10-02）：**不要科室**。科室是决定「能看什么」的属性，权威必须在本系统
        # 自己的组织架构（departments 字典 + 用户管理里人工分配），不接受统一登录侧传入：
        # 统一登录侧的值只在首次建号写一次、之后改了也不同步，且要求两边编码完全一致，
        # 不一致就静默看不见。因此授权请求恒定为必发身份字段，不再带 dept-code。
        return "openid sso-identity"

    @property
    def ready(self) -> bool:
        return bool(self.enabled and self.issuer and self.client_id and self.client_secret and self.redirect_uri)


def _normalize_url(value: object, *, field_name: str, required: bool) -> str:
    url = str(value or "").strip().rstrip("/")
    if not url:
        if required:
            raise ValueError(f"{field_name}不能为空")
        return ""
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"{field_name}需要以 http:// 或 https:// 开头")
    if len(url) > MAX_TEXT_LEN:
        raise ValueError(f"{field_name}过长")
    return url


def _normalize_text(value: object, *, field_name: str, max_len: int = MAX_TEXT_LEN) -> str:
    text = str(value or "").strip()
    if len(text) > max_len:
        raise ValueError(f"{field_name}过长")
    return text


def sso_redirect_uri(app_base_url: str) -> str:
    return f"{app_base_url.rstrip('/')}/auth/sso/callback" if app_base_url else ""


def sso_post_logout_redirect_uri(app_base_url: str) -> str:
    """登出后落点的**默认值**：本系统登录页。

    可被配置项 `post_logout_redirect_uri` 覆盖 —— 例如统一登录侧要求登出后回到
    他们的工作台首页（`http://sso.local.test:8180/`）。无论用哪个，都必须在上游
    登记过，否则 Keycloak 会以"回调未登记"拒绝。
    """
    return f"{app_base_url.rstrip('/')}/login" if app_base_url else ""


def resolve_post_logout_redirect_uri(value: dict[str, Any]) -> str:
    """优先用显式配置，没配就按对外地址推导。"""
    explicit = str(value.get("post_logout_redirect_uri") or "").strip()
    if explicit:
        return explicit
    return sso_post_logout_redirect_uri(str(value.get("app_base_url") or ""))


def sso_login_entry_url() -> str:
    """本系统的「开始统一登录」入口（前端登录页跳这里）。"""
    return f"{get_settings().api_prefix.rstrip('/')}/sso/start"


def _defaults() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "version": 0,
        "enabled": False,
        "app_base_url": "",
        "issuer": "",
        "client_id": "",
        "client_secret_cipher": "",
        "post_logout_redirect_uri": "",
        "jit_enabled": True,
        "jit_default_role": "viewer",
        "allow_local_admin": True,
    }


def _row(conn: Any) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        "SELECT setting_value_json, updated_at, updated_by FROM system_settings WHERE setting_key = %s",
        (SETTING_KEY,),
    )
    if not row:
        return None
    value = row["setting_value_json"]
    value = json.loads(value) if isinstance(value, str) else value
    if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("单点登录配置版本无效")
    merged = {**_defaults(), **value}
    merged["_updated_at"] = row.get("updated_at")
    merged["_updated_by"] = row.get("updated_by")
    return merged


def _missing_fields(value: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not value.get("app_base_url"):
        missing.append("app_base_url")
    if not value.get("issuer"):
        missing.append("issuer")
    if not value.get("client_id"):
        missing.append("client_id")
    if not value.get("client_secret_cipher"):
        missing.append("client_secret")
    return missing


def _public(value: dict[str, Any], *, source: str) -> dict[str, Any]:
    app_base_url = value.get("app_base_url", "")
    missing = _missing_fields(value)
    return {
        "enabled": bool(value.get("enabled")),
        "app_base_url": app_base_url,
        "issuer": value.get("issuer", ""),
        "client_id": value.get("client_id", ""),
        "client_secret_configured": bool(value.get("client_secret_cipher")),
        "jit_enabled": bool(value.get("jit_enabled", True)),
        "jit_default_role": value.get("jit_default_role", "viewer"),
        "allow_local_admin": bool(value.get("allow_local_admin", True)),
        "redirect_uri": sso_redirect_uri(app_base_url),
        "post_logout_redirect_uri": resolve_post_logout_redirect_uri(value),
        "missing_fields": missing,
        "ready": not missing,
        "version": int(value.get("version", 0)),
        "source": source,
        "updated_at": value.get("_updated_at"),
        "updated_by": value.get("_updated_by"),
    }


def get_sso_settings(conn: Any) -> dict[str, Any]:
    """管理页面用的视图（**不含密钥明文**）。"""
    row = _row(conn)
    if row is None:
        return _public(_defaults(), source="default")
    return _public(row, source="settings")


def update_sso_settings(
    conn: Any,
    *,
    enabled: bool,
    app_base_url: str,
    issuer: str,
    client_id: str,
    client_secret: str | None,
    post_logout_redirect_uri: str = "",
    jit_enabled: bool,
    jit_default_role: str,
    allow_local_admin: bool,
    version: int,
    updated_by: str,
) -> dict[str, Any]:
    """保存配置。`client_secret` 传空表示「不改动已保存的密钥」。"""
    execute(conn, "SELECT pg_advisory_xact_lock(hashtext(%s))", (SETTING_KEY,))
    row = _row(conn)
    current = row or _defaults()
    if version != int(current.get("version", 0)):
        raise ValueError("配置已被其他操作更新，请刷新后重试")

    normalized_base = _normalize_url(app_base_url, field_name="本系统对外访问地址", required=bool(enabled))
    normalized_issuer = _normalize_url(issuer, field_name="统一登录服务地址", required=bool(enabled))
    normalized_client_id = _normalize_text(client_id, field_name="客户端编号")
    # 登出后跳转地址：**保留末尾斜杠**。Keycloak 是逐字符比对登记值，
    # `http://sso.local.test:8180/` 与 `http://sso.local.test:8180` 不是同一个值。
    normalized_post_logout = str(post_logout_redirect_uri or "").strip()
    if normalized_post_logout:
        if not normalized_post_logout.startswith(("http://", "https://")):
            raise ValueError("登出后跳转地址需要以 http:// 或 https:// 开头")
        if len(normalized_post_logout) > MAX_TEXT_LEN:
            raise ValueError("登出后跳转地址过长")
    role = str(jit_default_role or "viewer").strip().lower()
    if role not in JIT_ROLES:
        raise ValueError("默认角色取值无效")

    if enabled:
        if not normalized_client_id:
            raise ValueError("客户端编号不能为空")
        if not normalized_base:
            raise ValueError("本系统对外访问地址不能为空（用于生成回调地址）")
        if not normalized_issuer:
            raise ValueError("统一登录服务地址不能为空")

    cipher = str(current.get("client_secret_cipher") or "")
    incoming = (client_secret or "").strip()
    if incoming:
        if len(incoming) > 512:
            raise ValueError("客户端密钥过长")
        cipher = get_key_manager().encrypt(incoming)
    if enabled and not cipher:
        raise ValueError("客户端密钥不能为空")

    value = {
        "schema_version": SCHEMA_VERSION,
        "version": int(current.get("version", 0)) + 1,
        "enabled": bool(enabled),
        "app_base_url": normalized_base,
        "issuer": normalized_issuer,
        "client_id": normalized_client_id,
        "client_secret_cipher": cipher,
        "post_logout_redirect_uri": normalized_post_logout,
        "jit_enabled": bool(jit_enabled),
        "jit_default_role": role,
        "allow_local_admin": bool(allow_local_admin),
    }
    execute(
        conn,
        """INSERT INTO system_settings (setting_key, setting_value_json, updated_at, updated_by)
           VALUES (%s, %s, %s, %s)
           ON CONFLICT (setting_key) DO UPDATE
           SET setting_value_json = EXCLUDED.setting_value_json,
               updated_at = EXCLUDED.updated_at,
               updated_by = EXCLUDED.updated_by""",
        (SETTING_KEY, json.dumps(value, ensure_ascii=False), utc_now_iso(), updated_by),
    )
    # 换环境（换 IP / 换域名）时，历史身份绑定的 provider 里存的还是**旧 issuer**。
    # 不迁移的话，所有人（含"事先登记的应急超管"）下次登录都会被判成新身份，
    # 被 JIT 建成影子账号 —— 2026-10-04 在医院服务器上实测踩到：超管进来后
    # 没落到本地 admin，而是多出一个 viewer 账号、管理中心消失。
    #
    # 绑定键**仍然保持完整 issuer**（安全要求：不同 IdP 的 sub 不允许互相顶替），
    # 这里只是把"旧地址 → 新地址"的迁移挂在**管理员显式保存新地址**这个动作上，
    # 以后换地址不用再人工改库。
    previous_issuer = str(current.get("issuer") or "").strip()
    if previous_issuer and normalized_issuer and previous_issuer != normalized_issuer:
        try:
            # 注意：这里是 psycopg3 的连接，嵌套 conn.transaction() = SAVEPOINT
            # （不是 SQLAlchemy 的 begin_nested —— 用错会被下面的 except 静默吞掉）。
            with conn.transaction():
                ensure_local_sso_schema(conn)
                pending = fetch_one(
                    conn,
                    "SELECT COUNT(*) AS cnt FROM sso_identities WHERE provider = %s",
                    (previous_issuer,),
                )
                execute(
                    conn,
                    "UPDATE sso_identities SET provider = %s WHERE provider = %s",
                    (normalized_issuer, previous_issuer),
                )
                logger.info(
                    "sso binding provider remapped %s -> %s (rows=%s)",
                    previous_issuer,
                    normalized_issuer,
                    int((pending or {}).get("cnt") or 0),
                )
        except Exception:
            # 迁移失败不能让配置保存失败（例如全新库还没建 sso_identities 表）；
            # 用 savepoint 包住，失败只回滚这一段。
            logger.exception("sso binding provider remap skipped")
    logger.info("sso settings updated by %s (enabled=%s)", updated_by, bool(enabled))
    return get_sso_settings(conn)


def _decrypt(cipher: str) -> str:
    if not cipher:
        return ""
    return get_key_manager().decrypt(cipher)


def resolve_sso_login_config(conn: Any) -> SsoLoginConfig:
    """登录链路用的解析结果。

    失效模式（2026-10-02 决策）：**不降级放行**。
      · 配置表读不出来 ⇒ 状态未知，按「统一登录可能开着」处理（enabled=True + config_unavailable）
        ⇒ 本地登录只剩管理员兜底，建号/重置口令一律拒绝（fail-closed）。
      · 密钥解不开 ⇒ 用配置里记录的开关值：开着就 fail-closed，本来就关着则行为不变。
      · 从来没有配置行（全新部署）⇒ 视为统一登录关闭，本地登录与本改动前完全一致。
    """
    try:
        row = _row(conn)
    except Exception:
        logger.warning("sso settings unreadable; failing closed (emergency admin fallback only)")
        return SsoLoginConfig(enabled=True, issuer="", client_id="", config_unavailable=True)
    if row is None:
        return SsoLoginConfig(enabled=False, issuer="", client_id="")
    try:
        secret = _decrypt(str(row.get("client_secret_cipher") or ""))
    except Exception:
        logger.warning("sso client secret cannot be decrypted by the active key")
        return SsoLoginConfig(enabled=bool(row.get("enabled")), issuer=str(row.get("issuer") or ""),
                              client_id=str(row.get("client_id") or ""), config_unavailable=True)
    app_base_url = str(row.get("app_base_url") or "")
    return SsoLoginConfig(
        enabled=bool(row.get("enabled")),
        issuer=str(row.get("issuer") or ""),
        client_id=str(row.get("client_id") or ""),
        client_secret=secret,
        jit_enabled=bool(row.get("jit_enabled", True)),
        jit_default_role=str(row.get("jit_default_role") or "viewer"),
        allow_local_admin=bool(row.get("allow_local_admin", True)),
        app_base_url=app_base_url,
        redirect_uri=sso_redirect_uri(app_base_url),
        post_logout_redirect_uri=resolve_post_logout_redirect_uri(row),
    )


_ROLE_NOT_CHECKED = object()  # 第一道闸：此时还没验证口令，也还不知道角色


def local_login_policy(config: SsoLoginConfig, role: object = _ROLE_NOT_CHECKED) -> tuple[bool, str]:
    """本地「用户名 + 密码」登录的准入判断（SSO 关闭时一律放行 = 保持原状）。

    用户口径（2026-10-01，选项①）：统一登录开启后，本地登录**只作为管理员应急通道**
    （break-glass），并且必须受控。调用分两道闸：
      · 第一道（还没验证身份）：不传 `role` → 只判配置。兜底关掉时连管理员也拒绝。
      · 第二道（口令已通过）：传入真实角色 → 只放行 `admin`，其余 403；
        角色为空（`None`/空串）一律按非管理员处理。
    返回 (是否放行, 拒绝原因)；原因会原样回给调用方（中文，给用户看）。
    """
    if not config.enabled:
        return True, ""
    if not config.allow_local_admin:
        return False, "统一登录已启用，本地登录已关闭；请使用统一登录，或联系信息中心"
    if role is _ROLE_NOT_CHECKED:
        return True, ""
    if str(role or "").strip() != "admin":
        return False, "统一登录已启用，本地登录仅限管理员应急使用；请使用统一登录"
    return True, ""


def public_sso_status(conn: Any) -> dict[str, Any]:
    """登录页用：是否开启、入口地址、以及为什么没生效。"""
    config = resolve_sso_login_config(conn)
    if not config.enabled:
        reason = "config_unavailable" if config.config_unavailable else "disabled"
        return {"enabled": False, "login_url": "", "reason": reason}
    if not config.ready:
        return {"enabled": False, "login_url": "", "reason": "incomplete"}
    return {
        "enabled": True,
        "login_url": sso_login_entry_url(),
        "post_logout_redirect_uri": config.post_logout_redirect_uri,
        "issuer": config.issuer,
        "reason": "",
    }
