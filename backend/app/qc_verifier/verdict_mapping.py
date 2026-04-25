"""Canonical Chart QC verifier verdict mapping.

Phase D imports this module directly. Keep it dependency-free so the mapping
cannot accidentally pull in graph, database, loader, or settings state.
"""
from __future__ import annotations

from typing import Any


STATUS_VALUES = ("pass", "fail", "na", "blocked")
VERIFIER_STATUS_VALUES = ("confirmed", "needs_review", "suppressed")


def _result(status: str, verifier_status: str, suppressed_reason: str | None = None) -> dict[str, str | None]:
    if status not in STATUS_VALUES:
        raise ValueError(f"unknown qc_finding.status: {status}")
    if verifier_status not in VERIFIER_STATUS_VALUES:
        raise ValueError(f"unknown qc_finding.verifier_status: {verifier_status}")
    if verifier_status == "suppressed" and not str(suppressed_reason or "").strip():
        raise ValueError("suppressed verifier output requires suppressed_reason")
    return {
        "status": status,
        "verifier_status": verifier_status,
        "suppressed_reason": str(suppressed_reason).strip() if suppressed_reason is not None else None,
    }


def map_formal_checker_outcome(
    outcome: str,
    *,
    na_is_suppressed: bool = False,
    na_suppressed_reason: str | None = None,
    suppressed_reason: str | None = None,
) -> dict[str, str | None]:
    normalized = str(outcome or "").strip().lower()
    if normalized == "pass":
        return _result("pass", "confirmed")
    if normalized == "fail":
        return _result("fail", "confirmed")
    if normalized == "na":
        if na_is_suppressed:
            return _result("na", "suppressed", na_suppressed_reason or suppressed_reason)
        return _result("na", "confirmed")
    if normalized in {"blocked", "quote_failure", "ocr_failure", "checker_blocked"}:
        return _result("blocked", "suppressed", suppressed_reason)
    if normalized in {"hard_gate_fail", "er34_hard_gate_fail"}:
        return _result("na", "suppressed", suppressed_reason or na_suppressed_reason)
    raise ValueError(f"unknown form_qc checker outcome: {outcome}")


def map_content_verifier_outcome(outcome: str, *, suppressed_reason: str | None = None) -> dict[str, str | None]:
    normalized = str(outcome or "").strip().lower()
    if normalized in {"no_candidate", "pass"}:
        return _result("pass", "confirmed")
    if normalized == "confirmed":
        return _result("fail", "confirmed")
    if normalized == "needs_review":
        return _result("fail", "needs_review")
    if normalized == "suppressed":
        return _result("na", "suppressed", suppressed_reason)
    raise ValueError(f"unknown content_qc verifier outcome: {outcome}")


def map_cross_verifier_outcome(outcome: str, *, suppressed_reason: str | None = None) -> dict[str, str | None]:
    normalized = str(outcome or "").strip().lower()
    if normalized in {"missing_required_doc", "missing_required_document"}:
        return _result("blocked", "suppressed", suppressed_reason)
    if normalized in {"no_candidate", "pass"}:
        return _result("pass", "confirmed")
    if normalized == "confirmed":
        return _result("fail", "confirmed")
    if normalized == "needs_review":
        return _result("fail", "needs_review")
    if normalized == "suppressed":
        return _result("na", "suppressed", suppressed_reason)
    raise ValueError(f"unknown cross_document_qc verifier outcome: {outcome}")


def require_valid_mapping(mapping: dict[str, Any]) -> dict[str, str | None]:
    return _result(
        str(mapping.get("status") or ""),
        str(mapping.get("verifier_status") or ""),
        mapping.get("suppressed_reason"),
    )
