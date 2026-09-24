"""Administrator-owned reranker configuration shared by API and workers."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.llm.key_manager import get_key_manager
from app.retrieval.remote_reranker import RemoteReranker

SETTING_KEY = "retrieval_reranker_v1"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RerankerConfig:
    reranker_enabled: bool
    reranker_backend: str
    reranker_model_name: str
    reranker_use_fp16: bool
    reranker_api_base: str
    reranker_request_timeout_seconds: float
    reranker_api_key: str = field(repr=False)
    config_version: int = 0
    config_unavailable: bool = False


def _row(conn):
    row = fetch_one(conn, "SELECT setting_value_json FROM system_settings WHERE setting_key = %s", (SETTING_KEY,))
    if not row:
        return None
    value = row["setting_value_json"]
    value = json.loads(value) if isinstance(value, str) else value
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError("重排配置版本无效")
    if value.get("backend") not in {"local", "remote"} or type(value.get("version")) is not int or value["version"] < 1:
        raise ValueError("重排配置无效")
    if not all(isinstance(value.get(k), str) for k in ("api_base", "model_name", "api_key_cipher")):
        raise ValueError("重排配置字段无效")
    if not isinstance(value.get("timeout_seconds"), (float, int)) or not 0.1 <= value["timeout_seconds"] <= 120:
        raise ValueError("重排配置超时无效")
    return value


def _defaults():
    env = get_settings()
    return {
        "backend": getattr(env, "reranker_backend", "local"),
        "api_base": getattr(env, "reranker_api_base", ""),
        "model_name": env.reranker_model_name if getattr(env, "reranker_backend", "local") == "remote" else "bge-reranker-v2-m3",
        "timeout_seconds": getattr(env, "reranker_request_timeout_seconds", 15.0),
        "version": 0,
    }


def _public(row):
    env = get_settings()
    value = row or _defaults()
    # Key values and ciphertext are never returned, even to administrators.
    return {**{k: value[k] for k in ("backend", "api_base", "model_name", "timeout_seconds", "version")},
            "enabled": env.reranker_enabled,
            "local_model_name": env.reranker_model_name if getattr(env, "reranker_backend", "local") == "local" else "部署环境未配置本地模型",
            "key_configured": bool(value.get("api_key_cipher")) if row else bool(getattr(env, "reranker_api_key", "")),
            "source": "settings" if row else "environment"}


def get_reranker_settings(conn):
    return _public(_row(conn))


def update_reranker_settings(conn, *, backend, api_base, model_name, timeout_seconds, api_key, version, updated_by):
    execute(conn, "SELECT pg_advisory_xact_lock(hashtext(%s))", (SETTING_KEY,))
    old_row = _row(conn)
    old = old_row or _defaults()
    if version != old["version"]:
        raise ValueError("配置已被其他操作更新，请刷新后重试")
    if backend not in {"local", "remote"}:
        raise ValueError("请选择本地模型或远程接口")
    api_base, model_name = api_base.strip().rstrip("/"), model_name.strip()
    if not 0.1 <= timeout_seconds <= 120:
        raise ValueError("接口超时需在 0.1 至 120 秒之间")
    cipher = old.get("api_key_cipher", "")
    incoming = (api_key or "").strip()
    env_key = getattr(get_settings(), "reranker_api_key", "") if not old_row else ""
    if api_base != old.get("api_base") and (cipher or env_key) and not incoming:
        raise ValueError("更换接口地址时请重新填写密钥")
    if incoming or env_key:
        cipher = get_key_manager().encrypt(incoming or env_key)
    if backend == "remote":
        # Validation only. Saving configuration never sends a model request.
        RemoteReranker(api_base=api_base, api_key="configured" if cipher else "", model=model_name, timeout_seconds=timeout_seconds)
    elif getattr(get_settings(), "reranker_backend", "local") == "remote":
        raise ValueError("部署环境尚未配置本地模型路径，请先由管理员配置本地模型")
    value = dict(schema_version=1, version=version + 1, backend=backend, api_base=api_base,
                 model_name=model_name, timeout_seconds=timeout_seconds, api_key_cipher=cipher)
    execute(conn, """INSERT INTO system_settings (setting_key, setting_value_json, updated_at, updated_by)
        VALUES (%s, %s, %s, %s) ON CONFLICT (setting_key) DO UPDATE
        SET setting_value_json=EXCLUDED.setting_value_json, updated_at=EXCLUDED.updated_at, updated_by=EXCLUDED.updated_by""",
        (SETTING_KEY, json.dumps(value), utc_now_iso(), updated_by))
    return _public(value)


def _resolve(conn, env):
    row = _row(conn)
    backend = row["backend"] if row else getattr(env, "reranker_backend", "local")
    key = (get_key_manager().decrypt(row["api_key_cipher"]) if row and row.get("api_key_cipher") else "") if backend == "remote" and row else getattr(env, "reranker_api_key", "")
    return RerankerConfig(
        reranker_enabled=env.reranker_enabled,
        reranker_backend=backend,
        reranker_model_name=row["model_name"] if row and backend == "remote" else env.reranker_model_name,
        reranker_use_fp16=env.reranker_use_fp16,
        reranker_api_base=row["api_base"] if row else getattr(env, "reranker_api_base", ""),
        reranker_api_key=key if backend == "remote" else "",
        reranker_request_timeout_seconds=row["timeout_seconds"] if row else getattr(env, "reranker_request_timeout_seconds", 15.0),
        config_version=row["version"] if row else 0,
    )


def resolve_reranker_settings(conn=None):
    env = get_settings()
    try:
        if conn is not None:
            return _resolve(conn, env)
        with get_conn() as managed:
            return _resolve(managed, env)
    except Exception:
        # Never fall back to an old external destination after a read/decrypt failure.
        logger.warning("Reranker configuration unavailable; using retrieval fallback")
        return RerankerConfig(False, "local", env.reranker_model_name, env.reranker_use_fp16,
                              "", 15.0, "", config_unavailable=True)
