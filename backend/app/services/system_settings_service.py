"""System-level settings service.

Manages runtime configuration stored in the system_settings table.
"""
from __future__ import annotations

import json
import logging

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)

_VALID_PDF_STRATEGIES = {"legacy", "opendataloader", "vlm_ocr"}


def get_kb_default_pdf_parse_strategy(conn) -> str:
    """Return the current *effective* default PDF parse strategy.

    Reads from system_settings table; falls back to env var if not set.
    Then validates the engine is actually usable given current feature flags.
    Returns 'legacy' if the configured engine is disabled.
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

    strategy = raw if raw in _VALID_PDF_STRATEGIES else get_settings().pdf_parse_engine_default

    # Validate the engine is actually usable
    s = get_settings()
    if strategy == "vlm_ocr" and not s.vlm_ocr_enabled:
        return "legacy"
    # Check router enabled: new flag overrides old when explicitly set
    from app.parsing.pdf_router import _is_router_enabled
    if strategy in ("opendataloader", "vlm_ocr") and not _is_router_enabled():
        return "legacy"

    return strategy


def set_kb_default_pdf_parse_strategy(
    conn,
    *,
    strategy: str,
    updated_by: str,
) -> str:
    """Update the default PDF parse strategy.

    Args:
        strategy: Must be 'opendataloader' or 'vlm_ocr'.
        updated_by: User ID making the change.

    Returns:
        The new strategy value.

    Raises:
        ValueError: If strategy is invalid or vlm_ocr is not enabled.
    """
    if strategy not in _VALID_PDF_STRATEGIES:
        raise ValueError(f"Invalid strategy: {strategy}. Must be one of {_VALID_PDF_STRATEGIES}")

    if strategy == "vlm_ocr" and not get_settings().vlm_ocr_enabled:
        raise ValueError("VLM OCR is not enabled. Set VLM_OCR_ENABLED=true first.")

    # No import check for opendataloader — parsing runs in kb-worker (Dockerfile.worker),
    # not in the API container (Dockerfile). The API just stores the setting.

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


def get_pdf_engine_info(conn) -> dict:
    """Return PDF engine configuration summary for API responses.

    NOTE: available_engines is from KB perspective — KB parsing runs in
    kb-worker (has Java/ODL). For review (runs in API container),
    opendataloader degrades to legacy at runtime.
    """
    s = get_settings()
    current = get_kb_default_pdf_parse_strategy(conn)

    # KB perspective: all engines listed; review may degrade ODL to legacy at runtime
    available = ["legacy", "opendataloader"]
    if s.vlm_ocr_enabled:
        available.append("vlm_ocr")

    return {
        "default_engine": current,
        "available_engines": available,
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
    }
