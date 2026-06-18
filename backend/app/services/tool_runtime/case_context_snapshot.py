from __future__ import annotations

import json
from typing import Any


CASE_CONTEXT_SCHEMA_VERSION = "case_context_snapshot_v1"
CASE_CONTEXT_SOURCE = "synthetic_eval"
MAX_CASE_CONTEXT_SNAPSHOT_BYTES = 64 * 1024

_OBJECT_FIELDS = ("patient_context", "patient_facts", "clinical_facts")
_DOCUMENT_FORBIDDEN_KEYS = {
    "content",
    "file_path",
    "path",
    "raw_text",
    "storage_key",
    "stored_path",
    "text",
}


def _loads_payload(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("case_context_snapshot_invalid_json") from exc
    if not isinstance(raw, dict):
        raise ValueError("case_context_snapshot_must_be_object")
    return raw


def _json_size_bytes(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def _normalize_object(value: Any, *, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"case_context_snapshot_{field}_must_be_object")
    return dict(value)


def _normalize_documents(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("case_context_snapshot_documents_must_be_list")
    documents: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("case_context_snapshot_document_must_be_object")
        lowered = {str(key).strip().lower() for key in item}
        forbidden = sorted(lowered & _DOCUMENT_FORBIDDEN_KEYS)
        if forbidden:
            raise ValueError(f"case_context_snapshot_document_forbidden_key:{forbidden[0]}")
        documents.append(dict(item))
    return documents


def _normalize_warnings(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("case_context_snapshot_warnings_must_be_list")
    return [str(item)[:500] for item in value if str(item or "").strip()]


def normalize_case_context_snapshot(raw: Any) -> dict[str, Any] | None:
    """Normalize the first-cut case context contract.

    B3/B6-min deliberately accepts synthetic eval context only. Real patient
    context needs a separate PHI authorization and cleanup design.
    """

    payload = _loads_payload(raw)
    if payload is None:
        return None
    if payload.get("schema_version") != CASE_CONTEXT_SCHEMA_VERSION:
        raise ValueError("case_context_snapshot_schema_version_invalid")
    if payload.get("source") != CASE_CONTEXT_SOURCE:
        raise ValueError("case_context_snapshot_source_must_be_synthetic_eval")

    normalized: dict[str, Any] = {
        "schema_version": CASE_CONTEXT_SCHEMA_VERSION,
        "source": CASE_CONTEXT_SOURCE,
        "case_id": str(payload.get("case_id") or "").strip(),
        "case_version": payload.get("case_version"),
        "documents": _normalize_documents(payload.get("documents")),
        "warnings": _normalize_warnings(payload.get("warnings")),
    }
    for field in _OBJECT_FIELDS:
        normalized[field] = _normalize_object(payload.get(field), field=field)

    if _json_size_bytes(normalized) > MAX_CASE_CONTEXT_SNAPSHOT_BYTES:
        raise ValueError("case_context_snapshot_too_large")
    return normalized


def normalize_eval_case_context_snapshot(raw: Any) -> dict[str, Any] | None:
    """Eval storage wrapper kept explicit so the synthetic-only boundary is visible."""

    return normalize_case_context_snapshot(raw)
