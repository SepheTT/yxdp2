"""System-level settings service.

Manages runtime configuration stored in the system_settings table.
"""
from __future__ import annotations

import json
import logging

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)

_VALID_PDF_STRATEGIES = {"fast", "vlm_ocr", "force_vlm_ocr"}
_OCR_PDF_STRATEGIES = {"vlm_ocr", "force_vlm_ocr"}
_REMOVED_PDF_STRATEGIES = {"legacy", "opendataloader", "adaptive"}


def _normalize_pdf_strategy(raw: object, *, source: str) -> str | None:
    value = str(raw or "").strip().lower()
    if not value:
        return None
    if value in _REMOVED_PDF_STRATEGIES:
        logger.warning("%s PDF parse strategy '%s' has been removed; using configured default", source, value)
        return None
    if value in _VALID_PDF_STRATEGIES:
        return value
    logger.warning("%s PDF parse strategy '%s' is invalid", source, value)
    return None


def get_kb_default_pdf_parse_strategy(conn) -> str:
    """Return the current *effective* default PDF parse strategy.

    Reads from system_settings table; falls back to env var if not set.
    Then validates the engine is actually usable given current feature flags.
    Returns 'fast' for the selective OCR strategy if OCR/router is unavailable.
    ``force_vlm_ocr`` remains explicit so the parser can fail closed instead of
    silently using a text-layer fallback.
    """
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key = %s",
        ("kb_default_pdf_parse_strategy",),
    )
    raw = None
    if row and row.get("setting_value_json"):
        try:
            raw = json.loads(row["setting_value_json"])
        except (json.JSONDecodeError, TypeError):
            pass

    strategy = _normalize_pdf_strategy(raw, source="system_settings")
    if strategy is None:
        strategy = get_settings().pdf_parse_engine_default

    # Validate the engine is actually usable
    s = get_settings()
    if strategy == "vlm_ocr" and not s.vlm_ocr_enabled:
        return "fast"
    # Check router enabled: new flag overrides old when explicitly set
    from app.parsing.pdf_router import _is_router_enabled
    if strategy == "vlm_ocr" and not _is_router_enabled():
        return "fast"

    return strategy


def set_kb_default_pdf_parse_strategy(
    conn,
    *,
    strategy: str,
    updated_by: str,
) -> str:
    """Update the default PDF parse strategy.

    Args:
        strategy: Must be 'fast', 'vlm_ocr', or 'force_vlm_ocr'.
        updated_by: User ID making the change.

    Returns:
        The new strategy value.

    Raises:
        ValueError: If strategy is invalid or vlm_ocr is not enabled.
    """
    strategy = str(strategy or "").strip().lower()
    if strategy not in _VALID_PDF_STRATEGIES:
        raise ValueError(f"Invalid strategy: {strategy}. Must be one of {_VALID_PDF_STRATEGIES}")

    settings = get_settings()
    if strategy in _OCR_PDF_STRATEGIES and not settings.vlm_ocr_enabled:
        raise ValueError("VLM OCR is not enabled. Set VLM_OCR_ENABLED=true first.")
    if strategy == "force_vlm_ocr" and not settings.vlm_ocr_internal_token:
        raise ValueError("VLM OCR internal token is not configured. Set VLM_OCR_INTERNAL_TOKEN first.")
    if strategy in _OCR_PDF_STRATEGIES:
        from app.parsing.pdf_router import _is_router_enabled
        if not _is_router_enabled():
            raise ValueError("PDF engine router is disabled. Set PDF_ENGINE_ROUTER_ENABLED=true first.")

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
        ("kb_default_pdf_parse_strategy", json.dumps(strategy), now, updated_by),
    )

    logger.info(
        "PDF parse strategy changed to '%s' by %s",
        strategy,
        updated_by,
    )
    return strategy


# ─── Sandbox Package Management ──────────────────────────────────


def _read_setting(conn, key: str) -> dict | None:
    """Read a JSON setting from system_settings. Returns parsed dict or None."""
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key = %s",
        (key,),
    )
    if not row or not row.get("setting_value_json"):
        return None
    try:
        return json.loads(row["setting_value_json"])
    except (json.JSONDecodeError, TypeError):
        return None


def _write_setting(conn, key: str, value, *, updated_by: str = "system") -> None:
    """Upsert a JSON setting into system_settings."""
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
        (key, json.dumps(value, ensure_ascii=False), now, updated_by),
    )


def get_sandbox_desired_packages(conn) -> dict | None:
    """Read desired sandbox packages. Returns {python, npm, manifest_hash} or None."""
    return _read_setting(conn, "sandbox_desired_packages")


def set_sandbox_desired_packages(
    conn,
    *,
    python_packages: list[str],
    npm_packages: list[str],
    updated_by: str,
) -> dict:
    """Update desired sandbox packages. Returns the new desired dict."""
    from app.services.sandbox_package_metadata import (
        build_manifest_hash,
        deduplicate_python_packages,
        deduplicate_npm_packages,
    )
    py = deduplicate_python_packages(python_packages)
    npm = deduplicate_npm_packages(npm_packages)
    desired = {
        "python": py,
        "npm": npm,
        "manifest_hash": build_manifest_hash(py, npm),
    }
    _write_setting(conn, "sandbox_desired_packages", desired, updated_by=updated_by)
    logger.info("Sandbox desired packages updated by %s: %d python, %d npm",
                updated_by, len(py), len(npm))
    return desired


def get_sandbox_active_manifest(conn) -> dict | None:
    """Read active sandbox manifest. Returns {python, npm, manifest_hash, image_tag, ...} or None."""
    return _read_setting(conn, "sandbox_active_manifest")


def set_sandbox_active_manifest(
    conn,
    *,
    python_packages: list[str],
    npm_packages: list[str],
    image_tag: str,
    image_digest: str,
    build_id: str,
    updated_by: str = "system",
) -> dict:
    """Update active sandbox manifest after a successful build or rollback."""
    from app.services.sandbox_package_metadata import build_manifest_hash
    manifest = {
        "python": python_packages,
        "npm": npm_packages,
        "manifest_hash": build_manifest_hash(python_packages, npm_packages),
        "image_tag": image_tag,
        "image_digest": image_digest,
        "build_id": build_id,
        "activated_at": utc_now_iso(),
    }
    _write_setting(conn, "sandbox_active_manifest", manifest, updated_by=updated_by)
    logger.info("Sandbox active manifest updated: build_id=%s, digest=%s",
                build_id, image_digest[:20])
    return manifest


def is_sandbox_bootstrap_required(conn) -> bool:
    """Check if active_manifest has never been set (first-time setup needed)."""
    return get_sandbox_active_manifest(conn) is None


def is_sandbox_packages_dirty(conn) -> bool:
    """Check if desired packages differ from active manifest."""
    desired = get_sandbox_desired_packages(conn)
    active = get_sandbox_active_manifest(conn)
    if not desired or not active:
        return True
    return desired.get("manifest_hash") != active.get("manifest_hash")


def get_sandbox_packages_for_runtime(conn) -> dict:
    """Get packages for LLM instructions / scanner.

    Reads active_manifest. Falls back to static defaults during bootstrap.
    """
    from app.services.sandbox_package_metadata import (
        DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES,
    )
    active = get_sandbox_active_manifest(conn)
    if active:
        return {"python": active["python"], "npm": active["npm"]}
    return {"python": DEFAULT_PYTHON_PACKAGES, "npm": DEFAULT_NPM_PACKAGES}


# ─── PDF Engine ──────────────────────────────────────────────────


def get_pdf_engine_info(conn) -> dict:
    """Return PDF engine configuration summary for API responses.

    NOTE: ``vlm_ocr`` may be listed even when not enabled so the frontend can
    render a disabled option with a clear configuration hint.
    """
    s = get_settings()
    current = get_kb_default_pdf_parse_strategy(conn)

    return {
        "default_engine": current,
        "available_engines": ["fast", "vlm_ocr", "force_vlm_ocr"],
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
        "vlm_ocr_internal_token_configured": bool(s.vlm_ocr_internal_token),
    }


# ─── LLM Model ──────────────────────────────────────────────────

_SETTING_KEY_DEFAULT_MODEL = "default_llm_model"


def get_effective_llm_model(conn) -> str:
    """Return the effective default LLM model name.

    Priority: system_settings > env LLM_MODEL_NAME.
    """
    try:
        row = fetch_one(
            conn,
            """
            SELECT m.model_name
            FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE m.is_default_chat = true
              AND m.status = 'enabled'
              AND p.status = 'enabled'
            LIMIT 1
            """,
        )
        if row and row.get("model_name"):
            return str(row["model_name"])
    except Exception:
        pass
    raw = _read_setting(conn, _SETTING_KEY_DEFAULT_MODEL)
    if raw and isinstance(raw, str):
        s = get_settings()
        allowed = [m.strip() for m in s.chat_available_models.split(",") if m.strip()]
        if not allowed or raw in allowed:
            return raw
    return get_settings().llm_model_name


def set_default_llm_model(conn, *, model_name: str, updated_by: str) -> str:
    """Update the global default LLM model.

    Validates against CHAT_AVAILABLE_MODELS whitelist.
    """
    s = get_settings()
    try:
        row = fetch_one(
            conn,
            """
            SELECT m.model_id
            FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE m.model_name = %s
              AND m.status = 'enabled'
              AND p.status = 'enabled'
            ORDER BY m.is_bootstrap DESC, m.sort_order ASC
            LIMIT 1
            """,
            (model_name,),
        )
        if row:
            from app.services.llm_registry_service import promote_default_model

            promote_default_model(conn, str(row["model_id"]))
            logger.info("Default LLM model changed through registry to '%s' by %s", model_name, updated_by)
            return model_name
    except Exception:
        logger.exception("Registry default model update failed; falling back to legacy setting")
    allowed = [m.strip() for m in s.chat_available_models.split(",") if m.strip()]
    if allowed and model_name not in allowed:
        raise ValueError(
            f"不支持的模型: {model_name}。可选: {', '.join(allowed)}"
        )
    _write_setting(conn, _SETTING_KEY_DEFAULT_MODEL, model_name, updated_by=updated_by)
    logger.info("Default LLM model changed to '%s' by %s", model_name, updated_by)
    return model_name


def get_llm_model_info(conn) -> dict:
    """Return LLM model configuration summary for API responses."""
    s = get_settings()
    registry_rows = []
    try:
        registry_rows = fetch_all(
            conn,
            """
            SELECT DISTINCT m.model_name
            FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE m.status = 'enabled' AND p.status = 'enabled'
            ORDER BY m.model_name
            """,
        )
    except Exception:
        registry_rows = []
    available = [str(row["model_name"]) for row in registry_rows if row.get("model_name")]
    if not available:
        available = [m.strip() for m in s.chat_available_models.split(",") if m.strip()]
    current = get_effective_llm_model(conn)
    return {
        "current_model": current,
        "available_models": available,
        "env_default": s.llm_model_name,
        "model_registry_enabled": s.model_registry_enabled,
    }
