from __future__ import annotations

import hashlib
import logging
from typing import Any

from app.core.database import dumps_json

logger = logging.getLogger(__name__)


def build_audit_payload(
    run_id: str,
    report: dict[str, Any],
    trace: list[dict[str, Any]],
    skill_versions: list[str] | list[dict[str, Any]] | dict[str, Any],
    llm_events: list[dict[str, Any]],
) -> dict[str, Any]:
    report_text = dumps_json(report)
    prompt_hash_source = [event.get("prompt_hash") for event in llm_events if event.get("prompt_hash")]
    aggregate_prompt_hash = hashlib.sha256(",".join(sorted(set(prompt_hash_source))).encode("utf-8")).hexdigest()

    latest_event = llm_events[-1] if llm_events else {}
    model_name = (
        latest_event.get("model_name")
        or latest_event.get("model")
        or "deepseek-v4-flash"
    )
    if latest_event and not latest_event.get("model_version"):
        logger.warning("audit payload fallback: llm event missing model_version for run_id=%s", run_id)
    model_version = latest_event.get("model_version") or latest_event.get("model_id") or "phase1-mvp"
    llm_mode = latest_event.get("llm_mode") if latest_event else None
    if llm_mode:
        model_version = f"{model_version}|{llm_mode}"
    return {
        "run_id": run_id,
        "skill_version_bundle": _normalize_skill_version_bundle(skill_versions),
        "kb_snapshot_id": "kb_snapshot_current",
        "model_name": model_name,
        "model_version": model_version,
        "prompt_hash": aggregate_prompt_hash,
        "retrieval_trace": trace,
        "final_report_hash": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
    }


def _normalize_skill_version_bundle(
    skill_versions: list[str] | list[dict[str, Any]] | dict[str, Any],
) -> list[str] | list[dict[str, Any]] | dict[str, Any]:
    """Keep legacy string-list audit payloads while accepting structured v1 snapshots."""
    if isinstance(skill_versions, dict):
        return skill_versions
    if not isinstance(skill_versions, list):
        return []
    normalized: list[str] | list[dict[str, Any]]
    if all(isinstance(item, dict) for item in skill_versions):
        normalized = [dict(item) for item in skill_versions]
    else:
        normalized = [str(item) for item in skill_versions if item is not None]
    return normalized
