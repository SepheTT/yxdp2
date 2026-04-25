from __future__ import annotations

import json
import traceback
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.graph.state import GraphState
from app.qc_rules.loader import load_active_catalog
from app.qc_rules.shadow_evaluator import evaluate_shadow_catalog


def _sidecar_path(review_run_id: str) -> Path:
    settings = get_settings()
    return settings.storage_root / "qc_catalog_shadow" / f"{review_run_id}.json"


def _write_sidecar(payload: dict[str, Any]) -> None:
    review_run_id = str(payload.get("review_run_id") or "").strip()
    if not review_run_id:
        return
    path = _sidecar_path(review_run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def _failure_warning(exc: Exception) -> dict[str, str]:
    return {
        "kind": "catalog_shadow_failure",
        "message": str(exc),
        "exception_type": type(exc).__name__,
        "traceback": traceback.format_exc(),
    }


def _copy_verifier_warnings_to_state(state: GraphState, payload: dict[str, Any]) -> None:
    verifier_warnings = [
        warning
        for warning in payload.get("warnings") or []
        if isinstance(warning, dict) and warning.get("kind") == "catalog_verifier_failure"
    ]
    if verifier_warnings:
        state.setdefault("warnings", []).extend(verifier_warnings)


def evaluate_catalog_shadow(state: GraphState) -> GraphState:
    if get_settings().chart_qc_catalog_shadow_eval != "shadow_run":
        return state

    try:
        catalog = load_active_catalog(include_inactive=True)
        payload = evaluate_shadow_catalog(state, catalog)
        _write_sidecar(payload)
        _copy_verifier_warnings_to_state(state, payload)
        state["catalog_shadow"] = payload
        return state
    except Exception as exc:  # noqa: BLE001 - shadow failures must be soft
        state.setdefault("warnings", []).append(_failure_warning(exc))
        return state
