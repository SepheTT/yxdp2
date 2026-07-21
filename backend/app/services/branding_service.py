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
DEFAULT_LOGIN_HERO_TITLE = "知识有据，\n行动有章。"
DEFAULT_LOGIN_HERO_DESCRIPTION = "把组织经验沉淀为可执行、可追溯的能力。"
DEFAULT_LOGIN_SUPPORT_LINE = "知识有据 · 过程可追 · 结果可审"
DEFAULT_LOGIN_FOOTER_NOTE = "院内账号登录 · 后续可接入医院 SSO"
MAX_LOGO_SIZE_BYTES = 5 * 1024 * 1024
BRAND_IMAGE_MODES = frozenset({"custom", "default", "hidden"})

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


def _image_mode(value: object, *, default: str) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in BRAND_IMAGE_MODES else default


def get_branding_config(conn) -> dict[str, Any]:
    raw = _read_setting(conn)
    settings = get_settings()
    institution_logo_key = _logo_key(raw.get("login_logo_storage_key"))
    product_logo_key = _logo_key(raw.get("product_logo_storage_key"))
    return {
        "institution_name": _text(
            raw.get("institution_name"),
            default="",
            max_len=120,
            allow_empty=True,
        ),
        "app_name": _text(raw.get("app_name"), default=settings.app_name or "MedAI OS", max_len=80),
        "app_subtitle": _text(
            raw.get("app_subtitle"),
            default=DEFAULT_APP_SUBTITLE,
            max_len=120,
            allow_empty=True,
        ),
        "login_hero_title": _text(
            raw.get("login_hero_title"),
            default=DEFAULT_LOGIN_HERO_TITLE,
            max_len=120,
            allow_empty=True,
        ),
        "login_hero_description": _text(
            raw.get("login_hero_description"),
            default=DEFAULT_LOGIN_HERO_DESCRIPTION,
            max_len=240,
            allow_empty=True,
        ),
        "login_support_line": _text(
            raw.get("login_support_line"),
            default=DEFAULT_LOGIN_SUPPORT_LINE,
            max_len=120,
            allow_empty=True,
        ),
        "login_footer_note": _text(
            raw.get("login_footer_note"),
            default=DEFAULT_LOGIN_FOOTER_NOTE,
            max_len=160,
            allow_empty=True,
        ),
        "institution_logo_mode": _image_mode(
            raw.get("institution_logo_mode"),
            default="custom" if institution_logo_key else "hidden",
        ),
        "login_logo_storage_key": institution_logo_key,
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
        "product_logo_mode": _image_mode(
            raw.get("product_logo_mode"),
            default="custom" if product_logo_key else "default",
        ),
        "product_logo_storage_key": product_logo_key,
        "product_logo_content_type": _text(
            raw.get("product_logo_content_type"),
            default="",
            max_len=80,
            allow_empty=True,
        ) or None,
        "product_logo_original_name": _text(
            raw.get("product_logo_original_name"),
            default="",
            max_len=180,
            allow_empty=True,
        ) or None,
        "product_logo_updated_at": _text(
            raw.get("product_logo_updated_at"),
            default="",
            max_len=80,
            allow_empty=True,
        ) or None,
    }


def _public_logo_url(
    config: dict[str, Any],
    *,
    storage_key_field: str,
    updated_at_field: str,
    route: str,
) -> str | None:
    key = config.get(storage_key_field)
    if not key:
        return None
    try:
        if not get_storage().exists(str(key)):
            return None
    except Exception:
        return None
    api_prefix = get_settings().api_prefix.rstrip("/")
    version = str(config.get(updated_at_field) or "").strip()
    suffix = f"?v={version}" if version else ""
    return f"{api_prefix}/branding/{route}{suffix}"


def get_public_branding(conn) -> dict[str, Any]:
    config = get_branding_config(conn)
    institution_logo_url = _public_logo_url(
        config,
        storage_key_field="login_logo_storage_key",
        updated_at_field="login_logo_updated_at",
        route="login-logo",
    )
    return {
        "institution_name": config["institution_name"],
        "app_name": config["app_name"],
        "app_subtitle": config["app_subtitle"],
        "login_hero_title": config["login_hero_title"],
        "login_hero_description": config["login_hero_description"],
        "login_support_line": config["login_support_line"],
        "login_footer_note": config["login_footer_note"],
        "institution_logo_mode": config["institution_logo_mode"],
        "institution_logo_url": institution_logo_url,
        # Compatibility alias for existing clients and stored deployments.
        "login_logo_url": institution_logo_url,
        "login_logo_updated_at": config.get("login_logo_updated_at"),
        "product_logo_mode": config["product_logo_mode"],
        "product_logo_url": _public_logo_url(
            config,
            storage_key_field="product_logo_storage_key",
            updated_at_field="product_logo_updated_at",
            route="product-logo",
        ),
        "product_logo_updated_at": config.get("product_logo_updated_at"),
    }


def update_branding_text(
    conn,
    *,
    institution_name: str | None = None,
    app_name: str | None = None,
    app_subtitle: str | None = None,
    login_hero_title: str | None = None,
    login_hero_description: str | None = None,
    login_support_line: str | None = None,
    login_footer_note: str | None = None,
    institution_logo_mode: str | None = None,
    product_logo_mode: str | None = None,
    updated_by: str,
) -> dict[str, Any]:
    current = get_branding_config(conn)
    if institution_name is not None:
        current["institution_name"] = institution_name.strip()[:120]
    if app_name is not None:
        normalized_name = app_name.strip()
        if not normalized_name:
            raise ValueError("app_name_required")
        current["app_name"] = normalized_name[:80]
    if app_subtitle is not None:
        current["app_subtitle"] = app_subtitle.strip()[:120]
    if login_hero_title is not None:
        current["login_hero_title"] = login_hero_title.strip()[:120]
    if login_hero_description is not None:
        current["login_hero_description"] = login_hero_description.strip()[:240]
    if login_support_line is not None:
        current["login_support_line"] = login_support_line.strip()[:120]
    if login_footer_note is not None:
        current["login_footer_note"] = login_footer_note.strip()[:160]
    if institution_logo_mode is not None:
        normalized_mode = institution_logo_mode.strip().lower()
        if normalized_mode not in BRAND_IMAGE_MODES:
            raise ValueError("invalid_institution_logo_mode")
        current["institution_logo_mode"] = normalized_mode
    if product_logo_mode is not None:
        normalized_mode = product_logo_mode.strip().lower()
        if normalized_mode not in BRAND_IMAGE_MODES:
            raise ValueError("invalid_product_logo_mode")
        current["product_logo_mode"] = normalized_mode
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


def _store_logo(
    conn,
    *,
    upload: UploadFile,
    updated_by: str,
    filename_prefix: str,
    storage_key_field: str,
    content_type_field: str,
    original_name_field: str,
    updated_at_field: str,
    mode_field: str,
) -> dict[str, Any]:
    payload = _read_logo_upload(upload)
    detected = _detect_logo_type(payload)
    if detected is None:
        raise ValueError("unsupported_logo_type")
    content_type, suffix = detected

    storage = get_storage()
    storage_key = build_storage_key("branding", f"{filename_prefix}-{uuid.uuid4().hex}{suffix}")
    storage.save(storage_key, payload)

    current = get_branding_config(conn)
    previous_key = current.get(storage_key_field)
    current.update(
        {
            storage_key_field: storage_key,
            content_type_field: content_type,
            original_name_field: Path(upload.filename or f"{filename_prefix}{suffix}").name,
            updated_at_field: utc_now_iso(),
            mode_field: "custom",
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


def store_login_logo(conn, *, upload: UploadFile, updated_by: str) -> dict[str, Any]:
    return _store_logo(
        conn,
        upload=upload,
        updated_by=updated_by,
        filename_prefix="login-logo",
        storage_key_field="login_logo_storage_key",
        content_type_field="login_logo_content_type",
        original_name_field="login_logo_original_name",
        updated_at_field="login_logo_updated_at",
        mode_field="institution_logo_mode",
    )


def store_product_logo(conn, *, upload: UploadFile, updated_by: str) -> dict[str, Any]:
    return _store_logo(
        conn,
        upload=upload,
        updated_by=updated_by,
        filename_prefix="product-logo",
        storage_key_field="product_logo_storage_key",
        content_type_field="product_logo_content_type",
        original_name_field="product_logo_original_name",
        updated_at_field="product_logo_updated_at",
        mode_field="product_logo_mode",
    )


def _resolve_logo(
    conn,
    *,
    storage_key_field: str,
    content_type_field: str,
    not_configured_error: str,
    missing_error: str,
) -> tuple[Path, str]:
    config = get_branding_config(conn)
    key = config.get(storage_key_field)
    if not key:
        raise FileNotFoundError(not_configured_error)
    storage = get_storage()
    if not storage.exists(str(key)):
        raise FileNotFoundError(missing_error)
    return storage.local_path(str(key)), str(config.get(content_type_field) or "application/octet-stream")


def resolve_login_logo(conn) -> tuple[Path, str]:
    return _resolve_logo(
        conn,
        storage_key_field="login_logo_storage_key",
        content_type_field="login_logo_content_type",
        not_configured_error="login_logo_not_configured",
        missing_error="login_logo_missing",
    )


def resolve_product_logo(conn) -> tuple[Path, str]:
    return _resolve_logo(
        conn,
        storage_key_field="product_logo_storage_key",
        content_type_field="product_logo_content_type",
        not_configured_error="product_logo_not_configured",
        missing_error="product_logo_missing",
    )
