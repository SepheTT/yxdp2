from __future__ import annotations

from typing import Any


TABLE_KNOWLEDGE_TYPES = {
    "table_fact",
    "drug_recommendation_matrix",
    "drug_adverse_reaction_matrix",
    "drug_interaction_matrix",
    "synergy_evidence_matrix",
    "population_specific_recommendation",
}


def normalize_table_knowledge_item(
    *,
    item_type: str,
    normalized_payload: dict[str, Any],
    source_refs: list[dict[str, Any]],
) -> tuple[str, dict[str, Any], str | None]:
    table_refs = [ref for ref in source_refs if str(ref.get("source_type") or "").startswith("document_table_")]
    requested_type = str(item_type or "").strip()
    payload = dict(normalized_payload or {})
    table_knowledge_type = requested_type if requested_type in TABLE_KNOWLEDGE_TYPES else str(payload.get("table_knowledge_type") or "")
    if table_refs and not table_knowledge_type:
        table_knowledge_type = "table_fact"
    if table_knowledge_type and table_knowledge_type not in TABLE_KNOWLEDGE_TYPES:
        raise ValueError("table_knowledge_type_invalid")
    if requested_type in TABLE_KNOWLEDGE_TYPES:
        item_type = "recommendation" if requested_type in {"drug_recommendation_matrix", "population_specific_recommendation"} else "evidence_summary"
    if table_knowledge_type:
        if not table_refs:
            raise ValueError("table_knowledge_source_ref_required")
        for ref in table_refs:
            if not ref.get("parse_run_id") or not ref.get("table_id"):
                raise ValueError("table_knowledge_source_ref_incomplete")
            if ref.get("source_type") == "document_table_footnote":
                if not ref.get("footnote_id"):
                    raise ValueError("table_knowledge_footnote_ref_incomplete")
            elif ref.get("source_type") == "document_table_caption":
                if not ref.get("caption_id"):
                    raise ValueError("table_knowledge_caption_ref_incomplete")
            elif not ref.get("row_id") and not ref.get("cell_ids"):
                raise ValueError("table_knowledge_row_or_cell_required")
        payload["table_knowledge_type"] = table_knowledge_type
        payload["table_source"] = {
            "parse_run_id": table_refs[0].get("parse_run_id"),
            "table_id": table_refs[0].get("table_id"),
            "row_ids": sorted({str(ref.get("row_id")) for ref in table_refs if ref.get("row_id")}),
            "cell_ids": sorted({str(cell_id) for ref in table_refs for cell_id in ref.get("cell_ids") or []}),
            "caption_ids": sorted({str(ref.get("caption_id")) for ref in table_refs if ref.get("caption_id")}),
            "footnote_ids": sorted({str(ref.get("footnote_id")) for ref in table_refs if ref.get("footnote_id")}),
        }
    return item_type, payload, table_knowledge_type or None
