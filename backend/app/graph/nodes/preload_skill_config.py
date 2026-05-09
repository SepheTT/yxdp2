from __future__ import annotations

from typing import Any

from app.graph.state import GraphState


def _block(state: GraphState, *, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {
        "node": "preload_skill_config",
        "message": message,
        "error_type": message,
    }
    error.update(extra)
    state.setdefault("errors", []).append(error)
    return state


def preload_skill_config(state: GraphState) -> GraphState:
    """Preload immutable skill config from selected_skills_json snapshot only.

    This node intentionally does not read the database. PR5 wires it into the
    clinical_table_batch topology; PR4 keeps the snapshot-only contract testable.
    """
    selected_skills = state.get("selected_skills") or []
    if not selected_skills:
        return _block(state, message="no_selected_skills")

    primary = selected_skills[0]
    if not isinstance(primary, dict):
        return _block(state, message="snapshot_v1_required", actual_version="v0")

    actual_version = primary.get("snapshot_schema_version") or "v0"
    if actual_version != "v1":
        return _block(state, message="snapshot_v1_required", actual_version=str(actual_version))

    product_id = str(primary.get("product_id") or "").strip()
    if not product_id:
        return _block(state, message="snapshot_product_id_missing")

    runtime_adapter = str(primary.get("runtime_adapter") or "").strip()
    if not runtime_adapter:
        return _block(state, message="snapshot_runtime_adapter_missing")

    bundle_snapshot = primary.get("authoring_bundle_snapshot")
    if not isinstance(bundle_snapshot, dict) or not bundle_snapshot:
        return _block(state, message="authoring_bundle_snapshot_missing")

    if not isinstance(bundle_snapshot.get("launch_contract"), dict) or not bundle_snapshot.get("launch_contract"):
        return _block(state, message="launch_contract_missing")

    if runtime_adapter == "clinical_table_batch" and not isinstance(bundle_snapshot.get("parser_preset"), dict):
        return _block(state, message="parser_preset_missing_for_table_batch")

    state["preloaded_skill_config"] = bundle_snapshot
    state["launch_contract"] = bundle_snapshot["launch_contract"]
    state["product_id"] = product_id
    state["runtime_adapter"] = runtime_adapter
    return state
