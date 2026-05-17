from __future__ import annotations

from typing import Any

from app.services.chart_asset_populator import populate_chart_assets as _populate_chart_assets
from app.graph.state import GraphState


def populate_chart_assets(state: GraphState, conn: Any) -> GraphState:
    if state.get("runtime_adapter") == "clinical_table_batch":
        return state
    if not state.get("document_sections_bundle"):
        state.setdefault("qc_verifier_context", {})
        return state
    return _populate_chart_assets(conn, state)
