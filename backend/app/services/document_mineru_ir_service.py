from __future__ import annotations

import hashlib
import re
import unicodedata
from html.parser import HTMLParser
from typing import Any

from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_structure_contract import CELL_PARSE_UNKNOWN, CELL_SOURCE_BLANK, CELL_SOURCE_VALUE


MINERU_STRUCTURED_SCHEMA_VERSION = "mineru_structured_content/v1"
_HEADER_TYPES = {"header", "page_header"}
_FOOTER_TYPES = {"footer", "page_footer", "page_number"}


def _stable_id(prefix: str, payload: Any, *, length: int = 24) -> str:
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def _normalize_text(value: Any) -> str:
    return re.sub(r"[ \t]+\n", "\n", str(value or "").replace("\r\n", "\n").replace("\r", "\n")).strip()


def _semantic_text_key(value: Any) -> str:
    return re.sub(r"\s+", "", _normalize_text(value)).casefold()


def _positive_int(value: Any, *, default: int = 1) -> int:
    try:
        return max(1, int(str(value)))
    except (TypeError, ValueError):
        return default


class _TableHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[dict[str, Any]]] = []
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            attrs_by_name = {str(key).lower(): value for key, value in attrs if key}
            self._cell = {
                "is_header": tag == "th",
                "rowspan": _positive_int(attrs_by_name.get("rowspan")),
                "colspan": _positive_int(attrs_by_name.get("colspan")),
            }
            self._parts = []
        elif self._cell is not None and tag in {"br", "p", "div"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._cell["text"] = re.sub(r"\s+", " ", "".join(self._parts)).strip()
            self._row.append(self._cell)
            self._cell = None
            self._parts = []
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None


def parse_html_table_cells(html: str) -> list[dict[str, Any]]:
    parser = _TableHtmlParser()
    try:
        parser.feed(str(html or ""))
        parser.close()
    except (ValueError, TypeError):
        return []
    cells: list[dict[str, Any]] = []
    occupied: set[tuple[int, int]] = set()
    for row_index, row in enumerate(parser.rows, start=1):
        column_index = 1
        for raw in row:
            while (row_index, column_index) in occupied:
                column_index += 1
            rowspan = _positive_int(raw.get("rowspan"))
            colspan = _positive_int(raw.get("colspan"))
            for occupied_row in range(row_index, row_index + rowspan):
                for occupied_column in range(column_index, column_index + colspan):
                    occupied.add((occupied_row, occupied_column))
            cells.append(
                {
                    "row_index": row_index,
                    "column_index": column_index,
                    "rowspan": rowspan,
                    "colspan": colspan,
                    "is_header": bool(raw.get("is_header")),
                    "text": _normalize_text(raw.get("text")),
                    "cell_value_state": (
                        CELL_SOURCE_VALUE if _normalize_text(raw.get("text")) else CELL_SOURCE_BLANK
                    ),
                }
            )
            column_index += colspan
    return cells


def promote_captioned_td_header_rows(
    table_cells: list[dict[str, Any]],
    caption: list[str],
) -> list[int]:
    """Promote a complete leading td-only header band from a numbered MinerU table."""
    if not table_cells or any(cell.get("is_header") for cell in table_cells):
        return []
    caption_text = " ".join(_normalize_text(value) for value in caption)
    if not re.search(r"(?:表\s*\d+|table\s*\d+)", caption_text, flags=re.IGNORECASE):
        return []

    row_indexes = sorted({int(cell.get("row_index") or 0) for cell in table_cells})
    column_count = max(
        (
            int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1) - 1
            for cell in table_cells
        ),
        default=0,
    )
    if len(row_indexes) < 2 or row_indexes[0] != 1 or column_count < 2:
        return []

    first_row = [cell for cell in table_cells if int(cell.get("row_index") or 0) == 1]
    if not first_row or any(not _normalize_text(cell.get("text")) for cell in first_row):
        return []
    first_row_columns = {
        column
        for cell in first_row
        for column in range(
            int(cell.get("column_index") or 0),
            int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1),
        )
    }
    if first_row_columns != set(range(1, column_count + 1)):
        return []

    header_depth = max(
        1,
        max((int(cell.get("rowspan") or 1) for cell in first_row), default=1),
        2 if any(int(cell.get("colspan") or 1) > 1 for cell in first_row) else 1,
    )
    if header_depth >= max(row_indexes):
        return []

    full_columns = set(range(1, column_count + 1))
    for header_row in range(1, header_depth + 1):
        active_cells = [
            cell
            for cell in table_cells
            if int(cell.get("row_index") or 0) <= header_row
            < int(cell.get("row_index") or 0) + int(cell.get("rowspan") or 1)
        ]
        covered_columns = {
            column
            for cell in active_cells
            for column in range(
                int(cell.get("column_index") or 0),
                int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1),
            )
        }
        starting_cells = [
            cell for cell in active_cells if int(cell.get("row_index") or 0) == header_row
        ]
        if covered_columns != full_columns or any(
            not _normalize_text(cell.get("text")) for cell in starting_cells
        ):
            return []

    promoted_rows = list(range(1, header_depth + 1))
    for cell in table_cells:
        if int(cell.get("row_index") or 0) in promoted_rows:
            cell["is_header"] = True
    return promoted_rows


def parse_markdown_table_cells(markdown: str) -> list[dict[str, Any]]:
    rows: list[list[str]] = []
    for raw_line in str(markdown or "").splitlines():
        line = raw_line.strip()
        if line.count("|") < 2:
            continue
        values = [part.strip() for part in line.strip("|").split("|")]
        if values and all(re.fullmatch(r":?-{3,}:?", value.replace(" ", "")) for value in values):
            continue
        rows.append(values)
    if len(rows) < 2:
        return []
    return [
        {
            "row_index": row_index,
            "column_index": column_index,
            "rowspan": 1,
            "colspan": 1,
            "is_header": row_index == 1,
            "text": _normalize_text(value),
            # Markdown has no explicit source-cell boundary for an empty
            # value, so an empty token remains unknown. Non-empty values are
            # still safe source values.
            "cell_value_state": CELL_SOURCE_VALUE if _normalize_text(value) else CELL_PARSE_UNKNOWN,
        }
        for row_index, row in enumerate(rows, start=1)
        for column_index, value in enumerate(row, start=1)
    ]


def page_item_order_map(structured_content: dict[str, Any] | None) -> dict[tuple[int, str], int]:
    """Map every page item to its in-page order (IR v2 `page_order_index`).

    D4 rule 1/2: the anchor is the item's own position inside its page, taken
    from the parser when it supplies `order_index` and otherwise from the item's
    position in `pages[].items[]`. Tables read the *same* map, so a table can no
    longer be ordered by "which table it is in the document".
    """
    anchors: dict[tuple[int, str], int] = {}
    if not isinstance(structured_content, dict):
        return anchors
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if not isinstance(page_idx, int) or isinstance(page_idx, bool):
            continue
        items = page.get("items")
        if not isinstance(items, list):
            continue
        for position, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("item_id") or "")
            if not item_id:
                continue
            raw_order = item.get("order_index")
            order = (
                int(raw_order)
                if isinstance(raw_order, int) and not isinstance(raw_order, bool)
                else position
            )
            anchors.setdefault((int(page_idx), item_id), order)
    return anchors


def normalize_mineru_blocks(
    *,
    manifest: dict[str, Any],
    structured_content: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not isinstance(structured_content, dict):
        return []
    if structured_content.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
        return []
    blocks: list[dict[str, Any]] = []
    pages = structured_content.get("pages")
    if not isinstance(pages, list):
        return []
    page_anchors = page_item_order_map(structured_content)
    table_context_by_page: dict[int, set[str]] = {}
    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict) or not isinstance(table.get("page_idx"), int):
            continue
        content = table.get("content") if isinstance(table.get("content"), dict) else {}
        keys = {
            _semantic_text_key(value)
            for value in [*_string_list(content.get("caption")), *_string_list(content.get("footnote"))]
            if _semantic_text_key(value)
        }
        if keys:
            table_context_by_page.setdefault(int(table["page_idx"]), set()).update(keys)
    for page in pages:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        page_no = int(page_idx) + 1 if isinstance(page_idx, int) and page_idx >= 0 else None
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "unknown").strip().lower()
            if item_type == "table":
                continue
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            text = _normalize_text(content.get("text"))
            is_figure = item_type in {"image", "chart", "flowchart", "diagram"}
            if not text and not is_figure:
                continue
            item_page_idx = item.get("page_idx")
            item_page_no = int(item_page_idx) + 1 if isinstance(item_page_idx, int) and item_page_idx >= 0 else page_no
            effective_page_idx = item_page_idx if isinstance(item_page_idx, int) else page_idx
            if (
                item_type in {"text", "paragraph", "title", "section_title", "list", "list_item", "unknown"}
                and isinstance(effective_page_idx, int)
                and _semantic_text_key(text) in table_context_by_page.get(effective_page_idx, set())
            ):
                continue
            order_index = len(blocks) + 1
            bbox = item.get("bbox")
            item_id = str(item.get("item_id") or "")
            block_id = _stable_id(
                "dblock",
                [manifest.get("source_file_sha256"), item_id, item_page_no, item.get("order_index"), sha256_uri(text)],
            )
            source_ref = {
                "source_type": "mineru_document_block",
                "source_item_id": item_id,
                "page_no": item_page_no,
                "bbox": bbox,
                "bbox_space": "mineru_normalized_1000",
            }
            page_order_index = page_anchors.get(
                (int(effective_page_idx), item_id)
                if isinstance(effective_page_idx, int) and item_id
                else (-1, ""),
                order_index,
            )
            blocks.append(
                {
                    "block_id": block_id,
                    "source_block_id": item_id or None,
                    "page_no": item_page_no,
                    "order_index": order_index,
                    # IR v2 (D4): in-page anchor from the parser, plus the unit
                    # identity a downstream projection needs to stay stable.
                    "page_order_index": page_order_index,
                    "page_order_source": "parser_page_item",
                    "unit_kind": "block",
                    "source_item_id": item_id or None,
                    "bbox": bbox,
                    "bbox_space": "mineru_normalized_1000",
                    "block_kind": _mineru_block_kind(item_type),
                    "role_hint": (
                        "header"
                        if item_type in _HEADER_TYPES
                        else "footer"
                        if item_type in _FOOTER_TYPES
                        else "body"
                    ),
                    "locator": _block_locator(item_page_no, item.get("order_index"), bbox),
                    "text": text,
                    "text_hash": sha256_uri(text),
                    "block_hash": canonical_hash({"source_ref": source_ref, "text_hash": sha256_uri(text)}),
                    "source_ref": source_ref,
                    "figure_kind": item_type if is_figure else None,
                    "asset_ref": str(
                        item.get("asset_ref")
                        or content.get("image_source")
                        or content.get("src")
                        or ""
                    ),
                    "asset_hash": str(content.get("asset_hash") or ""),
                }
            )
    return blocks


def _mineru_block_kind(item_type: str) -> str:
    if item_type in {"title", "section_title"}:
        return "section_heading"
    if item_type in {"list", "list_item"}:
        return "list_item"
    if item_type in {"equation", "interline_equation"}:
        return "equation"
    if item_type in {"image", "chart", "flowchart", "diagram"}:
        return "figure"
    return "text_segment"


def _block_locator(page_no: int | None, order_index: Any, bbox: Any) -> str:
    parts = []
    if page_no is not None:
        parts.append(f"page:{page_no}")
    if order_index is not None:
        parts.append(f"item:{order_index}")
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        parts.append("bbox:" + ",".join(str(value) for value in bbox))
    return ";".join(parts)


def normalize_mineru_structured_content(
    *,
    manifest: dict[str, Any],
    structured_content: dict[str, Any] | None,
    raw_artifact_hash: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not isinstance(structured_content, dict):
        return [], []
    if structured_content.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
        return [], []
    fragments: list[dict[str, Any]] = []
    page_anchors = page_item_order_map(structured_content)
    for order_index, item in enumerate(structured_content.get("tables") or [], start=1):
        if not isinstance(item, dict):
            continue
        content = item.get("content") if isinstance(item.get("content"), dict) else {}
        html = str(content.get("html") or "")
        markdown = str(content.get("markdown") or content.get("text") or "")
        parsed_cells = parse_html_table_cells(html) or parse_markdown_table_cells(markdown)
        page_idx = item.get("page_idx")
        page_no = int(page_idx) + 1 if isinstance(page_idx, int) and page_idx >= 0 else None
        caption = _string_list(content.get("caption"))
        footnote = _string_list(content.get("footnote"))
        if html:
            promote_captioned_td_header_rows(parsed_cells, caption)
        fragment_key = [
            manifest.get("source_file_sha256"),
            item.get("item_id"),
            page_no,
            item.get("order_index", order_index),
            sha256_uri(html or markdown),
        ]
        fragments.append(
            {
                "fragment_id": _stable_id("dtable_fragment", fragment_key),
                "source_item_id": item.get("item_id"),
                "page_no": page_no,
                "page_idx_source": item.get("page_idx_source") or "unknown",
                "order_index": int(item.get("order_index") or order_index),
                # D4 rule 2: the table's in-page position is the page item's own
                # anchor, never "the Nth table of the document".
                "page_order_index": page_anchors.get(
                    (int(page_idx), str(item.get("item_id") or ""))
                    if isinstance(page_idx, int) and item.get("item_id")
                    else (-1, ""),
                    int(item.get("order_index") or order_index),
                ),
                "bbox": item.get("bbox"),
                "caption": caption,
                "footnote": footnote,
                "image_source": str(content.get("image_source") or ""),
                "table_type": str(content.get("table_type") or ""),
                "html_hash": sha256_uri(html) if html else "",
                "text_hash": sha256_uri(markdown) if markdown else "",
                "raw_artifact_hash": raw_artifact_hash,
                "cells": parsed_cells,
                "matrix_source_version": "v3",
                "needs_human_review": not parsed_cells or page_no is None or item.get("bbox") is None,
            }
        )
    return _merge_table_fragments(manifest, fragments)


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [_normalize_text(value)] if _normalize_text(value) else []
    if not isinstance(value, list):
        return []
    return [_normalize_text(part) for part in value if _normalize_text(part)]


def coverage_text_key(value: Any) -> str:
    """Normalize whitespace and Markdown cell separators without erasing clinical symbols."""
    normalized = unicodedata.normalize("NFKC", _normalize_text(value)).casefold()
    return "".join(character for character in normalized if not character.isspace() and character != "|")


def _content_coverage_fragments(item: dict[str, Any]) -> list[str]:
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    item_type = str(item.get("type") or "").strip().lower()
    html = str(content.get("html") or "")
    markdown = str(content.get("markdown") or content.get("text") or "")
    fragments = _string_list(content.get("caption"))
    if item_type == "table" or html:
        cells = parse_html_table_cells(html) or parse_markdown_table_cells(markdown)
        cell_texts = [
            str(cell.get("text") or "")
            for cell in cells
            if str(cell.get("text") or "").strip()
        ]
        if cell_texts:
            fragments.extend(cell_texts)
        elif markdown.strip():
            fragments.append(markdown)
    else:
        for key in ("text", "markdown"):
            value = content.get(key)
            if isinstance(value, str) and value.strip():
                fragments.append(value)
    fragments.extend(_string_list(content.get("footnote")))
    return fragments


def _coverage_order_index(item: dict[str, Any], default: int) -> int:
    value = item.get("order_index")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return default


def structured_text_coverage_by_page(
    structured_content: dict[str, Any] | None,
) -> dict[int, tuple[str, ...]]:
    """Return ordered structured fragment keys without erasing item or cell boundaries."""
    if not isinstance(structured_content, dict):
        return {}
    records: dict[int, list[tuple[int, str, int, str]]] = {}
    top_level_tables: dict[tuple[int, str], dict[str, Any]] = {}
    for position, table in enumerate(structured_content.get("tables") or [], start=1):
        if not isinstance(table, dict):
            continue
        page_idx = table.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        table_id = str(table.get("item_id") or f"top-table-{position}")
        top_level_tables[(page_idx, table_id)] = table

    consumed_table_contracts: set[tuple[int, str]] = set()
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        for position, item in enumerate(page.get("items") or [], start=1):
            if not isinstance(item, dict):
                continue
            item_page_idx = item.get("page_idx")
            effective_page_idx = (
                item_page_idx
                if isinstance(item_page_idx, int) and not isinstance(item_page_idx, bool)
                else page_idx
            )
            if effective_page_idx != page_idx:
                continue
            item_id = str(item.get("item_id") or f"page-item-{position}")
            coverage_item = item
            table_identity = (page_idx, item_id)
            if str(item.get("type") or "").strip().lower() == "table" and table_identity in top_level_tables:
                table_contract = top_level_tables[table_identity]
                page_content = item.get("content") if isinstance(item.get("content"), dict) else {}
                contract_content = (
                    table_contract.get("content")
                    if isinstance(table_contract.get("content"), dict)
                    else {}
                )
                coverage_item = {
                    **item,
                    **table_contract,
                    "content": {**page_content, **contract_content},
                }
                consumed_table_contracts.add(table_identity)
            order_index = _coverage_order_index(coverage_item, position)
            for fragment_index, fragment in enumerate(_content_coverage_fragments(coverage_item), start=1):
                key = coverage_text_key(fragment)
                if key:
                    records.setdefault(page_idx, []).append(
                        (order_index, item_id, fragment_index, key)
                    )
    for position, ((page_idx, table_id), table) in enumerate(top_level_tables.items(), start=1):
        if (page_idx, table_id) in consumed_table_contracts:
            continue
        order_index = _coverage_order_index(table, position)
        for fragment_index, fragment in enumerate(
            _content_coverage_fragments({**table, "type": "table"}),
            start=1,
        ):
            key = coverage_text_key(fragment)
            if key:
                records.setdefault(page_idx, []).append(
                    (order_index, table_id, fragment_index, key)
                )

    result: dict[int, tuple[str, ...]] = {}
    for page_idx, page_records in records.items():
        seen_identities: set[str] = set()
        ordered_keys: list[str] = []
        for _order_index, item_id, fragment_index, key in sorted(
            page_records,
            key=lambda value: (value[0], value[1], value[2]),
        ):
            identity = f"{item_id}:{fragment_index}"
            if identity in seen_identities:
                continue
            seen_identities.add(identity)
            ordered_keys.append(key)
        if ordered_keys:
            result[page_idx] = tuple(ordered_keys)
    return result


def _coverage_source_segments(value: Any) -> list[str]:
    text = unicodedata.normalize("NFKC", _normalize_text(value)).casefold()
    return [segment for part in re.split(r"\n\s*\n+", text) if (segment := part.strip())]


def _compact_text_with_boundaries(value: Any) -> tuple[str, set[int]]:
    compact: list[str] = []
    boundary_positions: set[int] = set()
    pending_boundary = False
    normalized = unicodedata.normalize("NFKC", _normalize_text(value)).casefold()
    for character in normalized:
        if character.isspace() or character == "|":
            pending_boundary = bool(compact)
            continue
        if pending_boundary:
            boundary_positions.add(len(compact))
            pending_boundary = False
        compact.append(character)
    return "".join(compact), boundary_positions


def _find_complete_fragment_span(
    source_text: str,
    coverage_fragments: tuple[str, ...],
    *,
    start_fragment_index: int,
) -> tuple[int, int] | None:
    source_key, source_boundaries = _compact_text_with_boundaries(source_text)
    if not source_key:
        return None
    for start_index in range(max(0, start_fragment_index), len(coverage_fragments)):
        if not source_key.startswith(coverage_fragments[start_index]):
            continue
        combined_parts: list[str] = []
        combined_length = 0
        required_boundaries: set[int] = set()
        for end_index in range(start_index, len(coverage_fragments)):
            fragment_key = coverage_fragments[end_index]
            if combined_parts:
                required_boundaries.add(combined_length)
            combined_parts.append(fragment_key)
            combined_length += len(fragment_key)
            if combined_length > len(source_key):
                break
            if (
                combined_length == len(source_key)
                and "".join(combined_parts) == source_key
                and required_boundaries.issubset(source_boundaries)
            ):
                return start_index, end_index + 1
    return None


def structured_text_match_end(
    text: Any,
    coverage_fragments: tuple[str, ...],
    *,
    start_fragment_index: int = 0,
) -> int | None:
    """Return the next fragment cursor when every source segment has an ordered exact match."""
    source_segments = _coverage_source_segments(text)
    if not source_segments or not coverage_fragments:
        return None
    cursor = max(0, start_fragment_index)
    for source_segment in source_segments:
        span = _find_complete_fragment_span(
            source_segment,
            coverage_fragments,
            start_fragment_index=cursor,
        )
        if span is None:
            return None
        cursor = span[1]
    return cursor


def text_is_covered_by_structured_page(text: Any, coverage_fragments: tuple[str, ...]) -> bool:
    return structured_text_match_end(text, coverage_fragments) is not None


def structured_table_page_indexes(structured_content: dict[str, Any] | None) -> set[int]:
    indexes: set[int] = set()
    if not isinstance(structured_content, dict):
        return indexes
    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict):
            continue
        page_idx = table.get("page_idx")
        if isinstance(page_idx, int) and not isinstance(page_idx, bool) and page_idx >= 0:
            indexes.add(page_idx)
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        if any(
            isinstance(item, dict) and str(item.get("type") or "").strip().lower() == "table"
            for item in page.get("items") or []
        ):
            indexes.add(page_idx)
    return indexes


def _caption_key(fragment: dict[str, Any]) -> str:
    return re.sub(r"\s+", "", " ".join(fragment.get("caption") or [])).casefold()


def _is_continuation(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    previous_page = previous.get("page_numbers", [None])[-1]
    current_page = current.get("page_no")
    if not isinstance(previous_page, int) or not isinstance(current_page, int) or current_page != previous_page + 1:
        return False
    table_type = str(current.get("table_type") or "").strip().lower()
    caption = _caption_key(current)
    current_column_count = max(
        (
            int(cell.get("column_index") or 0) + int(cell.get("colspan") or 1) - 1
            for cell in current.get("cells") or []
        ),
        default=0,
    )
    previous_column_count = int(previous.get("column_count") or 0)
    columns_compatible = bool(
        current_column_count
        and previous_column_count
        and current_column_count == previous_column_count
    )
    if table_type in {"continued", "continuation", "cross_page"}:
        return columns_compatible
    return bool(
        caption
        and caption == str(previous.get("caption_key") or "")
        and columns_compatible
    )


def _merge_table_fragments(
    manifest: dict[str, Any],
    fragments: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tables: list[dict[str, Any]] = []
    cells: list[dict[str, Any]] = []
    for fragment in sorted(fragments, key=lambda value: (int(value.get("page_no") or 0), int(value.get("order_index") or 0))):
        target = tables[-1] if tables and _is_continuation(tables[-1], fragment) else None
        if target is None:
            table_id = _stable_id(
                "dtable",
                [manifest.get("source_file_sha256"), fragment.get("fragment_id")],
            )
            target = {
                "table_id": table_id,
                "source_item_ids": [fragment.get("source_item_id")],
                "source_fragment_ids": [fragment.get("fragment_id")],
                "page_no": fragment.get("page_no"),
                "page_numbers": [fragment.get("page_no")] if fragment.get("page_no") else [],
                "order_index": len(tables) + 1,
                # IR v2: the table's anchor on its first page, plus one anchor per
                # continued page so a cross-page row sorts inside *its* page.
                "page_order_index": fragment.get("page_order_index"),
                "page_order_index_by_page": (
                    {int(fragment["page_no"]): fragment.get("page_order_index")}
                    if fragment.get("page_no")
                    else {}
                ),
                "unit_kind": "table",
                "bbox": fragment.get("bbox"),
                "fragment_bboxes": [fragment.get("bbox")],
                "caption": list(fragment.get("caption") or []),
                "caption_key": _caption_key(fragment),
                "footnote": list(fragment.get("footnote") or []),
                "image_sources": [fragment.get("image_source")] if fragment.get("image_source") else [],
                "html_hashes": [fragment.get("html_hash")] if fragment.get("html_hash") else [],
                "text_hashes": [fragment.get("text_hash")] if fragment.get("text_hash") else [],
                "raw_artifact_hash": fragment.get("raw_artifact_hash") or "",
                "structure_status": "needs_human_review" if fragment.get("needs_human_review") else "structured",
                "parser": "mineru_structured_content",
                "source_block_ids": [],
                "row_count": 0,
                "column_count": 0,
                "matrix_source_version": "v3",
            }
            tables.append(target)
            row_offset = 0
        else:
            row_offset = int(target.get("row_count") or 0)
            target["source_item_ids"].append(fragment.get("source_item_id"))
            target["source_fragment_ids"].append(fragment.get("fragment_id"))
            if fragment.get("page_no"):
                target["page_numbers"].append(fragment["page_no"])
                target.setdefault("page_order_index_by_page", {}).setdefault(
                    int(fragment["page_no"]), fragment.get("page_order_index")
                )
            target["fragment_bboxes"].append(fragment.get("bbox"))
            target["footnote"] = list(dict.fromkeys([*target["footnote"], *(fragment.get("footnote") or [])]))
            if fragment.get("image_source"):
                target["image_sources"].append(fragment["image_source"])
            if fragment.get("html_hash"):
                target["html_hashes"].append(fragment["html_hash"])
            if fragment.get("text_hash"):
                target["text_hashes"].append(fragment["text_hash"])
            if fragment.get("needs_human_review"):
                target["structure_status"] = "needs_human_review"
        for cell_index, raw_cell in enumerate(fragment.get("cells") or [], start=1):
            row_index = row_offset + int(raw_cell["row_index"])
            column_index = int(raw_cell["column_index"])
            text = _normalize_text(raw_cell.get("text"))
            cell_id = _stable_id(
                "dcell",
                [target["table_id"], fragment.get("fragment_id"), cell_index, row_index, column_index, text],
            )
            cell = {
                "cell_id": cell_id,
                "table_id": target["table_id"],
                "page_no": fragment.get("page_no"),
                "row_index": row_index,
                "column_index": column_index,
                "rowspan": int(raw_cell.get("rowspan") or 1),
                "colspan": int(raw_cell.get("colspan") or 1),
                "is_header": bool(raw_cell.get("is_header")),
                "text": text,
                "cell_value_state": str(
                    raw_cell.get("cell_value_state")
                    or (CELL_SOURCE_VALUE if text else CELL_SOURCE_BLANK)
                ),
                "text_hash": sha256_uri(text),
                "bbox": None,
                "locator": _cell_locator(target["table_id"], fragment, row_index, column_index),
                "source": "mineru_html" if fragment.get("html_hash") else "mineru_markdown",
            }
            cells.append(cell)
            target["row_count"] = max(int(target.get("row_count") or 0), row_index)
            target["column_count"] = max(
                int(target.get("column_count") or 0),
                column_index + int(raw_cell.get("colspan") or 1) - 1,
            )
    for table in tables:
        table_cells = [cell for cell in cells if cell["table_id"] == table["table_id"]]
        table["header_rows_json"] = assign_table_header_paths(table_cells)
        if (
            table.get("structure_status") == "structured"
            and table_header_structure_needs_review(
                table_cells,
                table["header_rows_json"],
            )
        ):
            table["structure_status"] = "needs_human_review"
        table["table_asset_hash"] = canonical_hash(
            {
                "table_id": table["table_id"],
                "page_numbers": table["page_numbers"],
                "bbox": table["bbox"],
                "fragment_bboxes": table["fragment_bboxes"],
                "caption": table["caption"],
                "footnote": table["footnote"],
                "header_rows_json": table["header_rows_json"],
                "image_sources": table["image_sources"],
                "html_hashes": table["html_hashes"],
                "structure_status": table["structure_status"],
                "raw_artifact_hash": table["raw_artifact_hash"],
                "cells": [
                    {
                        key: cell.get(key)
                        for key in (
                            "cell_id",
                            "row_index",
                            "column_index",
                            "rowspan",
                            "colspan",
                            "text_hash",
                            "header_path_json",
                        )
                    }
                    for cell in table_cells
                ],
            }
        )
        table.pop("caption_key", None)
    return tables, cells


def assign_table_header_paths(table_cells: list[dict[str, Any]]) -> list[int]:
    """Expand explicit multi-row headers into auditable column/row header paths."""
    if not table_cells:
        return []
    rows: dict[int, list[dict[str, Any]]] = {}
    for cell in table_cells:
        rows.setdefault(int(cell.get("row_index") or 0), []).append(cell)

    header_rows: set[int] = set()
    for row_index in sorted(rows):
        row_cells = rows[row_index]
        has_explicit_header = any(cell.get("is_header") for cell in row_cells)
        has_nonempty_data_cell = any(
            not cell.get("is_header") and _normalize_text(cell.get("text"))
            for cell in row_cells
        )
        if not row_cells or not has_explicit_header or has_nonempty_data_cell:
            break
        header_rows.add(row_index)

    headers = sorted(
        [cell for cell in table_cells if cell.get("is_header") and _normalize_text(cell.get("text"))],
        key=lambda value: (int(value.get("row_index") or 0), int(value.get("column_index") or 0)),
    )
    for cell in table_cells:
        cell_row = int(cell.get("row_index") or 0)
        cell_column = int(cell.get("column_index") or 0)
        cell_column_end = cell_column + int(cell.get("colspan") or 1) - 1
        path: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for header in headers:
            if header is cell:
                continue
            header_row = int(header.get("row_index") or 0)
            header_column = int(header.get("column_index") or 0)
            header_column_end = header_column + int(header.get("colspan") or 1) - 1
            column_header = (
                header_row in header_rows
                and header_row < cell_row
                and header_column <= cell_column_end
                and cell_column <= header_column_end
            )
            row_header = (
                header_row not in header_rows
                and header_column < cell_column
                and header_row <= cell_row < header_row + int(header.get("rowspan") or 1)
            )
            if not column_header and not row_header:
                continue
            axis = "column" if column_header else "row"
            dedupe_key = (axis, str(header.get("cell_id") or ""))
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            path.append(
                {
                    "axis": axis,
                    "cell_id": header.get("cell_id"),
                    "text": _normalize_text(header.get("text")),
                    "row_index": header_row,
                    "column_index": header_column,
                }
            )
        cell["header_path_json"] = path
    return sorted(header_rows)


def table_header_structure_needs_review(
    table_cells: list[dict[str, Any]],
    header_rows: list[int],
) -> bool:
    """Fail closed when a multi-column table has no parser-proven column header row."""
    if not table_cells:
        return True
    row_indexes = {int(cell.get("row_index") or 0) for cell in table_cells}
    column_indexes = {int(cell.get("column_index") or 0) for cell in table_cells}
    if len(row_indexes) < 2 or len(column_indexes) < 2:
        return False
    return not header_rows


def _cell_locator(table_id: str, fragment: dict[str, Any], row_index: int, column_index: int) -> str:
    parts = [f"table:{table_id}", f"row:{row_index}", f"column:{column_index}"]
    if fragment.get("page_no"):
        parts.insert(0, f"page:{fragment['page_no']}")
    if fragment.get("bbox"):
        parts.append("bbox:" + ",".join(str(value) for value in fragment["bbox"]))
    return ";".join(parts)
