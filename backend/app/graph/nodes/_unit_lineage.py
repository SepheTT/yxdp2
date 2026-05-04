from __future__ import annotations

from typing import Any


_CHART_QC_V2_CONTRACT = "chart_qc_inpatient_v2"
_LEGACY_WARNING_TYPE = "legacy_source_unit_lineage_compat"


def _warn_legacy_lineage(state: dict[str, Any] | None) -> None:
    if not isinstance(state, dict):
        return
    warnings = state.setdefault("warnings", [])
    if not isinstance(warnings, list):
        return
    if any(isinstance(item, dict) and item.get("type") == _LEGACY_WARNING_TYPE for item in warnings):
        return
    warnings.append(
        {
            "node": "record_unit_lineage",
            "type": _LEGACY_WARNING_TYPE,
            "message": "legacy chart_qc lineage wrote _source_unit compatibility fields",
        }
    )


def record_unit_lineage(
    state: dict[str, Any] | None,
    finding: dict[str, Any],
    unit_id: str,
    unit_idx: int | None = None,
) -> dict[str, Any]:
    """Attach reasoning-unit lineage without leaking legacy evidence bypass fields into v2."""

    facts_contract_id = str((state or {}).get("facts_contract_id") or "").strip()
    if facts_contract_id == _CHART_QC_V2_CONTRACT:
        payload = finding.get("payload_json")
        if not isinstance(payload, dict):
            payload = {}
        metadata = payload.get("metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        metadata["unit_lineage"] = {
            "unit_id": str(unit_id or "").strip(),
            "unit_idx": unit_idx,
        }
        payload["metadata"] = metadata
        finding["payload_json"] = payload
        finding.pop("_source_unit", None)
        finding.pop("_source_unit_idx", None)
        return finding

    finding["_source_unit"] = unit_id
    if unit_idx is not None:
        finding["_source_unit_idx"] = unit_idx
    _warn_legacy_lineage(state)
    return finding


__all__ = ["record_unit_lineage"]
