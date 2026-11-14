"""Typed, fail-closed visual table candidates.

The model only transcribes a candidate.  Deterministic code validates matrix
geometry and key clinical tokens before any caller may promote it into the
canonical Document IR.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from copy import deepcopy
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.llm.client import LLMClient
from app.services.llm_registry_service import DOCUMENT_VISUAL_TABLE_TASK, ResolvedProvider


VISUAL_TABLE_TASK = DOCUMENT_VISUAL_TABLE_TASK
VISUAL_TABLE_CONTRACT = "document_visual_table/v1"
VisualCoordinate = Annotated[float, Field(ge=0, le=1000)]


class VisualTableError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _validate_bbox(value: list[float] | None) -> list[float] | None:
    if value is None:
        return None
    if len(value) != 4 or value[0] >= value[2] or value[1] >= value[3]:
        raise ValueError("visual_bbox_invalid")
    return value


def _parse_json_list(value: Any) -> Any:
    """Accept a provider's JSON-stringified array without changing semantics."""
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value.strip())
    except json.JSONDecodeError as exc:
        raise ValueError("visual_json_list_invalid") from exc
    if not isinstance(parsed, list):
        raise ValueError("visual_json_list_invalid")
    return parsed


class VisualTextRegion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8000)
    bbox: list[VisualCoordinate] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("bbox")
    @classmethod
    def validate_bbox(cls, value: list[float] | None) -> list[float] | None:
        return _validate_bbox(value)


class VisualTableCellCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_index: int = Field(ge=1, le=500)
    column_index: int = Field(ge=1, le=50)
    text: str = Field(default="", max_length=8000)
    rowspan: int = Field(default=1, ge=1, le=500)
    colspan: int = Field(default=1, ge=1, le=50)
    is_header: bool = False
    bbox: list[VisualCoordinate] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("bbox")
    @classmethod
    def validate_bbox(cls, value: list[float] | None) -> list[float] | None:
        return _validate_bbox(value)


class VisualTableFootnoteCandidate(VisualTextRegion):
    scope: Literal["table", "row", "cell", "unknown"] = "unknown"
    row_index: int | None = Field(default=None, ge=1, le=500)
    column_index: int | None = Field(default=None, ge=1, le=50)

    @model_validator(mode="after")
    def validate_scope_coordinates(self) -> "VisualTableFootnoteCandidate":
        if self.scope == "row" and self.row_index is None:
            raise ValueError("visual_footnote_row_missing")
        if self.scope == "cell" and (self.row_index is None or self.column_index is None):
            raise ValueError("visual_footnote_cell_missing")
        return self


class VisualKeyTokenCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    raw_text: str = Field(min_length=1, max_length=200)
    kind: Literal["number", "operator", "unit", "time", "term", "footnote_marker"]
    bbox: list[VisualCoordinate] | None = Field(default=None, min_length=4, max_length=4)

    @field_validator("bbox")
    @classmethod
    def validate_bbox(cls, value: list[float] | None) -> list[float] | None:
        return _validate_bbox(value)


class VisualTableCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Protocol identity is host-owned; a supplied conflicting value still fails.
    contract_version: Literal[VISUAL_TABLE_CONTRACT] = VISUAL_TABLE_CONTRACT
    structure_kind: Literal["table", "not_table", "multiple_tables"]
    caption: list[VisualTextRegion] = Field(default_factory=list, max_length=20)
    row_count: int = Field(default=0, ge=0, le=500)
    column_count: int = Field(default=0, ge=0, le=50)
    cells: list[VisualTableCellCandidate] = Field(default_factory=list, max_length=4000)
    footnotes: list[VisualTableFootnoteCandidate] = Field(default_factory=list, max_length=100)
    key_tokens: list[VisualKeyTokenCandidate] = Field(default_factory=list, max_length=1000)
    needs_human_review: bool = False
    ambiguities: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("caption", "cells", "footnotes", "key_tokens", "ambiguities", mode="before")
    @classmethod
    def parse_provider_json_lists(cls, value: Any) -> Any:
        return _parse_json_list(value)

    @model_validator(mode="after")
    def validate_table_shape(self) -> "VisualTableCandidate":
        if self.structure_kind == "table":
            if not self.cells or self.row_count < 1 or self.column_count < 1:
                raise ValueError("visual_table_empty")
        elif self.cells:
            raise ValueError("visual_non_table_has_cells")
        return self


_KEY_TOKEN_PATTERN = re.compile(
    r"(?:≥|≤|>|<|±)|"
    r"(?:(?<![A-Za-z])\d+(?:[.,]\d+)?(?:\s*[~～\-–—]\s*\d+(?:[.,]\d+)?)?)|"
    r"(?:%|％)|"
    r"(?:mmol\s*/\s*L|g\s*/\s*L|mg\s*(?:/|·)\s*d(?:\^-?1|⁻¹)?|"
    r"mg|μmol\s*/\s*L|µmol\s*/\s*L|(?<![A-Za-z])h(?![A-Za-z])|"
    r"(?<![A-Za-z])d(?![A-Za-z])|周|岁|次\s*/\s*d|"
    r"×\s*10(?:\^?\{?[−-]?\d+\}?|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+)\s*(?:·|/)?\s*L(?:\^?[−-]?1|⁻¹)?)",
    re.IGNORECASE,
)


def normalize_exact_text(value: Any) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    normalized = normalized.replace("\u00a0", " ").replace("−", "-")
    return re.sub(r"\s+", "", normalized).casefold()


def extract_key_tokens(value: Any) -> list[str]:
    """Return an ordered token sequence without erasing clinical operators."""
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    return [normalize_exact_text(match.group(0)) for match in _KEY_TOKEN_PATTERN.finditer(normalized)]


_PARALLEL_LEFT_LINE = re.compile(r"^(?:或|\(?\d+[)）.]|[一二三四五六七八九十]+[、.])")
_PARALLEL_RIGHT_LINE = re.compile(r"^(?:≥|≤|>|<|±|\d)")


def normalize_visual_table_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    """Split an unbordered two-column row only when both sides encode parallel lines.

    This is intentionally narrow: ordinary wrapped prose is left untouched.  A
    split is allowed only when every left line carries an explicit alternative
    or list marker and every right line begins with a numeric/operator value.
    """
    normalized = deepcopy(candidate)
    if str(normalized.get("structure_kind") or "") != "table":
        return normalized
    cells = [dict(cell) for cell in normalized.get("cells") or []]
    declared_row_count = int(normalized.get("row_count") or 0)
    declared_column_count = int(normalized.get("column_count") or 0)
    max_row = max(
        (int(cell.get("row_index") or 0) + max(1, int(cell.get("rowspan") or 1)) - 1 for cell in cells),
        default=0,
    )
    max_column = max(
        (int(cell.get("column_index") or 0) + max(1, int(cell.get("colspan") or 1)) - 1 for cell in cells),
        default=0,
    )
    if max_row:
        normalized["row_count"] = max_row
    if max_column:
        normalized["column_count"] = max_column
    dimension_ambiguities: list[str] = []
    if declared_row_count and max_row and declared_row_count != max_row:
        dimension_ambiguities.append(
            f"declared_row_count_mismatch:{declared_row_count}:{max_row}"
        )
    if declared_column_count and max_column and declared_column_count != max_column:
        dimension_ambiguities.append(
            f"declared_column_count_mismatch:{declared_column_count}:{max_column}"
        )
    if dimension_ambiguities:
        normalized["needs_human_review"] = True
        normalized["ambiguities"] = sorted(
            set([str(value) for value in normalized.get("ambiguities") or []] + dimension_ambiguities)
        )
    if int(normalized.get("column_count") or 0) != 2:
        return normalized
    by_row: dict[int, list[dict[str, Any]]] = {}
    for cell in cells:
        by_row.setdefault(int(cell.get("row_index") or 0), []).append(cell)
    split_rows: dict[int, tuple[list[str], list[str]]] = {}
    for row_index, row_cells in by_row.items():
        origins = sorted(row_cells, key=lambda item: int(item.get("column_index") or 0))
        if len(origins) != 2 or any(int(item.get("rowspan") or 1) != 1 or int(item.get("colspan") or 1) != 1 for item in origins):
            continue
        left = [part.strip() for part in str(origins[0].get("text") or "").splitlines() if part.strip()]
        right = [part.strip() for part in str(origins[1].get("text") or "").splitlines() if part.strip()]
        if (
            len(left) == len(right)
            and len(left) > 1
            and all(_PARALLEL_LEFT_LINE.match(part) for part in left)
            and all(_PARALLEL_RIGHT_LINE.match(part) for part in right)
        ):
            split_rows[row_index] = (left, right)
    rebuilt: list[dict[str, Any]] = []
    offset = 0
    for row_index in sorted(by_row):
        row_cells = sorted(by_row[row_index], key=lambda item: int(item.get("column_index") or 0))
        split = split_rows.get(row_index)
        if not split:
            for cell in row_cells:
                cell["row_index"] = row_index + offset
                rebuilt.append(cell)
            continue
        left_parts, right_parts = split
        left_cell, right_cell = row_cells
        for part_index, (left_text, right_text) in enumerate(zip(left_parts, right_parts)):
            left_part = dict(left_cell)
            right_part = dict(right_cell)
            left_part.update({"row_index": row_index + offset + part_index, "text": left_text})
            right_part.update({"row_index": row_index + offset + part_index, "text": right_text})
            rebuilt.extend([left_part, right_part])
        offset += len(left_parts) - 1
    normalized["cells"] = rebuilt
    normalized["row_count"] = int(normalized.get("row_count") or 0) + offset
    if split_rows:
        normalized["needs_human_review"] = True
        ambiguities = list(normalized.get("ambiguities") or [])
        ambiguities.extend(f"parallel_line_row_split:{row}" for row in sorted(split_rows))
        normalized["ambiguities"] = sorted(set(ambiguities))
    cells = rebuilt

    occupied: set[tuple[int, int]] = set()
    for cell in cells:
        start_row = int(cell.get("row_index") or 0)
        start_column = int(cell.get("column_index") or 0)
        for row in range(start_row, start_row + max(1, int(cell.get("rowspan") or 1))):
            for column in range(start_column, start_column + max(1, int(cell.get("colspan") or 1))):
                occupied.add((row, column))
    filled_missing_slots = 0
    for row in range(1, int(normalized.get("row_count") or 0) + 1):
        for column in range(1, int(normalized.get("column_count") or 0) + 1):
            if (row, column) not in occupied:
                filled_missing_slots += 1
                cells.append(
                    {
                        "row_index": row,
                        "column_index": column,
                        "text": "",
                        "rowspan": 1,
                        "colspan": 1,
                        "is_header": False,
                        "bbox": None,
                    }
                )
    if filled_missing_slots:
        normalized["needs_human_review"] = True
        normalized["ambiguities"] = sorted(
            set(
                [str(value) for value in normalized.get("ambiguities") or []]
                + [f"filled_missing_slots:{filled_missing_slots}"]
            )
        )
    normalized["cells"] = sorted(
        cells,
        key=lambda item: (int(item.get("row_index") or 0), int(item.get("column_index") or 0)),
    )
    return normalized


def validate_visual_table_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    parsed = VisualTableCandidate.model_validate(candidate)
    if parsed.structure_kind != "table":
        return {"valid": False, "errors": ["visual_not_table"], "key_tokens": []}

    occupied: dict[tuple[int, int], tuple[int, int]] = {}
    errors: set[str] = set()
    for cell in parsed.cells:
        if cell.row_index + cell.rowspan - 1 > parsed.row_count:
            errors.add("visual_table_rowspan_out_of_bounds")
        if cell.column_index + cell.colspan - 1 > parsed.column_count:
            errors.add("visual_table_colspan_out_of_bounds")
        for row in range(cell.row_index, cell.row_index + cell.rowspan):
            for column in range(cell.column_index, cell.column_index + cell.colspan):
                coordinate = (row, column)
                if coordinate in occupied:
                    errors.add("visual_table_span_overlap")
                occupied[coordinate] = (cell.row_index, cell.column_index)
    expected = parsed.row_count * parsed.column_count
    if len(occupied) != expected:
        errors.add("visual_table_slot_missing")

    source_texts = [region.text for region in parsed.caption]
    source_texts.extend(cell.text for cell in parsed.cells)
    source_texts.extend(note.text for note in parsed.footnotes)
    deterministic_tokens = extract_key_tokens("\n".join(source_texts))
    declared_tokens = [normalize_exact_text(token.raw_text) for token in parsed.key_tokens]
    declared_atomic_tokens = [
        atomic
        for token in parsed.key_tokens
        for atomic in extract_key_tokens(token.raw_text)
    ]
    required_counts = Counter(deterministic_tokens)
    declared_counts = Counter(declared_atomic_tokens)
    missing_declared = list((required_counts - declared_counts).elements())
    return {
        "valid": not errors,
        "errors": sorted(errors),
        "key_tokens": deterministic_tokens,
        "declared_key_tokens": declared_tokens,
        "declared_atomic_key_tokens": declared_atomic_tokens,
        "missing_declared_key_tokens": missing_declared,
        "warnings": ["visual_table_key_token_inventory_incomplete"] if missing_declared else [],
    }


def extract_visual_table(
    *,
    image_bytes: bytes,
    image_mime_type: str,
    source_context: dict[str, Any],
    resolved: ResolvedProvider,
    client: LLMClient | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    image_hash = "sha256:" + hashlib.sha256(image_bytes).hexdigest()
    payload, receipt = (client or LLMClient()).call_structured_multimodal_exact(
        task_name=VISUAL_TABLE_TASK,
        context={
            **source_context,
            "image_coordinate_space": "crop_normalized_1000",
            "asset_hash": image_hash,
        },
        image_bytes=image_bytes,
        image_mime_type=image_mime_type,
        output_model=VisualTableCandidate,
        resolved=resolved,
        source_context={
            **source_context,
            "source_kind": str(source_context.get("source_kind") or "document_distillation"),
            "asset_hash": image_hash,
        },
        structured_tool_name="submit_document_visual_table_v1",
    )
    if str(receipt.get("asset_hash") or "") != image_hash:
        raise VisualTableError("visual_asset_hash_mismatch")
    normalized = normalize_visual_table_candidate(payload)
    validation = validate_visual_table_candidate(normalized)
    return normalized, {**receipt, "validation": validation}
