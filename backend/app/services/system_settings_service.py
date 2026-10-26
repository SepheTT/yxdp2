"""System-level settings service.

Manages runtime configuration stored in the system_settings table.
"""
from __future__ import annotations

import json
import logging
import os
import time
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.core.forbidden_models import is_forbidden_model
from app.llm.request_options import QWEN36_THINKING_MODES, coerce_qwen36_thinking_mode

logger = logging.getLogger(__name__)

_VALID_PDF_STRATEGIES = {"fast", "vlm_ocr", "force_vlm_ocr"}
_OCR_PDF_STRATEGIES = {"vlm_ocr", "force_vlm_ocr"}
_REMOVED_PDF_STRATEGIES = {"legacy", "opendataloader", "adaptive"}
_PDF_ENGINE_HEALTH_SCHEMA_VERSION = "pdf_engine_force_vlm_ocr_health/v2"
_SAFE_PARSE_SOURCES = {
    "force_vlm_ocr",
    "force_vlm_ocr_unavailable",
    "invalid_parse_strategy",
    "vlm_ocr",
    "pymupdf",
}
_SETTING_KEY_QWEN36_THINKING_MODE = "llm_qwen36_thinking_mode"
_QWEN36_THINKING_CACHE_TTL_SECONDS = 30.0
_qwen36_thinking_cache: dict[str, tuple[float, tuple[str, str]]] = {}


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


def _normalize_qwen36_thinking_mode(raw: object, *, source: str) -> str | None:
    mode = coerce_qwen36_thinking_mode(raw)
    if mode is not None:
        return mode
    value = raw.get("mode") if isinstance(raw, dict) else raw
    if str(value or "").strip() == "":
        return None
    logger.warning("%s Qwen3.6 thinking mode '%s' is invalid", source, value)
    return None


def _env_qwen36_thinking_mode(settings=None) -> tuple[str, str]:
    settings = settings or get_settings()
    raw = os.getenv("LLM_QWEN36_THINKING_MODE")
    if raw is not None and raw.strip():
        mode = _normalize_qwen36_thinking_mode(raw, source="env")
        if mode is not None:
            return mode, "env"
        return "provider_default", "default"
    if getattr(settings, "llm_enable_thinking", False):
        return "enabled", "legacy_env"
    return "provider_default", "default"


def _uncached_qwen36_thinking_mode(conn, settings=None, *, task_name: str = "") -> tuple[str, str]:
    raw = _read_setting(conn, _SETTING_KEY_QWEN36_THINKING_MODE)
    task_modes = raw.get("task_modes", {}) if isinstance(raw, dict) else {}
    if task_name and isinstance(task_modes, dict) and task_name in task_modes:
        mode = _normalize_qwen36_thinking_mode(task_modes[task_name], source="system_settings_task")
        if mode is not None:
            return mode, "system_settings_task"
    mode = _normalize_qwen36_thinking_mode(raw, source="system_settings")
    if mode is not None:
        return mode, "system_settings"
    return _env_qwen36_thinking_mode(settings)


def invalidate_qwen36_thinking_mode_cache() -> None:
    _qwen36_thinking_cache.clear()


def get_effective_qwen36_thinking_mode(
    conn=None,
    settings=None,
    *,
    force_refresh: bool = False,
    task_name: str | None = None,
) -> tuple[str, str]:
    """Resolve the task override before the global Qwen thinking default."""
    if task_name in {'check_runner_scope_v1', 'check_runner_cells_v1', 'check_runner_items_v1'}:
        return "disabled", "check_runner_required"
    if task_name == 'ppi_table_review_v1':
        return "disabled", "ppi_table_review_required"
    # Patient-record structured tasks use the source-QA non-thinking contract.
    # This task-only policy cannot be overridden by a global thinking switch.
    if task_name in {'patient_record_skill_run', 'patient_record_identity_v1', 'patient_record_boundary_v1', 'patient_record_type_v1',
                     'patient_record_fact_table_map_v1', 'patient_record_fact_extract_v1',
                     'patient_record_fact_clinical_v1', 'patient_record_fact_observations_v1', 'patient_record_fact_admin_v1',
                     'patient_record_qa_expand_v1', 'patient_record_qa_select_v1', 'patient_record_qa_extract_v1',
                     'patient_record_qa_compose_v1', 'patient_record_qa_followup_v1', 'patient_record_qa_verify_v1'}:
        return "disabled", "patient_record_required"
    cache_key = str(task_name or "").strip()
    now = time.monotonic()
    cached = _qwen36_thinking_cache.get(cache_key)
    if not force_refresh and cached is not None and now < cached[0]:
        return cached[1]

    try:
        if conn is not None:
            value = _uncached_qwen36_thinking_mode(conn, settings=settings, task_name=cache_key)
        else:
            with get_conn() as managed_conn:
                value = _uncached_qwen36_thinking_mode(managed_conn, settings=settings, task_name=cache_key)
        _qwen36_thinking_cache[cache_key] = (now + _QWEN36_THINKING_CACHE_TTL_SECONDS, value)
        return value
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to read Qwen3.6 thinking mode from system_settings: %s", exc)
        value = _env_qwen36_thinking_mode(settings)
        _qwen36_thinking_cache[cache_key] = (now + _QWEN36_THINKING_CACHE_TTL_SECONDS, value)
        return value


def get_qwen36_thinking_mode_info(conn) -> dict[str, object]:
    mode, source = get_effective_qwen36_thinking_mode(conn, force_refresh=True)
    raw = _read_setting(conn, _SETTING_KEY_QWEN36_THINKING_MODE) or {}
    task_modes = raw.get("task_modes", {}) if isinstance(raw, dict) else {}
    return {
        "mode": mode,
        "source": source,
        "allowed_modes": list(QWEN36_THINKING_MODES),
        "task_modes": task_modes if isinstance(task_modes, dict) else {},
    }


def set_qwen36_thinking_mode(
    conn, *, mode: str, updated_by: str, task_name: str | None = None,
) -> dict[str, object]:
    normalized = _normalize_qwen36_thinking_mode(mode, source="api")
    if normalized is None:
        raise ValueError(f"Invalid Qwen3.6 thinking mode: {mode}")
    task_name = str(task_name or "").strip()
    if task_name and not fetch_one(
        conn, "SELECT task_name FROM llm_task_routing WHERE task_name = %s AND capability = 'chat'",
        (task_name,),
    ):
        raise ValueError(f"Unknown chat task route: {task_name}")
    # Keep global and task updates from overwriting one another's settings.
    fetch_one(conn, "SELECT setting_key FROM system_settings WHERE setting_key = %s FOR UPDATE",
              (_SETTING_KEY_QWEN36_THINKING_MODE,))
    raw = _read_setting(conn, _SETTING_KEY_QWEN36_THINKING_MODE)
    value = dict(raw) if isinstance(raw, dict) else {}
    if task_name:
        task_modes = value.get("task_modes")
        value["task_modes"] = {**(task_modes if isinstance(task_modes, dict) else {}), task_name: normalized}
    else:
        value["mode"] = normalized
    _write_setting(conn, _SETTING_KEY_QWEN36_THINKING_MODE, value, updated_by=updated_by)
    invalidate_qwen36_thinking_mode_cache()
    logger.info("Qwen thinking mode changed to '%s' for %s by %s", normalized, task_name or "global", updated_by)
    return get_qwen36_thinking_mode_info(conn)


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


LIBRARY_PDF_PARSE_STRATEGY = "mineru_table_first"

# First-ingest library/KB channels whose PDFs are fixed to table-first MinerU,
# independent of get_kb_default_pdf_parse_strategy() (which review/case/sandbox
# callers still read unchanged).
LIBRARY_MINERU_DEFAULT_SOURCE_CHANNELS = frozenset(
    {"library_upload", "system_kb_upload", "kb_upload", "kb_submission"}
)


def resolve_library_pdf_default_strategy(source_channel: str | None) -> str | None:
    """Return the fixed library-only PDF parse strategy for first-ingest library
    channels (library_upload/system_kb_upload/kb_upload/kb_submission).

    Returns None for any other channel so the caller falls back to
    ``get_kb_default_pdf_parse_strategy()``. Must never be used for review,
    sandbox, or case-review PDF defaults.
    """
    channel = str(source_channel or "").strip().lower()
    if channel in LIBRARY_MINERU_DEFAULT_SOURCE_CHANNELS:
        return LIBRARY_PDF_PARSE_STRATEGY
    return None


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
    from app.services.ocr_adapter_status_service import get_ocr_adapter_status

    adapter_status = get_ocr_adapter_status()

    return {
        "default_engine": current,
        "available_engines": ["fast", "vlm_ocr", "force_vlm_ocr"],
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
        "vlm_ocr_internal_token_configured": bool(s.vlm_ocr_internal_token),
        "vlm_ocr_api_base_configured": bool(s.vlm_ocr_api_base),
        **adapter_status,
    }


def build_pdf_engine_health_report(conn, *, run_live_probe: bool = False) -> dict:
    """Return a sanitized force-VLM-OCR readiness report.

    The optional live probe uses a synthetic PDF and never returns OCR text,
    temporary paths, API tokens, or uploaded filenames.
    """
    from app.parsing.pdf_router import _is_router_enabled

    s = get_settings()
    current = get_kb_default_pdf_parse_strategy(conn)
    router_enabled = _is_router_enabled()

    blocking_reasons: list[str] = []
    if current != "force_vlm_ocr":
        blocking_reasons.append("default_engine_not_force_vlm_ocr")
    if not router_enabled:
        blocking_reasons.append("router_disabled")
    if not s.vlm_ocr_enabled:
        blocking_reasons.append("vlm_ocr_disabled")
    if not s.vlm_ocr_internal_token:
        blocking_reasons.append("internal_token_missing")
    if not s.vlm_ocr_api_base:
        blocking_reasons.append("api_base_missing")

    configured = (
        router_enabled
        and bool(s.vlm_ocr_enabled)
        and bool(s.vlm_ocr_internal_token)
        and bool(s.vlm_ocr_api_base)
    )
    adapter_status = _empty_ocr_adapter_status()
    if configured:
        from app.services.ocr_adapter_status_service import get_ocr_adapter_status

        adapter_status = get_ocr_adapter_status()
        if adapter_status.get("ocr_adapter_ready") is not True:
            blocking_reasons.append("adapter_not_ready")
    live_probe = _empty_pdf_engine_live_probe(run_live_probe)
    if run_live_probe and configured and adapter_status.get("ocr_adapter_ready") is True:
        live_probe = _run_force_vlm_ocr_live_probe()
        if live_probe.get("passed") is not True:
            blocking_reasons.append("live_probe_failed")
    elif run_live_probe:
        live_probe["skipped_reason"] = "configuration_blocked"

    ready = current == "force_vlm_ocr" and configured and adapter_status.get("ocr_adapter_ready") is True and (
        not run_live_probe or live_probe.get("passed") is True
    )
    return {
        "schema_version": _PDF_ENGINE_HEALTH_SCHEMA_VERSION,
        "decision": {
            "ready_for_force_vlm_ocr": ready,
            "blocking_reasons": blocking_reasons,
        },
        "configuration": {
            "default_engine": current,
            "current_default_is_force_vlm_ocr": current == "force_vlm_ocr",
            "router_enabled": router_enabled,
            "vlm_ocr_enabled": bool(s.vlm_ocr_enabled),
            "vlm_ocr_internal_token_configured": bool(s.vlm_ocr_internal_token),
            "vlm_ocr_api_base_configured": bool(s.vlm_ocr_api_base),
            "vlm_ocr_max_pages": int(getattr(s, "vlm_ocr_max_pages", 0) or 0),
            "ocr_provider": adapter_status["ocr_provider"],
            "ocr_provider_label": adapter_status["ocr_provider_label"],
            "ocr_provider_configured": bool(adapter_status["ocr_provider_configured"]),
            "ocr_adapter_ready": bool(adapter_status["ocr_adapter_ready"]),
            "ocr_adapter_reachable": bool(adapter_status["ocr_adapter_reachable"]),
            "ocr_adapter_error": adapter_status["ocr_adapter_error"],
            "ocr_provider_runtime_switchable": False,
        },
        "live_probe": live_probe,
        "sanitization": {
            "synthetic_pdf_used": bool(live_probe.get("ran")),
            "raw_text_omitted": True,
            "file_path_omitted": True,
            "upload_filename_omitted": True,
            "token_omitted": True,
        },
    }


_LIBRARY_MINERU_PROVIDERS = frozenset({"mineru_api", "mineru_selfhost"})


def build_library_mineru_readiness_report(conn) -> dict:
    """Whether the platform can actually activate a new library PDF.

    Deliberately separate from ``build_pdf_engine_health_report``: that report
    answers "is the case-review force_vlm_ocr default ready", which is a
    different adapter question and does not require the provider to be
    MinerU specifically or the unified ingest mode to be active. A generic
    VLM/OCR adapter being reachable proves nothing about table structure —
    library activation additionally requires the OCR provider to actually be
    MinerU, the OCR policy to be the explicit ``local_trusted`` decision (not
    just "an admin saved something"), and ``DOCUMENT_IR_UNIFIED_INGEST_MODE``
    to be ``active``.
    """
    from app.parsing.pdf_router import _is_router_enabled
    from app.services.document_ingest_contract import MODE_ACTIVE, unified_ingest_mode
    from app.services.knowledge_ocr_policy_service import MODE_LOCAL_TRUSTED, get_ocr_policy
    from app.services.ocr_adapter_status_service import get_ocr_adapter_status

    router_enabled = _is_router_enabled()
    adapter_status = get_ocr_adapter_status()
    policy = get_ocr_policy(conn)
    mode = unified_ingest_mode()
    provider = str(adapter_status.get("ocr_provider") or "")

    blocking_reasons: list[str] = []
    if not router_enabled:
        blocking_reasons.append("router_disabled")
    if provider not in _LIBRARY_MINERU_PROVIDERS:
        blocking_reasons.append("provider_not_mineru")
    if not adapter_status.get("ocr_adapter_reachable"):
        blocking_reasons.append("adapter_unreachable")
    if not adapter_status.get("ocr_adapter_ready"):
        blocking_reasons.append("adapter_not_ready")
    if str(policy.get("mode") or "") != MODE_LOCAL_TRUSTED:
        blocking_reasons.append("ocr_policy_not_local_trusted")
    if mode != MODE_ACTIVE:
        blocking_reasons.append("unified_ingest_mode_not_active")

    return {
        "ready": not blocking_reasons,
        "blocking_reasons": blocking_reasons,
        "router_enabled": router_enabled,
        "ocr_provider": adapter_status.get("ocr_provider"),
        "ocr_provider_label": adapter_status.get("ocr_provider_label"),
        "ocr_adapter_ready": bool(adapter_status.get("ocr_adapter_ready")),
        "ocr_adapter_reachable": bool(adapter_status.get("ocr_adapter_reachable")),
        "ocr_policy_mode": policy.get("mode"),
        "ocr_policy_configured": bool(policy.get("configured")),
        "unified_ingest_mode": mode,
    }


def _empty_ocr_adapter_status() -> dict:
    return {
        "ocr_provider": "unknown",
        "ocr_provider_label": "未知 OCR provider",
        "ocr_provider_configured": False,
        "ocr_adapter_ready": False,
        "ocr_adapter_reachable": False,
        "ocr_adapter_error": None,
        "ocr_provider_runtime_switchable": False,
    }


def _empty_pdf_engine_live_probe(requested: bool) -> dict:
    return {
        "requested": requested,
        "ran": False,
        "passed": None,
        "parse_status": None,
        "total_pages": 0,
        "ocr_pages": 0,
        "failed_pages": 0,
        "skipped_pages": 0,
        "parse_sources": [],
        "skipped_reason": None,
        "error_type": None,
        "error_message_omitted": True,
    }


def _run_force_vlm_ocr_live_probe() -> dict:
    from app.parsing.pdf_router import parse_pdf_routed

    path: Path | None = None
    try:
        path = _write_synthetic_pdf_engine_probe()
        parsed = parse_pdf_routed(
            path,
            parse_strategy="force_vlm_ocr",
            vlm_page_limit_mode="fail",
            trace_context={"purpose": "pdf_engine_health_check"},
        )
        passed = (
            parsed.parse_status == "success"
            and parsed.total_pages == 1
            and parsed.ocr_pages == 1
            and parsed.parse_failed_pages == 0
            and parsed.skipped_pages == 0
            and parsed.parse_sources == ["force_vlm_ocr"]
        )
        return {
            "requested": True,
            "ran": True,
            "passed": passed,
            "parse_status": parsed.parse_status,
            "total_pages": int(parsed.total_pages or 0),
            "ocr_pages": int(parsed.ocr_pages or 0),
            "failed_pages": int(parsed.parse_failed_pages or 0),
            "skipped_pages": int(parsed.skipped_pages or 0),
            "parse_sources": _safe_parse_sources(parsed.parse_sources or []),
            "skipped_reason": None,
            "error_type": None,
            "error_message_omitted": True,
        }
    except Exception as exc:
        logger.warning("PDF engine force_vlm_ocr health probe failed", exc_info=True)
        return {
            "requested": True,
            "ran": True,
            "passed": False,
            "parse_status": "failed",
            "total_pages": 0,
            "ocr_pages": 0,
            "failed_pages": 0,
            "skipped_pages": 0,
            "parse_sources": [],
            "skipped_reason": None,
            "error_type": exc.__class__.__name__,
            "error_message_omitted": True,
        }
    finally:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _write_synthetic_pdf_engine_probe() -> Path:
    import fitz

    tmp = tempfile.NamedTemporaryFile(prefix="pdf-engine-health-", suffix=".pdf", delete=False)
    path = Path(tmp.name)
    tmp.close()
    source_doc = fitz.open()
    probe_doc = fitz.open()
    try:
        page = source_doc.new_page(width=595, height=842)
        page.insert_text((72, 72), "OCR health check")
        page.insert_text((72, 120), "OCR adapter synthetic probe")
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        probe_page = probe_doc.new_page(width=595, height=842)
        probe_page.insert_image(probe_page.rect, stream=pixmap.tobytes("png"))
        probe_doc.save(str(path))
    finally:
        source_doc.close()
        probe_doc.close()
    return path


def _safe_parse_sources(values: list[str]) -> list[str]:
    safe: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        if text in _SAFE_PARSE_SOURCES:
            safe.append(text)
        elif "unrecognized_parse_source_omitted" not in safe:
            safe.append("unrecognized_parse_source_omitted")
    return safe


# ─── LLM Model ──────────────────────────────────────────────────

_SETTING_KEY_DEFAULT_MODEL = "default_llm_model"


def _ordered_unique_models(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        model = str(value or "").strip()
        if not model or model in seen:
            continue
        seen.add(model)
        result.append(model)
    return result


def _env_available_models() -> list[str]:
    s = get_settings()
    env_models = [m.strip() for m in s.chat_available_models.split(",") if m.strip()]
    return _ordered_unique_models([*env_models, s.llm_model_name])


def get_available_llm_models(conn) -> list[str]:
    """Return enabled registry models when present, otherwise env fallback models."""
    registry_rows = []
    try:
        registry_rows = fetch_all(
            conn,
            """
            SELECT m.model_name, MIN(m.sort_order) AS sort_order
            FROM llm_model_registry m
            JOIN llm_provider p ON p.provider_id = m.provider_id
            WHERE m.status = 'enabled' AND p.status = 'enabled'
            GROUP BY m.model_name
            ORDER BY MIN(m.sort_order), m.model_name
            """,
        )
    except Exception:
        registry_rows = []
    registry_models = _ordered_unique_models(
        [
            str(row["model_name"])
            for row in registry_rows
            # A legacy banned row restored from a backup can still be 'enabled';
            # never offer it as a selectable model.
            if row.get("model_name") and not is_forbidden_model(row.get("model_name"))
        ]
    )
    return registry_models or _env_available_models()


def validate_llm_model_name(conn, model_name: str | None) -> None:
    if model_name is None:
        return
    available = get_available_llm_models(conn)
    if available and model_name not in available:
        raise ValueError(f"不支持的模型: {model_name}。可选: {', '.join(available)}")


def _registry_forced_disabled(conn) -> bool:
    try:
        row = fetch_one(conn, "SELECT registry_forced_disabled FROM llm_config_version WHERE singleton = true")
    except Exception:
        return False
    return bool(row and row.get("registry_forced_disabled"))


def get_effective_llm_model(conn) -> str:
    """Return the effective default LLM model name.

    Priority: active registry default > system_settings > env LLM_MODEL_NAME.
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
        if row and row.get("model_name") and not is_forbidden_model(row.get("model_name")):
            return str(row["model_name"])
    except Exception:
        pass
    raw = _read_setting(conn, _SETTING_KEY_DEFAULT_MODEL)
    if raw and isinstance(raw, str) and not is_forbidden_model(raw):
        s = get_settings()
        allowed = [m.strip() for m in s.chat_available_models.split(",") if m.strip()]
        # An empty allowlist means "no env restriction", so this branch would
        # otherwise return a historical banned DB value unchecked.
        if not allowed or raw in allowed:
            return raw
    return get_settings().llm_model_name


def set_default_llm_model(conn, *, model_name: str, updated_by: str) -> dict[str, object]:
    """Update the global default LLM model.

    Validates against registry models first, then env fallback models.
    """
    row = None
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
    except Exception:
        logger.exception("Registry default model lookup failed; falling back to legacy setting")
    if row:
        from app.services.llm_registry_service import promote_default_model_and_sync_bootstrap_routes

        result = promote_default_model_and_sync_bootstrap_routes(conn, str(row["model_id"]))
        logger.info("Default LLM model changed through registry to '%s' by %s", model_name, updated_by)
        return {
            "current_model": model_name,
            "source": "registry",
            "global_config_version": result.get("global_config_version"),
            "bootstrap_task_routes_synced": result.get("bootstrap_task_routes_synced", 0),
        }
    validate_llm_model_name(conn, model_name)
    _write_setting(conn, _SETTING_KEY_DEFAULT_MODEL, model_name, updated_by=updated_by)
    logger.info("Default LLM model changed to '%s' by %s", model_name, updated_by)
    return {"current_model": model_name, "source": "legacy", "bootstrap_task_routes_synced": 0}


def get_llm_model_info(conn) -> dict:
    """Return LLM model configuration summary for API responses."""
    s = get_settings()
    current = get_effective_llm_model(conn)
    available = _ordered_unique_models([*get_available_llm_models(conn), current])
    effective_mode = s.model_registry_enabled
    try:
        from app.services.llm_registry_service import effective_model_registry_mode

        effective_mode = effective_model_registry_mode(conn, s)
    except Exception:
        effective_mode = "false"
    qwen36_thinking = get_qwen36_thinking_mode_info(conn)
    return {
        "current_model": current,
        "available_models": available,
        "env_default": s.llm_model_name,
        "model_registry_enabled": s.model_registry_enabled,
        "effective_model_registry_mode": effective_mode,
        "registry_forced_disabled": _registry_forced_disabled(conn),
        "qwen36_thinking_mode": qwen36_thinking["mode"],
        "qwen36_thinking_source": qwen36_thinking["source"],
        "qwen36_thinking_allowed_modes": qwen36_thinking["allowed_modes"],
        "qwen36_thinking_task_modes": qwen36_thinking["task_modes"],
    }
