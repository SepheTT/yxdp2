from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.services.chart_asset_populator import populate_chart_assets as _populate_chart_assets


def _is_chart_qc_state(state: GraphState) -> bool:
    review_types = [str(item or "") for item in state.get("review_types") or []]
    if any("chart_qc" in item for item in review_types):
        return True
    meta_bundle = state.get("skill_meta_bundle") or {}
    if not isinstance(meta_bundle, dict):
        return False
    for meta in meta_bundle.values():
        if not isinstance(meta, dict):
            continue
        capability_type = str(meta.get("capability_type") or "")
        applicable_review_type = str(meta.get("applicable_review_type") or "")
        if capability_type == "chart_qc" or "chart_qc" in applicable_review_type:
            return True
    return False


def populate_chart_assets(state: GraphState, conn: Any) -> GraphState:
    if not state.get("document_sections_bundle") or not _is_chart_qc_state(state):
        state.setdefault("qc_verifier_context", {})
        return state
    return _populate_chart_assets(conn, state)
