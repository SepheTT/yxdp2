from __future__ import annotations

from typing import Any

BLOCK_NARRATIVE = "narrative"
BLOCK_TABLE = "table"
BLOCK_STRUCTURED_FIELDS = "structured_fields"
BLOCK_RECOMMENDATION_LIST = "recommendation_list"

SUPPORTED_BLOCK_TYPES = {
    BLOCK_NARRATIVE,
    BLOCK_TABLE,
    BLOCK_STRUCTURED_FIELDS,
    BLOCK_RECOMMENDATION_LIST,
}


def section(
    section_id: str,
    title: str,
    block_type: str,
    *,
    required: bool = True,
    columns: list[dict[str, str]] | None = None,
    fields: list[dict[str, str]] | None = None,
    instructions: str = "",
) -> dict[str, Any]:
    if block_type not in SUPPORTED_BLOCK_TYPES:
        raise ValueError(f"unsupported block_type: {block_type}")
    item: dict[str, Any] = {
        "section_id": section_id,
        "title": title,
        "block_type": block_type,
        "required": required,
        "instructions": instructions,
    }
    if columns:
        item["columns"] = columns
    if fields:
        item["fields"] = fields
    return item


def blueprint(
    *,
    artifact_kind: str,
    title: str,
    description: str,
    sections: list[dict[str, Any]],
    version: int = 1,
) -> dict[str, Any]:
    return {
        "blueprint_id": artifact_kind,
        "blueprint_version": version,
        "artifact_kind": artifact_kind,
        "title": title,
        "description": description,
        "sections": sections,
        "generation_strategy": "default_llm",
    }
