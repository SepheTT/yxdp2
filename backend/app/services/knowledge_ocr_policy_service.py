"""Deployment-level OCR authorization for knowledge documents (D12.2).

`kb_default_pdf_parse_strategy` only *selects* a strategy; it never authorizes
sending document bytes anywhere. This module owns the separate, auditable
`knowledge_document_ocr_policy` setting, and is the only place allowed to decide
whether a canonical parse may use an external / local-trusted OCR backend.

Fail closed by construction: the migration default is
`{"mode": "disabled", "configured": false}`, and nothing in code or migration
may promote that to an authorized mode.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_one, utc_now_iso
from app.services.document_distillation_scope import canonical_hash
from app.services.document_mineru_ir_service import SUSPECTED_TABLE_DETECTOR_VERSION

logger = logging.getLogger(__name__)

SETTING_KEY = "knowledge_document_ocr_policy"

MODE_DISABLED = "disabled"
MODE_LOCAL_TRUSTED = "local_trusted"
MODE_EXTERNAL_AUTHORIZED = "external_authorized"
VALID_MODES = frozenset({MODE_DISABLED, MODE_LOCAL_TRUSTED, MODE_EXTERNAL_AUTHORIZED})
AUTHORIZED_MODES = frozenset({MODE_LOCAL_TRUSTED, MODE_EXTERNAL_AUTHORIZED})

# Strategies that move document content to an OCR backend.
EXTERNAL_PARSE_STRATEGIES = frozenset({"vlm_ocr", "force_vlm_ocr", "mineru_table_first"})

DEFAULT_POLICY: dict[str, Any] = {
    "mode": MODE_DISABLED,
    "configured": False,
    "updated_by": None,
    "updated_at": None,
}


def get_ocr_policy(conn: Any) -> dict[str, Any]:
    """Read the persisted policy. An absent/corrupt row is the fail-closed default."""
    row = fetch_one(
        conn,
        "SELECT setting_value_json FROM system_settings WHERE setting_key = %s",
        (SETTING_KEY,),
    )
    if not row or not row.get("setting_value_json"):
        return dict(DEFAULT_POLICY)
    try:
        raw = json.loads(row["setting_value_json"])
    except (TypeError, ValueError):
        logger.warning("knowledge_document_ocr_policy is not valid JSON; treating as disabled")
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, dict):
        return dict(DEFAULT_POLICY)
    mode = str(raw.get("mode") or "").strip().lower()
    if mode not in VALID_MODES:
        logger.warning("knowledge_document_ocr_policy mode %r is invalid; treating as disabled", mode)
        return dict(DEFAULT_POLICY)
    return {
        "mode": mode,
        # `configured` only becomes true through an explicit admin save.
        "configured": raw.get("configured") is True,
        "updated_by": raw.get("updated_by"),
        "updated_at": raw.get("updated_at"),
    }


def set_ocr_policy(conn: Any, *, mode: str, updated_by: str) -> dict[str, Any]:
    """Explicit admin decision. Choosing `disabled` here is still a decision."""
    normalized = str(mode or "").strip().lower()
    if normalized not in VALID_MODES:
        raise ValueError(f"invalid_ocr_policy_mode:{mode}")
    actor = str(updated_by or "").strip()
    if not actor:
        raise ValueError("ocr_policy_updated_by_required")
    policy = {
        "mode": normalized,
        "configured": True,
        "updated_by": actor,
        "updated_at": utc_now_iso(),
    }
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
        (SETTING_KEY, json.dumps(policy, ensure_ascii=False), policy["updated_at"], actor),
    )
    logger.info("knowledge_document_ocr_policy set to %s by %s", normalized, actor)
    return policy


def ocr_transmission_authorized(policy: dict[str, Any] | None) -> bool:
    return str((policy or {}).get("mode") or MODE_DISABLED) in AUTHORIZED_MODES


def cutover_allowed(policy: dict[str, Any] | None) -> bool:
    """Gate C: an admin must have saved the policy at least once."""
    return bool((policy or {}).get("configured") is True)


def _adapter_endpoint_identity() -> dict[str, Any]:
    """Record *which* OCR backend the snapshot refers to, without secrets."""
    try:
        from app.core.config import get_settings

        settings = get_settings()
        endpoint = str(getattr(settings, "vlm_ocr_api_base", "") or "")
        model = str(getattr(settings, "vlm_ocr_model", "") or "")
        enabled = bool(getattr(settings, "vlm_ocr_enabled", False))
    except Exception:  # pragma: no cover - config unavailable
        endpoint, model, enabled = "", "", False
    return {
        "endpoint": endpoint,
        "endpoint_hash": canonical_hash(endpoint),
        "model": model,
        "enabled": enabled,
    }


def _visual_structure_policy_snapshot() -> dict[str, Any]:
    """Bind derived visual artifacts and isolation behavior to parse identity."""
    try:
        from app.core.config import get_settings

        settings = get_settings()
        configured_receipt = str(
            getattr(
                settings,
                "knowledge_document_table_candidate_negative_benchmark_receipt",
                "",
            )
            or ""
        )
        report_path = str(
            getattr(
                settings,
                "knowledge_document_table_candidate_negative_benchmark_report",
                "",
            )
            or ""
        ).strip()
        benchmark_verified = False
        benchmark_report_hash = ""
        try:
            path = Path(report_path).expanduser().resolve() if report_path else None
            if path is not None and path.is_file() and path.stat().st_size <= 4 * 1024 * 1024:
                report = json.loads(path.read_text(encoding="utf-8"))
                evidence = {
                    key: value
                    for key, value in report.items()
                    if key not in {"generated_at", "read_only_guarantees", "activation_receipt"}
                }
                computed_receipt = canonical_hash(evidence)
                negative_regions = list(report.get("negative_regions") or [])
                minimum = int(report.get("minimum_negative_regions") or 0)
                benchmark_verified = bool(
                    report.get("schema_version") == "document_visual_candidate_benchmark/v1"
                    and report.get("detector_version") == SUSPECTED_TABLE_DETECTOR_VERSION
                    and minimum >= 50
                    and len(negative_regions) >= minimum
                    and int(report.get("strict_false_positive_count") or 0) == 0
                    and not report.get("strict_false_positive_item_ids")
                    and bool((report.get("positive_case") or {}).get("strict_recalled"))
                    and report.get("activation_eligible") is True
                    and str(report.get("activation_receipt") or "") == computed_receipt
                    and configured_receipt == computed_receipt
                )
                benchmark_report_hash = canonical_hash(report)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            benchmark_verified = False
            benchmark_report_hash = ""
        return {
            "policy": str(getattr(settings, "knowledge_document_visual_policy", "disabled") or "disabled"),
            "mode": str(getattr(settings, "knowledge_document_visual_mode", "off") or "off"),
            "table_candidate_isolation_mode": str(
                getattr(settings, "knowledge_document_table_candidate_isolation_mode", "shadow")
                or "shadow"
            ),
            "table_candidate_negative_benchmark_receipt": configured_receipt,
            "table_candidate_negative_benchmark_verified": benchmark_verified,
            "table_candidate_negative_benchmark_report_hash": benchmark_report_hash,
        }
    except Exception:  # pragma: no cover - config unavailable
        return {
            "policy": "disabled",
            "mode": "off",
            "table_candidate_isolation_mode": "shadow",
            "table_candidate_negative_benchmark_receipt": "",
            "table_candidate_negative_benchmark_verified": False,
            "table_candidate_negative_benchmark_report_hash": "",
        }


def resolve_parse_policy(
    conn: Any,
    *,
    requested_strategy: str | None,
    is_pdf: bool,
    default_strategy: str | None = None,
) -> dict[str, Any]:
    """Resolve the effective parse strategy *and* record why (D12.2).

    Replaces the previous silent fast-degradation: the caller always receives an
    explicit degradation receipt it must persist and surface as a warning.
    """
    policy = get_ocr_policy(conn)
    requested = str(requested_strategy or "").strip().lower()
    default = str(default_strategy or "").strip().lower()
    desired = requested or default or "fast"

    degradation_reason: str | None = None
    warnings: list[str] = []

    if not is_pdf:
        effective = "fast"
        if desired in EXTERNAL_PARSE_STRATEGIES:
            degradation_reason = "non_pdf_source"
    elif desired in EXTERNAL_PARSE_STRATEGIES and not ocr_transmission_authorized(policy):
        effective = "fast"
        degradation_reason = (
            "ocr_policy_not_configured" if not policy.get("configured") else "ocr_policy_disabled"
        )
        warnings.append("ocr_not_authorized")
        warnings.append("table_structure_unverified")
    else:
        effective = desired if desired in ({"fast"} | EXTERNAL_PARSE_STRATEGIES) else "fast"
        if desired not in ({"fast"} | EXTERNAL_PARSE_STRATEGIES):
            degradation_reason = "unsupported_strategy_requested"

    snapshot = {
        "schema_version": "knowledge_document_parse_policy/v1",
        "default_strategy": default or None,
        "requested_strategy": requested or None,
        "policy_mode": policy.get("mode"),
        "policy_configured": bool(policy.get("configured")),
        "adapter": _adapter_endpoint_identity(),
        "effective_strategy": effective,
        "degradation_reason": degradation_reason,
        "external_transmission_authorized": ocr_transmission_authorized(policy),
        "structure_capability": (
            "verified_pending_parse"
            if effective in EXTERNAL_PARSE_STRATEGIES
            else "body_only"
        ),
        "visual_structure": _visual_structure_policy_snapshot(),
    }
    snapshot["parse_policy_hash"] = canonical_hash(
        {key: value for key, value in snapshot.items() if key != "parse_policy_hash"}
    )
    return {
        "policy": policy,
        "effective_strategy": effective,
        "snapshot": snapshot,
        "warning_codes": warnings,
        "structure_capability_degraded": effective not in EXTERNAL_PARSE_STRATEGIES,
    }


def structured_tables_trustworthy(parse_policy_snapshot: dict[str, Any] | None) -> bool:
    """Skills that require structured tables must fail closed when this is False."""
    snapshot = parse_policy_snapshot or {}
    return (
        str(snapshot.get("effective_strategy") or "") in EXTERNAL_PARSE_STRATEGIES
        and bool(snapshot.get("external_transmission_authorized"))
    )
