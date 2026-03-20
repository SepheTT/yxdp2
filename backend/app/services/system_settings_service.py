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
    """Return the current default PDF parse strategy.

    Reads from system_settings table; falls back to env var if not set.
    """
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key = %s",
        ("kb_default_pdf_parse_strategy",),
    )
    if row and row.get("setting_value_json"):
        try:
            value = json.loads(row["setting_value_json"])
            if value in _VALID_PDF_STRATEGIES:
                return value
        except (json.JSONDecodeError, TypeError):
            pass

    return get_settings().pdf_parse_engine_default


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

    if strategy == "opendataloader":
        try:
            import opendataloader_pdf  # type: ignore[import-untyped]  # noqa: F401
        except ImportError:
            raise ValueError(
                "opendataloader-pdf is not installed. "
                "Install it (pip install opendataloader-pdf) and ensure Java 11+ is available before switching."
            )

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
    """Return PDF engine configuration summary for API responses."""
    s = get_settings()
    current = get_kb_default_pdf_parse_strategy(conn)

    available = ["legacy"]
    # Check if ODL runtime is actually importable
    try:
        import opendataloader_pdf  # type: ignore[import-untyped]  # noqa: F401
        available.append("opendataloader")
    except ImportError:
        pass
    if s.vlm_ocr_enabled:
        available.append("vlm_ocr")

    return {
        "default_engine": current,
        "available_engines": available,
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
    }
