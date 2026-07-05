from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.asset_loader import (
    AssetLoadError,
    load_published_asset_for_skill,
)
from app.skills_runtime.prescription_review_engine.engine import REVIEW_TYPE, run_ppi_rule_engine


def _block(state: GraphState, *, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {
        "node": "run_prescription_review_engine",
        "message": message,
        "error_type": message,
    }
    error.update(extra)
    state.setdefault("errors", []).append(error)
    return state


def _asset_mode_review_types(state: GraphState) -> list[str]:
    meta_bundle = state.get("skill_meta_bundle") or {}
    review_types = state.get("review_types") or []
    result: list[str] = []
    for review_type in review_types:
        meta = meta_bundle.get(str(review_type)) if isinstance(meta_bundle, dict) else None
        if isinstance(meta, dict) and str(meta.get("asset_source_mode") or "").strip() == "asset":
            result.append(str(review_type))
    return result


def _attach_asset_source_to_audit_bundle(state: GraphState, review_type: str, asset_source: dict[str, str]) -> None:
    bundle = state.get("skill_version_bundle")
    if not isinstance(bundle, list):
        return
    for item in bundle:
        if isinstance(item, dict) and str(item.get("review_type") or "") == review_type:
            item["asset_source"] = dict(asset_source)
            return


def _prepare_asset_mode(state: GraphState, conn) -> GraphState | None:
    asset_review_types = _asset_mode_review_types(state)
    if not asset_review_types:
        return None
    if len(asset_review_types) != 1 or asset_review_types[0] != REVIEW_TYPE:
        return _block(
            state,
            message="asset_mode_requires_single_review_type",
            error_stage="asset_mode",
            review_types=asset_review_types,
        )
    if conn is None:
        return _block(
            state,
            message="asset_mode_requires_db_connection",
            error_stage="asset_load",
        )
    meta = (state.get("skill_meta_bundle") or {}).get(REVIEW_TYPE) or {}
    skill_id = str(meta.get("skill_id") or "").strip()
    if not skill_id:
        return _block(
            state,
            message="asset_mode_skill_id_missing",
            error_stage="asset_load",
        )
    try:
        asset = load_published_asset_for_skill(conn, skill_id)
    except AssetLoadError as exc:
        return _block(
            state,
            message="asset_load_failed",
            error_stage="asset_load",
            detail=str(exc)[:240],
        )
    state["asset_rule_source"] = asset.to_state_dict()
    _attach_asset_source_to_audit_bundle(state, REVIEW_TYPE, asset.audit_source())
    for warning in asset.warnings:
        state.setdefault("warnings", []).append(
            {
                "node": "run_prescription_review_engine",
                "type": warning,
                "review_type": REVIEW_TYPE,
                "collection_id": asset.collection_id,
            }
        )
    return None


def run_prescription_review_engine(state: GraphState, conn=None) -> GraphState:
    """Run deterministic PPI table-batch rule screening."""
    table_patient_facts = state.get("table_patient_facts") or []
    if not table_patient_facts:
        return _block(state, message="table_patient_facts_missing")

    blocked = _prepare_asset_mode(state, conn)
    if blocked is not None:
        return blocked

    try:
        findings, summary = run_ppi_rule_engine(state)
    except Exception as exc:  # noqa: BLE001 - graph node must fail closed
        return _block(
            state,
            message="prescription_review_engine_failed",
            detail=f"{type(exc).__name__}: {str(exc)[:180]}",
        )

    state["findings"] = findings
    state["per_patient_summary"] = summary
    return state
