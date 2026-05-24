"""Platform branding settings.

Keeps the deployment-specific product name and login-page logo configurable
without introducing a broader theme system.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.core.storage import build_storage_key, get_storage, normalize_storage_key

SETTING_KEY_PLATFORM_BRANDING = "platform_branding"
DEFAULT_APP_SUBTITLE = "AI Skill Workspace"
MAX_LOGO_SIZE_BYTES = 5 * 1024 * 1024

_ALLOWED_LOGO_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)


def _detect_webp(payload: bytes) -> bool:
    return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"


def _detect_logo_type(payload: bytes) -> tuple[str, str] | None:
    for signature, content_type, suffix in _ALLOWED_LOGO_SIGNATURES:
        if payload.startswith(signature):
            return content_type, suffix
    if _detect_webp(payload):
        return "image/webp", ".webp"
    return None


def _read_setting(conn) -> dict[str, Any]:
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key = %s",
        (SETTING_KEY_PLATFORM_BRANDING,),
    )
    if not row or not row.get("setting_value_json"):
        return {}
    try:
        parsed = json.loads(str(row["setting_value_json"]))
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _write_setting(conn, value: dict[str, Any], *, updated_by: str) -> None:
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO system_settings (setting_key, setting_value_json, updated_at, updated_by)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (setting_key) DO UPDATE
        SET setting_value_json = EXCLUDED.setting_value_json,
            updated_at = EXCLUDED.updated_at,
            updated_by = EXCLUDED.updated_by
        """,
        (SETTING_KEY_PLATFORM_BRANDING, json.dumps(value, ensure_ascii=False), now, updated_by),
    )


def _text(value: object, *, default: str, max_len: int, allow_empty: bool = False) -> str:
    if value is None:
        return default
    normalized = str(value).strip()
    if not normalized and not allow_empty:
        return default
    return normalized[:max_len]


def _logo_key(value: object) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        key = normalize_storage_key(raw)
    except ValueError:
        return None
    return key if key.startswith("branding/") else None


def get_branding_config(conn) -> dict[str, Any]:
    raw = _read_setting(conn)
    settings = get_settings()
    return {
        "app_name": _text(raw.get("app_name"), default=settings.app_name or "MedAI OS", max_len=80),
        "app_subtitle": _text(
            raw.get("app_subtitle"),
            default=DEFAULT_APP_SUBTITLE,
            max_len=120,
            allow_empty=True,
        ),
        "login_logo_storage_key": _logo_key(raw.get("login_logo_storage_key")),
        "login_logo_content_type": _text(
            raw.get("login_logo_content_type"),
            default="",
            max_len=80,
            allow_empty=True,
        ) or None,
        "login_logo_original_name": _text(
            raw.get("login_logo_original_name"),
            default="",
            max_len=180,
            allow_empty=True,
        ) or None,
        "login_logo_updated_at": _text(
            raw.get("login_logo_updated_at"),
            default="",
            max_len=80,
            allow_empty=True,
        ) or None,
    }


def _public_logo_url(config: dict[str, Any]) -> str | None:
    key = config.get("login_logo_storage_key")
    if not key:
        return None
    try:
        if not get_storage().exists(str(key)):
            return None
    except Exception:
        return None
    api_prefix = get_settings().api_prefix.rstrip("/")
    version = str(config.get("login_logo_updated_at") or "").strip()
    suffix = f"?v={version}" if version else ""
    return f"{api_prefix}/branding/login-logo{suffix}"


def get_public_branding(conn) -> dict[str, Any]:
    config = get_branding_config(conn)
    return {
        "app_name": config["app_name"],
        "app_subtitle": config["app_subtitle"],
        "login_logo_url": _public_logo_url(config),
        "login_logo_updated_at": config.get("login_logo_updated_at"),
    }


def update_branding_text(
    conn,
    *,
    app_name: str | None = None,
    app_subtitle: str | None = None,
    updated_by: str,
) -> dict[str, Any]:
    current = get_branding_config(conn)
    if app_name is not None:
        normalized_name = app_name.strip()
        if not normalized_name:
            raise ValueError("app_name_required")
        current["app_name"] = normalized_name[:80]
    if app_subtitle is not None:
        current["app_subtitle"] = app_subtitle.strip()[:120]
    _write_setting(conn, current, updated_by=updated_by)
    return get_public_branding(conn)


def _read_logo_upload(upload: UploadFile) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = upload.file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_LOGO_SIZE_BYTES:
            raise ValueError("logo_too_large")
        chunks.append(chunk)
    payload = b"".join(chunks)
    if not payload:
        raise ValueError("logo_empty")
    return payload


def store_login_logo(conn, *, upload: UploadFile, updated_by: str) -> dict[str, Any]:
    payload = _read_logo_upload(upload)
    detected = _detect_logo_type(payload)
    if detected is None:
        raise ValueError("unsupported_logo_type")
    content_type, suffix = detected

    storage = get_storage()
    storage_key = build_storage_key("branding", f"login-logo-{uuid.uuid4().hex}{suffix}")
    storage.save(storage_key, payload)

    current = get_branding_config(conn)
    previous_key = current.get("login_logo_storage_key")
    current.update(
        {
            "login_logo_storage_key": storage_key,
            "login_logo_content_type": content_type,
            "login_logo_original_name": Path(upload.filename or f"login-logo{suffix}").name,
            "login_logo_updated_at": utc_now_iso(),
        }
    )
    try:
        _write_setting(conn, current, updated_by=updated_by)
    except Exception:
        try:
            storage.delete(storage_key)
        except Exception:
            pass
        raise

    if previous_key and previous_key != storage_key:
        try:
            storage.delete(str(previous_key))
        except Exception:
            pass
    return get_public_branding(conn)


def resolve_login_logo(conn) -> tuple[Path, str]:
    config = get_branding_config(conn)
    key = config.get("login_logo_storage_key")
    if not key:
        raise FileNotFoundError("login_logo_not_configured")
    storage = get_storage()
    if not storage.exists(str(key)):
        raise FileNotFoundError("login_logo_missing")
    return storage.local_path(str(key)), str(config.get("login_logo_content_type") or "application/octet-stream")
