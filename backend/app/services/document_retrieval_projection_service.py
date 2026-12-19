"""The one canonical Document IR → retrieval chunk projection (D5/D6).

Every canonical source chunk in `kb_chunks`, `retrieval_chunks(source_scope='kb')`
and Qdrant comes from this module, with the same IDs and the same full text hash.
Nothing downstream may renumber, re-filter or re-hash what this returns.

Ordering contract (§1.2 item 7): page_no → page_order_index → unit_index. Body
text and table rows are one interleaved sequence, so a table can no longer be
pushed behind every body chunk of its page.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_ingest_contract import (
    CHILD_TOKEN_CAP,
    LEXICAL_ANALYZER_VERSION,
    OVERSIZED_SENTENCE_OVERLAP_TOKENS,
    PARENT_TOKEN_CAP,
    RETRIEVAL_PROJECTION_SCHEMA_VERSION,
    UNICODE_TOKENIZER_VERSION,
    VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION,
    analyze_search_text,
    embedding_identity as contract_embedding_identity,
    retrieval_projection_identity_hash,
    unicode_tokenizer_v1,
)
from app.services.document_ocr_quality import EXCLUDED_PAGES, filter_ir_for_ocr_quality
from app.services.document_parser_self_description import (
    PARSER_SELF_DESCRIPTION_POLICY,
    PARSER_SELF_DESCRIPTION_REASON,
    parser_self_description_block_ids,
)
from app.services.document_non_body_policy import NON_BODY_POLICY, non_body_hits
from app.services.document_search_text import (
    SEARCH_TEXT_POLICY, FormulaEdit, apply_formula_edits, blocked_formula_fragments, formula_edits, has_open_formula,
    preserves_digit_runs,
)
from app.services.document_structure_contract import (
    graph_qa_eligible, FIGURE_CAPTION_POLICY, FIGURE_TEXT_POLICY, FIGURE_TEXT_KIND, figure_text_binding,
    figure_text_from_ref, page_order_at,
)
from app.services.document_structure_serialization_service import linearize_figure_edge
from app.services.text_supplement_contract import retrieval_source_boundary, retrieval_source_boundary_matches

MAX_CHUNK_CHARS = 1100

CHUNK_KIND_BODY = "body"
CHUNK_KIND_HEADING = "heading"
CHUNK_KIND_LIST = "list"
CHUNK_KIND_TABLE_CAPTION = "table_caption"
CHUNK_KIND_TABLE_ROW = "table_row"
CHUNK_KIND_TABLE_FOOTNOTE = "table_footnote"
CHUNK_KIND_FIGURE_NODE = "figure_node"
CHUNK_KIND_FIGURE_EDGE = "figure_edge"
CHUNK_KINDS = frozenset(
    {
        CHUNK_KIND_BODY,
        CHUNK_KIND_HEADING,
        CHUNK_KIND_LIST,
        CHUNK_KIND_TABLE_CAPTION,
        CHUNK_KIND_TABLE_ROW,
        CHUNK_KIND_TABLE_FOOTNOTE,
        CHUNK_KIND_FIGURE_NODE,
        CHUNK_KIND_FIGURE_EDGE,
    }
)

# Projection policy: these roles stay in the IR (D4 rule 6) but are not indexed.
EXCLUDED_BLOCK_ROLES = frozenset(
    {"header", "footer", "bibliography", "reference", "metadata", "publication_metadata"}
)
VISUAL_BLOCK_KINDS = frozenset({"figure", "image", "chart", "flowchart", "diagram"})
_BLOCK_KIND_TO_CHUNK_KIND = {
    "section_heading": CHUNK_KIND_HEADING,
    "list_item": CHUNK_KIND_LIST,
}


def projection_parser_self_description_ids(document_ir: dict[str, Any]) -> set[str]:
    """Self-description blocks this projection would otherwise emit."""
    return parser_self_description_block_ids(
        document_ir, skip_roles=EXCLUDED_BLOCK_ROLES, skip_kinds=VISUAL_BLOCK_KINDS
    )


def parser_self_description_chunk_policy(document_ir: dict[str, Any]) -> dict[str, str]:
    """Chunk-policy entry for the v3 identity; present only when the rule changes output.

    Request and build sides both call this on the same unfiltered IR, so
    documents without a hit keep their existing projection identity.
    """
    if projection_parser_self_description_ids(document_ir):
        return {"parser_self_description_policy": PARSER_SELF_DESCRIPTION_POLICY}
    return {}


class EmptyProjectionError(ValueError):
    """The IR yielded no non-empty retrievable unit (D6)."""


def _compact(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def chunk_text_hash(text: str) -> str:
    """Hash of the *builder* text, never of a truncated display copy (D10)."""
    return sha256_uri(str(text or ""))


def canonical_chunk_id(
    *,
    source_document_id: str,
    parse_run_id: str,
    source_identity: dict[str, Any],
    unit_index: int,
    text_hash: str,
) -> str:
    """D6 chunk identity. Same parse run → same ID; new parse run → new ID."""
    if not str(source_document_id or "").strip():
        raise ValueError("canonical_chunk_source_document_required")
    if not str(parse_run_id or "").strip():
        raise ValueError("canonical_chunk_parse_run_required")
    digest = hashlib.sha256(
        canonical_json(
            [
                str(source_document_id),
                str(parse_run_id),
                source_identity,
                int(unit_index),
                str(text_hash),
            ]
        ).encode("utf-8")
    ).hexdigest()[:40]
    return f"kbc_{digest}"


def sentence_windows(text: str, *, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    normalized = _compact(text)
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [normalized]
    fragments = [
        part.strip()
        for part in re.split(r"(?<=[。！？；!?;])\s*|(?<=\.)\s+", normalized)
        if part.strip()
    ]
    windows: list[str] = []
    current = ""
    for fragment in fragments:
        if len(fragment) > max_chars:
            if current:
                windows.append(current)
                current = ""
            windows.extend(
                fragment[offset : offset + max_chars]
                for offset in range(0, len(fragment), max_chars)
            )
            continue
        candidate = f"{current} {fragment}".strip() if current else fragment
        if len(candidate) <= max_chars:
            current = candidate
        else:
            windows.append(current)
            current = fragment
    if current:
        windows.append(current)
    return windows


def _header_label(header: Any) -> str:
    """Read one header-path entry as text.

    `assign_table_header_paths` stores each entry as an object carrying the
    header's own identity next to its `text`; only the text belongs in retrieval
    content. Plain strings stay accepted so historical rows keep rendering.
    """
    if isinstance(header, dict):
        return _compact(header.get("text"))
    return _compact(header)


TABLE_CONTINUATION_POLICY_V1 = "table_continuation/v1"
# v2 also proves a column break on one page: the uncaptioned, headerless table
# opens the next reading region and nothing is read between the two tables.
TABLE_CONTINUATION_POLICY = "table_continuation/v2"
TABLE_CONTINUATION_POLICIES = frozenset({TABLE_CONTINUATION_POLICY_V1, TABLE_CONTINUATION_POLICY})
CONTINUATION_EVIDENCE_KINDS = {
    "table_row/continuation-v1": TABLE_CONTINUATION_POLICY_V1,
    "table_row/continuation-v2": TABLE_CONTINUATION_POLICY,
}
_CONTINUATION_CAPTION_RE = re.compile(r"^续表\s*([0-9]+)$")
_NUMBERED_CAPTION_RE = re.compile(r"^表\s*([0-9]+)(?![0-9])")


def resolve_table_continuations(
    document_ir: dict[str, Any], *, policy: str = TABLE_CONTINUATION_POLICY
) -> dict[str, Any]:
    """Return a projection-only view; never edit parser facts or source IDs.

    Only a numbered continuation or the conservative adjacency proofs can
    supply missing context. Copies retain the source status and cell identities.
    """
    if policy not in TABLE_CONTINUATION_POLICIES:
        raise ValueError("table_continuation_policy_unsupported")
    tables = [dict(t) for t in document_ir.get("tables") or []]
    cells = {str(c.get("cell_id") or ""): c for c in document_ir.get("table_cells") or []}
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for row in document_ir.get("table_rows") or []:
        rows_by_table.setdefault(str(row.get("table_id") or ""), []).append(row)
    for rows in rows_by_table.values():
        rows.sort(key=lambda r: _int_or_none(r.get("row_index")) or 0)

    def scope(table: dict[str, Any]) -> str:
        return str(table.get("parse_run_id") or document_ir.get("parse_run_id") or "")

    def captions(table: dict[str, Any]) -> list[str]:
        return [_compact(c) for c in table.get("caption") or [] if _compact(c)]

    def header_paths(table: dict[str, Any]) -> dict[int, list[Any]]:
        result: dict[int, list[Any]] = {}
        header_rows = set(table.get("header_rows_json") or [])
        table_cells = [c for c in cells.values() if c.get("table_id") == table.get("table_id")]
        first_row_index = min((c.get("row_index") or 0 for c in table_cells), default=0)
        for cell in sorted(table_cells, key=lambda c: (c.get("row_index") or 0, c.get("column_index") or 0)):
            if not (cell.get("row_index") in header_rows or (
                not header_rows and cell.get("is_header") and cell.get("row_index") == first_row_index
            )):
                continue
            column = _int_or_none(cell.get("column_index"))
            if column is None or not _compact(cell.get("text")):
                continue
            header = {k: cell.get(k) for k in ("cell_id", "text", "row_index", "column_index")}
            header["axis"] = "column"
            for col in range(column, column + int(cell.get("colspan") or 1)):
                result.setdefault(col, []).append(header)
        # Historical IR may retain paths without the original header-row flags.
        for cell in table_cells:
            column = _int_or_none(cell.get("column_index"))
            path = [h for h in cell.get("header_path_json") or []
                    if not isinstance(h, dict) or h.get("axis", "column") == "column"]
            if column is not None and path and column not in result:
                result[column] = path
        return result

    def page(table: dict[str, Any], *, last: bool = False) -> int | None:
        pages = [p for p in table.get("page_numbers") or [] if _int_or_none(p) is not None]
        return (max(pages) if last else min(pages)) if pages else _int_or_none(table.get("page_no"))

    ordered = sorted(tables, key=lambda t: (scope(t), _int_or_none(t.get("order_index")) or 0))
    numbered: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for table in ordered:
        for caption in captions(table):
            match = _NUMBERED_CAPTION_RE.match(caption)
            if match:
                numbered.setdefault((scope(table), match[1]), []).append(table)
    first_on_page: dict[tuple[str, int], str] = {}
    for table in ordered:
        pages = table.get("page_numbers") or [page(table)]
        for p in pages:
            if _int_or_none(p) is not None:
                first_on_page.setdefault((scope(table), p), str(table.get("table_id") or ""))

    def next_region_first(table: dict[str, Any], previous: dict[str, Any]) -> bool:
        """A column break: the earlier table closes its reading region, the later one
        opens a later region on the same page, and nothing is read in between."""
        if policy == TABLE_CONTINUATION_POLICY_V1:
            return False
        page_no = page(table)
        region, prior_region = _int_or_none(table.get("region_ordinal")), _int_or_none(previous.get("region_ordinal"))
        start, end = (_int_or_none(page_order_at(item, page_no)) for item in (previous, table))
        if (page_no is None or page_no != page(previous, last=True) or None in (region, prior_region, start, end)
                or region <= prior_region or end <= start):
            return False
        for block in document_ir.get("blocks") or []:
            order = _int_or_none(block.get("page_order_index"))
            if (_int_or_none(block.get("page_no")) != page_no or order is None
                    or block.get("role_hint") in {"header", "footer", "page_number"}):
                continue
            if start < order < end or (order > start and _int_or_none(block.get("region_ordinal")) == prior_region):
                return False
        return True

    def repeated_header_row(table: dict[str, Any], source: dict[str, Any]) -> dict[str, Any] | None:
        """The table's first row when it repeats the source's column headers cell by cell."""
        if not table.get("column_count") or table.get("column_count") != source.get("column_count"):
            return None
        prior_headers = header_paths(source)
        first = next(iter(rows_by_table.get(str(table.get("table_id") or ""), [])), None)
        if not first or not prior_headers:
            return None
        first_values = {}
        for cid in row_cell_ids_with_merged_origins(table, first):
            cell = cells.get(cid) or {}
            col = _int_or_none(cell.get("column_index"))
            if col is not None:
                for c in range(col, col + int(cell.get("colspan") or 1)):
                    first_values[c] = _compact(cell.get("text"))
        repeated = all(
            c in prior_headers and first_values.get(c) == " > ".join(
                dict.fromkeys(filter(None, map(_header_label, prior_headers[c]))))
            for c in range(1, int(table["column_count"]) + 1)
        )
        return first if repeated else None

    dropped: set[str] = set()
    previous: dict[str, Any] | None = None
    for table in ordered:
        own_captions = captions(table)
        own_headers = header_paths(table)
        has_own_headers = bool(table.get("header_rows_json") or own_headers)
        source = None
        repeated_row = None
        match = _CONTINUATION_CAPTION_RE.fullmatch(own_captions[0]) if len(own_captions) == 1 else None
        if match:
            candidates = numbered.get((scope(table), match[1]), [])
            preceding = [t for t in candidates if (t.get("order_index") or 0) < (table.get("order_index") or 0)]
            source = (preceding or candidates or [None])[-1]
            if source is not None and not has_own_headers:
                repeated_row = repeated_header_row(table, source)
        elif not own_captions and not has_own_headers and previous is not None:
            current_order = _int_or_none(table.get("order_index"))
            prior_order = _int_or_none(previous.get("order_index"))
            current_page, prior_page = page(table), page(previous, last=True)
            same_width = bool(table.get("column_count")) and table.get("column_count") == previous.get("column_count")
            adjacent = (scope(table) == scope(previous) and current_order is not None
                        and prior_order is not None and current_order == prior_order + 1
                        and current_page is not None and prior_page is not None
                        and current_page in {prior_page, prior_page + 1})
            if adjacent and same_width and captions(previous):
                repeated = repeated_header_row(table, previous)
                next_page_first = (current_page == prior_page + 1
                                   and first_on_page.get((scope(table), current_page)) == table.get("table_id"))
                if repeated or next_page_first or next_region_first(table, previous):
                    source = previous
                    repeated_row = repeated
        if source is not None:
            table["caption"] = [re.sub(r"(?:（续）)+$", "", "；".join(captions(source))) + "（续）"]
            table["_continuation_source_table_id"] = source["table_id"]
            table["_projection_column_order"] = True
            if not has_own_headers and table.get("column_count") and table.get("column_count") == source.get("column_count"):
                inherited = header_paths(source)
                for cid, cell in list(cells.items()):
                    if cell.get("table_id") != table.get("table_id"):
                        continue
                    path = inherited.get(cell.get("column_index"))
                    if path:
                        row_headers = [h for h in cell.get("header_path_json") or []
                                       if isinstance(h, dict) and h.get("axis") == "row"]
                        cells[cid] = {**cell, "header_path_json": [*path, *row_headers]}
            if repeated_row:
                dropped.add(str(repeated_row.get("row_id") or ""))
        previous = table
    return {**document_ir, "tables": tables, "table_cells": list(cells.values()),
            "table_rows": [r for r in document_ir.get("table_rows") or [] if str(r.get("row_id") or "") not in dropped]}


def table_row_context_view(document_ir: dict[str, Any], source_ref: dict[str, Any] | None) -> dict[str, Any]:
    """IR a row's reading context renders from.

    continuation-v2 rows read the continuation view so the delivered row keeps
    its inherited caption and headers; earlier rows keep the raw IR they were
    bound to.
    """
    if str((source_ref or {}).get("serialized_evidence_kind") or "") == "table_row/continuation-v2":
        return resolve_table_continuations(document_ir)
    return document_ir


def row_cell_ids_with_merged_origins(
    table: dict[str, Any],
    row: dict[str, Any],
) -> list[str]:
    """Return source cells that semantically apply to this matrix row.

    Row records contain only origin cells. A vertically merged recommendation
    must still accompany every inherited risk-factor row in retrieval, while
    remaining anchored to its single source origin cell.
    """
    ids = [str(value) for value in row.get("cell_ids") or [] if str(value)]
    row_index = _int_or_none(row.get("row_index"))
    if row_index is None:
        return list(dict.fromkeys(ids))
    for slot in table.get("slot_map") or []:
        if not isinstance(slot, dict) or _int_or_none(slot.get("row_index")) != row_index:
            continue
        if str(slot.get("cell_value_state") or "") != "merged_inherited":
            continue
        origin_cell_id = str(slot.get("origin_cell_id") or "")
        if origin_cell_id:
            ids.append(origin_cell_id)
    return list(dict.fromkeys(ids))


def _display_row_cell_ids(table: dict[str, Any], row: dict[str, Any], cells: dict[str, Any]) -> list[str]:
    ids = row_cell_ids_with_merged_origins(table, row)
    if table.get("_projection_column_order"):
        ids.sort(key=lambda cid: _int_or_none((cells.get(cid) or {}).get("column_index")) or 1 << 30)
    return ids


_FOOTNOTE_PREFIX_RE = re.compile(
    r"^\s*(?:注\s*[:：]\s*)?(?:\$?\s*\^\{(?P<sup>[^{}]{1,8})\}\$?|(?P<plain>[*†‡§¶①-⑳a-zA-Z]))"
)


def _table_footnotes_for_row(
    table: dict[str, Any],
    row: dict[str, Any],
    cells_by_id: dict[str, dict[str, Any]],
) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Return explicitly row-linked notes and unmarked whole-table notes.

    A marked note is row-linked only when its marker occurs in the source row.
    An unmarked note is preserved as an original whole-table restriction, but
    its label explicitly avoids claiming that it applies to this row alone.
    """

    row_cell_ids = row_cell_ids_with_merged_origins(table, row)
    row_text = " ".join(_compact((cells_by_id.get(cell_id) or {}).get("text")) for cell_id in row_cell_ids)
    linked: list[tuple[int, str]] = []
    whole_table: list[tuple[int, str]] = []
    for index, value in enumerate(table.get("footnote") or [], start=1):
        text = _compact(value)
        match = _FOOTNOTE_PREFIX_RE.match(text)
        marker = str(
            (match.group("sup") or match.group("plain") or "") if match else ""
        ).strip()
        if not text:
            continue
        reviewed = (table.get("reviewed_table_notes") or {}).get(str(index))
        if reviewed:
            if reviewed["scope"] == "table":
                whole_table.append((index, text))
            elif set(row_cell_ids).intersection(reviewed["cell_ids"]):
                linked.append((index, text))
            continue
        if not marker:
            whole_table.append((index, text))
            continue
        marker_patterns = (
            rf"\^\{{{re.escape(marker)}\}}",
            rf"{re.escape(marker)}(?=$|[\s,，。；;、)])",
        )
        if any(re.search(pattern, row_text) for pattern in marker_patterns):
            linked.append((index, text))
    return linked, whole_table


def _fused_sequence_row(table, row, rows, cells):
    """Prove a fused sequence key from its two neighbours; never guess a split
    of the other columns, whose lost boundaries still need the original page."""
    ordered = sorted((r for r in rows if r.get('table_id') == row.get('table_id')),
                     key=lambda r: int(r.get('row_index') or 0))
    index = next((i for i,r in enumerate(ordered) if r.get('row_id') == row.get('row_id')), -1)
    if index <= 0 or index >= len(ordered)-1:
        return False
    def numbers(r):
        return {c.get('column_index'): str(c.get('text') or '').strip()
                for cid in r.get('cell_ids') or [] if (c := cells.get(cid))
                and re.fullmatch(r'[0-9]+',str(c.get('text') or '').strip())}
    before, current, after = map(numbers,(ordered[index-1],row,ordered[index+1]))
    for col,value in current.items():
        if col not in before or col not in after:
            continue
        first,last=int(before[col])+1,int(after[col])
        if 2 <= last-first <= 10 and value == ''.join(str(n) for n in range(first,last)):
            return True
    return False


def build_table_row_context(
    table: dict[str, Any],
    row: dict[str, Any],
    table_rows: list[dict[str, Any]],
    cells_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Build one bounded, auditable table-row view from immutable IR members.

    Slot-map rowspan/colspan inheritance is authoritative.  If the parser did
    not preserve a row-group relation, a bounded original-position region may
    be exposed as uncertain context; it is never labelled as a confirmed group.
    """

    row_key_conflict = _fused_sequence_row(table,row,table_rows,cells_by_id)
    target_ids = row_cell_ids_with_merged_origins(table, row)
    target_origin_ids = [str(value) for value in row.get("cell_ids") or [] if str(value)]
    inherited_target_ids = [value for value in target_ids if value not in set(target_origin_ids)]
    target_nonempty = sum(
        1 for cell_id in target_origin_ids if _compact((cells_by_id.get(cell_id) or {}).get("text"))
    )
    row_index = _int_or_none(row.get("row_index"))
    context_rows: list[dict[str, Any]] = []
    ambiguous_region = False
    if row_index is not None and target_nonempty >= 4 and not inherited_target_ids:
        prior_rows = sorted(
            (
                value
                for value in table_rows
                if _int_or_none(value.get("row_index")) is not None
                and int(value.get("row_index")) < row_index
            ),
            key=lambda value: int(value.get("row_index")),
        )
        # This is a bounded source region, not a guessed row-group link.  Eight
        # rows is the same maximum unit count as one controlled Open window and
        # avoids the old "nearest three" cutoff that hid a still-visible group
        # label four or more rows above the target.
        bounded_prior = prior_rows[-8:]
        last_sparse_index: int | None = None
        for index, prior in enumerate(bounded_prior):
            prior_ids = [str(value) for value in prior.get("cell_ids") or [] if str(value)]
            if bool(prior.get("is_header")) or any(
                bool((cells_by_id.get(cell_id) or {}).get("is_header"))
                for cell_id in prior_ids
            ):
                last_sparse_index = None
                continue
            prior_nonempty = sum(
                1 for cell_id in prior_ids if _compact((cells_by_id.get(cell_id) or {}).get("text"))
            )
            if 0 < prior_nonempty <= max(2, target_nonempty // 2):
                last_sparse_index = index
        if last_sparse_index is not None:
            context_rows = bounded_prior[last_sparse_index:]
            ambiguous_region = True

    def display_cells(source_row: dict[str, Any]) -> list[dict[str, str]]:
        displayed: list[dict[str, str]] = []
        for cell_id in _display_row_cell_ids(table, source_row, cells_by_id):
            cell = cells_by_id.get(str(cell_id))
            value = _compact((cell or {}).get("text"))
            if not cell or not value:
                continue
            headers = [text for text in map(_header_label, cell.get("header_path_json") or []) if text]
            label = " > ".join(dict.fromkeys(headers))
            displayed.append({"label": "" if label == value else label, "value": value})
        return displayed

    def render_cells(source_row: dict[str, Any]) -> str:
        return "；".join(
            f"{item['label']}: {item['value']}" if item["label"] else item["value"]
            for item in display_cells(source_row)
        )

    pieces: list[str] = []
    captions = [_compact(value) for value in table.get("caption") or [] if _compact(value)]
    if captions:
        pieces.append("表题：" + "；".join(captions))
    if context_rows:
        region_text = "\n".join(
            value
            for value in (render_cells(context_row) for context_row in context_rows)
            if value
        )
        if region_text:
            pieces.append(
                "原表有界位置区域（关系尚不能确定，不自动判定为目标行的人群或剂量条件）："
                + region_text
            )
    target_text = render_cells(row)
    target_prefix = "结构冲突区域（多个连续编号被合成一行，不能确认对象与条件的对应关系）" if row_key_conflict else "目标表格行"
    if inherited_target_ids:
        target_prefix += "（含原表合并单元的矩阵继承；未单独证明医学归属）"
    pieces.append(target_prefix + "：" + (target_text or _compact(row.get("text"))))
    linked, whole_table = _table_footnotes_for_row(table, row, cells_by_id)
    if linked:
        pieces.append("本行标记关联表注：" + "；".join(text for _, text in linked))
    if whole_table:
        pieces.append(
            "整表原文限制（未自动判定为仅适用于目标行）："
            + "；".join(text for _, text in whole_table)
        )
    component_rows = [*context_rows, row]
    header_cell_ids = list(
        dict.fromkeys(
            str(header.get("cell_id") or "")
            for cell_id in target_ids
            for header in (cells_by_id.get(cell_id) or {}).get("header_path_json") or []
            if isinstance(header, dict) and str(header.get("cell_id") or "")
        )
    )
    component_cell_ids = list(
        dict.fromkeys(
            [
                *header_cell_ids,
                *(
                    cell_id
                    for component in component_rows
                    for cell_id in row_cell_ids_with_merged_origins(table, component)
                ),
            ]
        )
    )
    rendered_text = "\n".join(piece for piece in pieces if piece and not piece.endswith("："))
    return {
        "schema_version": "document-table-row-context/v1",
        "rendered_text": rendered_text,
        "rendered_text_hash": chunk_text_hash(rendered_text),
        "target_row_id": str(row.get("row_id") or ""),
        "context_row_ids": [str(value.get("row_id") or "") for value in context_rows],
        "component_cell_ids": component_cell_ids,
        "header_cell_ids": header_cell_ids,
        "merged_inherited_cell_ids": inherited_target_ids,
        "linked_footnote_indices": [index for index, _ in linked],
        "whole_table_footnote_indices": [index for index, _ in whole_table],
        "context_scope": "bounded_position_region" if ambiguous_region else "target_row",
        "relation_status": (
            "row_key_conflict" if row_key_conflict else "position_only"
            if ambiguous_region
            else "matrix_inheritance_not_semantically_validated"
            if inherited_target_ids
            else "explicit_row_and_headers_only"
        ),
        # A presentational projection of the same immutable component cells.
        # The frontend renders this object directly instead of reverse-parsing
        # the audit linearization or inventing medical table relationships.
        "display": {
            "schema_version": "document-table-row-display/v1",
            "captions": captions,
            "context_rows": [
                {
                    "row_id": str(value.get("row_id") or ""),
                    "cells": display_cells(value),
                    "relationship": "position_only",
                }
                for value in context_rows
            ],
            "target_row": {
                "row_id": str(row.get("row_id") or ""),
                "cells": display_cells(row),
                "relationship": (
                    "matrix_inheritance_not_semantically_validated"
                    if inherited_target_ids
                    else "explicit_row_and_headers_only"
                ),
            },
            "linked_footnotes": [text for _, text in linked],
            "whole_table_footnotes": [text for _, text in whole_table],
        },
    }


def render_figure_node_evidence(node: dict[str, Any]) -> str:
    text = _compact(node.get("text"))
    return f"流程节点：{text}" if text else ""


def render_figure_edge_evidence(
    edge: dict[str, Any],
    nodes_by_id: dict[str, dict[str, Any]],
) -> str:
    source = _compact((nodes_by_id.get(str(edge.get("from_node_id") or "")) or {}).get("text"))
    target = _compact((nodes_by_id.get(str(edge.get("to_node_id") or "")) or {}).get("text"))
    if not source or not target:
        return ""
    condition = _compact(edge.get("condition_label"))
    return (
        f"流程连线：{source} -> [{condition}] -> {target}"
        if condition
        else f"流程连线：{source} -> {target}"
    )


# The renderer carries source identities alongside its text. Equal-looking
# cells and headers cannot borrow each other's decisions or window ranges.
_TablePart = tuple[str, str | None]


def _table_note_key(table_id: str, kind: str, index: int) -> str:
    return f"table-{kind}:{table_id}:{index}"


def _join_table_parts(groups: list[list[_TablePart]], separator: str) -> list[_TablePart]:
    parts: list[_TablePart] = []
    for group in groups:
        if parts:
            parts.append((separator, None))
        parts.extend(group)
    return parts


def _render_table_parts(parts: list[_TablePart], spans: list[tuple[str, int, int]] | None) -> str:
    if spans is not None:
        offset = 0
        for value, key in parts:
            if key is not None:
                spans.append((key, offset, offset + len(value)))
            offset += len(value)
    return "".join(value for value, _ in parts)


def _table_caption_parts(table: dict[str, Any]) -> list[_TablePart]:
    # A synthesized continuation caption has no exact original caption identity.
    # The source captions are held back in the derivation below as well.
    inherited = table.get("_continuation_source_table_id")
    groups = [[(_compact(value), None if inherited else _table_note_key(table["table_id"], "caption", index))]
              for index, value in enumerate(table.get("caption") or [], start=1) if _compact(value)]
    return _join_table_parts(groups, "；")


def _table_row_cells(table, row, cells_by_id) -> list[tuple[list[_TablePart], _TablePart]]:
    result = []
    for cell_id in _display_row_cell_ids(table, row, cells_by_id):
        cell = cells_by_id.get(str(cell_id))
        value = _compact((cell or {}).get("text"))
        if not cell or not value:
            continue
        headers = {}
        for header in cell.get("header_path_json") or []:
            label = _header_label(header)
            if not label or label in headers:
                continue
            header_id = header.get("cell_id") if isinstance(header, dict) else None
            # Only a real source cell can authorize a derived header. A
            # historical label without identity remains literal.
            headers[label] = header_id if header_id in cells_by_id else None
        label = _join_table_parts([[(text, f"table-cell:{key}" if key else None)]
                                   for text, key in headers.items()], " > ")
        if "".join(text for text, _ in label) == value:
            label = []
        result.append((label, (value, f"table-cell:{cell_id}")))
    return result


def render_table_row(
    table: dict[str, Any],
    row: dict[str, Any],
    cells_by_id: dict[str, dict[str, Any]],
    *,
    source_spans: list[tuple[str, int, int]] | None = None,
) -> str:
    captions = _table_caption_parts(table)
    cells = [label + [(": ", None), value] if label else [value]
             for label, value in _table_row_cells(table, row, cells_by_id)]
    groups = []
    if captions:
        groups.append([("表题：", None), *captions])
    row_parts = _join_table_parts(cells, "；") if cells else [(_compact(row.get("text")), None)]
    if row_parts[0][0]:
        groups.append([("表格行：", None), *row_parts])
    footnotes, _ = _table_footnotes_for_row(table, row, cells_by_id)
    if footnotes:
        groups.append([("表注：", None), *_join_table_parts([
            [(text, _table_note_key(table["table_id"], "footnote", index))]
            for index, text in footnotes], "；")])
    return _render_table_parts(_join_table_parts([group for group in groups
                                                  if not group[-1][0].endswith("：")], "\n"), source_spans)


def linearize_table_row(
    table: dict[str, Any],
    row: dict[str, Any],
    cells_by_id: dict[str, dict[str, Any]],
    *,
    source_spans: list[tuple[str, int, int]] | None = None,
) -> str:
    """Build one embedding-friendly fact sentence without HTML syntax."""
    captions = _table_caption_parts(table)
    row_cells = _table_row_cells(table, row, cells_by_id)
    if not row_cells:
        return ""
    prefix = [("在“", None), *captions, ("”中，", None)] if captions else [("在该表格中，", None)]
    if len(row_cells) > 1:
        prefix += [("对于“", None), row_cells[0][1], ("”，", None)]
        facts = row_cells[1:]
        generic = "值为“"
    else:
        facts = row_cells
        generic = "内容为“"
    groups = []
    for label, value in facts:
        groups.append([("“", None), *label, ("”为“", None), value, ("”", None)]
                      if label else [(generic, None), value, ("”", None)])
    return _render_table_parts(prefix + _join_table_parts(groups, "；") + [("。", None)], source_spans)


def _anchor_for_row(table: dict[str, Any], row: dict[str, Any]) -> int | None:
    explicit = _int_or_none(row.get("page_order_index"))
    if explicit is not None:
        return explicit
    page_order = _int_or_none(page_order_at(table, _int_or_none(row.get("page_no"))))
    return page_order if page_order is not None else _int_or_none(table.get("page_order_index"))


def build_document_retrieval_projection(
    document_ir: dict[str, Any],
    *,
    source_document_id: str,
    parse_run_id: str,
    file_id: str = "",
    visibility_scope: str = "user",
    owner_user_id: str | None = None,
    folder_id: str | None = None,
    doc_title: str = "",
    doc_version: str = "uploaded",
) -> dict[str, Any]:
    """Project one immutable parse run into its complete retrieval chunk set."""
    document_key = str(source_document_id or "").strip()
    run_key = str(parse_run_id or "").strip()
    if not document_key:
        raise ValueError("canonical_projection_document_required")
    if not run_key:
        raise ValueError("canonical_projection_parse_run_required")

    document_ir = resolve_table_continuations(document_ir)
    title = _compact(doc_title) or _compact(document_ir.get("source_title")) or "未命名文档"
    excluded: list[dict[str, Any]] = []
    staged: list[dict[str, Any]] = []

    def _emit(
        *,
        chunk_kind: str,
        page_no: Any,
        page_order_index: Any,
        unit_index: int,
        paragraph_id: str,
        text: str,
        source_identity: dict[str, Any],
        source_ref: dict[str, Any],
    ) -> None:
        body = str(text or "").strip()
        if not body:
            # Empty chunks are never written; PG/Qdrant must not each filter a
            # different set, so the filter happens exactly once, here.
            return
        text_hash = chunk_text_hash(body)
        staged.append(
            {
                "chunk_id": canonical_chunk_id(
                    source_document_id=document_key,
                    parse_run_id=run_key,
                    source_identity=source_identity,
                    unit_index=unit_index,
                    text_hash=text_hash,
                ),
                "chunk_kind": chunk_kind,
                "source_scope": "kb",
                "run_id": run_key,
                "parse_run_id": run_key,
                "doc_id": document_key,
                "file_id": str(file_id or "") or None,
                "doc_title": title,
                "doc_version": str(doc_version or "uploaded"),
                "page_no": _int_or_none(page_no),
                "page_order_index": _int_or_none(page_order_index),
                "unit_index": int(unit_index),
                "paragraph_id": paragraph_id,
                "text": body,
                "text_hash": text_hash,
                "source_ref": source_ref,
                "visibility_scope": str(visibility_scope or "user"),
                "owner_user_id": owner_user_id,
                "folder_id": folder_id,
                "lifecycle_status": "active",
            }
        )

    # ── Body / heading / list units ──
    for block in document_ir.get("blocks") or []:
        block_id = str(block.get("block_id") or "").strip()
        role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
        block_kind = str(block.get("block_kind") or "").strip().lower()
        text = str(block.get("text") or "").strip()
        if not block_id or not text:
            continue
        if role in EXCLUDED_BLOCK_ROLES:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": f"projection_policy_role_excluded:{role}",
                }
            )
            continue
        if block_kind in VISUAL_BLOCK_KINDS:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": f"projection_policy_visual_structure_excluded:{block_kind}",
                }
            )
            continue
        explicit_exclusion = str(block.get("retrieval_exclusion_reason") or "").strip()
        if explicit_exclusion:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": explicit_exclusion,
                }
            )
            continue
        source_ref_value = (
            block.get("source_ref")
            if isinstance(block.get("source_ref"), dict)
            else {}
        )
        if (
            str(source_ref_value.get("source_type") or "")
            in {"mineru_document_block", "structured_page_text_fallback"}
            and not mineru_ir.source_boundary_admitted(block.get("source_boundary_status"))
        ):
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": "source_boundary_unresolved:"
                    + str(
                        block.get("source_boundary_reason")
                        or "source_boundary_receipt_missing"
                    ),
                }
            )
            continue
        if source_ref_value.get("source_type") == "confirmed_document_text":
            from app.services.text_supplement_contract import validate_segmented_source

            validate_segmented_source(block, document_ir)
        chunk_kind = _BLOCK_KIND_TO_CHUNK_KIND.get(
            block_kind, CHUNK_KIND_BODY
        )
        windows = sentence_windows(text)
        if not windows:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": "empty_after_normalization",
                }
            )
            continue
        for window_index, window in enumerate(windows, start=1):
            _emit(
                chunk_kind=chunk_kind,
                page_no=block.get("page_no"),
                page_order_index=block.get("page_order_index"),
                unit_index=window_index,
                paragraph_id=f"block:{block_id}:window:{window_index}",
                text=window,
                source_identity={"kind": "block", "block_id": block_id, "window": window_index},
                source_ref={
                    "unit_kind": "block",
                    "block_id": block_id,
                    "source_item_id": block.get("source_item_id"),
                    "block_kind": block.get("block_kind"),
                    "role_hint": block.get("role_hint"),
                    "page_no": _int_or_none(block.get("page_no")),
                    "page_order_index": _int_or_none(block.get("page_order_index")),
                    "window_index": window_index,
                    "locator": block.get("locator"),
                    "bbox": block.get("bbox"),
                },
            )

    # ── Table units: caption → rows → footnotes, all on the table's anchor ──
    tables_by_id = {
        str(table.get("table_id") or ""): table
        for table in document_ir.get("tables") or []
        if str(table.get("table_id") or "")
    }
    cells_by_id = {
        str(cell.get("cell_id") or ""): cell
        for cell in document_ir.get("table_cells") or []
        if str(cell.get("cell_id") or "")
    }
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for row in document_ir.get("table_rows") or []:
        rows_by_table.setdefault(str(row.get("table_id") or ""), []).append(row)

    for table_id, table in tables_by_id.items():
        structure_status = str(table.get("structure_status") or "unknown")
        table_anchor = _int_or_none(page_order_at(table, table.get("page_no")))
        note_anchor = (
            _int_or_none(table.get("page_order_index"))
            if len(table.get("page_numbers") or []) > 1 else table_anchor
        )
        unit_cursor = 0

        for caption_index, caption in enumerate(table.get("caption") or [], start=1):
            unit_cursor += 1
            _emit(
                chunk_kind=CHUNK_KIND_TABLE_CAPTION,
                page_no=table.get("page_no"),
                page_order_index=table_anchor,
                unit_index=unit_cursor,
                paragraph_id=f"table:{table_id}:caption:{caption_index}",
                text=f"表题：{_compact(caption)}",
                source_identity={
                    "kind": "table_caption",
                    "table_id": table_id,
                    "caption_index": caption_index,
                },
                source_ref={
                    "unit_kind": "table_caption",
                    "table_id": table_id,
                    "caption_index": caption_index,
                    "page_no": _int_or_none(table.get("page_no")),
                    "page_order_index": table_anchor,
                    "structure_status": structure_status,
                    "bbox": table.get("bbox"),
                },
            )

        for row in sorted(
            rows_by_table.get(table_id, []),
            key=lambda value: (
                _int_or_none(value.get("page_no")) if _int_or_none(value.get("page_no")) is not None else 1 << 30,
                _int_or_none(value.get("row_index")) or 0,
                str(value.get("row_id") or ""),
            ),
        ):
            row_id = str(row.get("row_id") or "").strip()
            if not row_id:
                continue
            rendered = render_table_row(table, row, cells_by_id)
            if not rendered:
                excluded.append(
                    {
                        "unit_kind": "table_row",
                        "unit_id": row_id,
                        "page_no": _int_or_none(row.get("page_no")),
                        "reason": "empty_row_render",
                    }
                )
                continue
            unit_cursor += 1
            _emit(
                chunk_kind=CHUNK_KIND_TABLE_ROW,
                page_no=row.get("page_no") or table.get("page_no"),
                page_order_index=_anchor_for_row(table, row),
                unit_index=unit_cursor,
                # Frozen grammar: table rescue paths and evidence anchors parse
                # `table:<table_id>:row:<row_id>`.
                paragraph_id=f"table:{table_id}:row:{row_id}",
                text=f"表格结构状态：{structure_status}\n{rendered}",
                source_identity={"kind": "table_row", "table_id": table_id, "row_id": row_id},
                source_ref={
                    "unit_kind": "table_row",
                    "table_id": table_id,
                    "row_id": row_id,
                    "row_index": _int_or_none(row.get("row_index")),
                    "cell_ids": [str(value) for value in row.get("cell_ids") or []],
                    "page_no": _int_or_none(row.get("page_no") or table.get("page_no")),
                    "page_order_index": _anchor_for_row(table, row),
                    "structure_status": structure_status,
                    "bbox": table.get("bbox"),
                },
            )

        for footnote_index, footnote in enumerate(table.get("footnote") or [], start=1):
            unit_cursor += 1
            _emit(
                chunk_kind=CHUNK_KIND_TABLE_FOOTNOTE,
                page_no=table.get("page_numbers")[-1] if table.get("page_numbers") else table.get("page_no"),
                page_order_index=note_anchor,
                unit_index=unit_cursor,
                paragraph_id=f"table:{table_id}:footnote:{footnote_index}",
                text=f"表注：{_compact(footnote)}",
                source_identity={
                    "kind": "table_footnote",
                    "table_id": table_id,
                    "footnote_index": footnote_index,
                },
                source_ref={
                    "unit_kind": "table_footnote",
                    "table_id": table_id,
                    "footnote_index": footnote_index,
                    "page_no": _int_or_none(
                        table.get("page_numbers")[-1] if table.get("page_numbers") else table.get("page_no")
                    ),
                    "page_order_index": note_anchor,
                    "structure_status": structure_status,
                },
            )

    ordered = sorted(
        staged,
        key=lambda chunk: (
            chunk["page_no"] if chunk["page_no"] is not None else 1 << 30,
            chunk["page_order_index"] if chunk["page_order_index"] is not None else 1 << 30,
            chunk["unit_index"],
            chunk["paragraph_id"],
            chunk["chunk_id"],
        ),
    )
    for chunk_order, chunk in enumerate(ordered):
        chunk["chunk_order"] = chunk_order

    duplicate_ids = len(ordered) - len({chunk["chunk_id"] for chunk in ordered})
    if duplicate_ids:
        # Two chunks with the same identity would silently collapse in kb_chunks
        # and leave PG/Qdrant with different counts.
        raise ValueError(f"canonical_projection_duplicate_chunk_ids:{duplicate_ids}")

    return {
        "schema_version": RETRIEVAL_PROJECTION_SCHEMA_VERSION,
        "source_document_id": document_key,
        "parse_run_id": run_key,
        "document_ir_hash": str(document_ir.get("ir_hash") or ""),
        "chunks": ordered,
        "excluded_units": excluded,
        "projection_hash": canonical_hash(
            [
                {"chunk_id": chunk["chunk_id"], "text_hash": chunk["text_hash"]}
                for chunk in ordered
            ]
        ),
        "stats": {
            "chunk_count": len(ordered),
            "body_chunk_count": sum(
                1
                for chunk in ordered
                if chunk["chunk_kind"] in {CHUNK_KIND_BODY, CHUNK_KIND_HEADING, CHUNK_KIND_LIST}
            ),
            "table_row_chunk_count": sum(
                1 for chunk in ordered if chunk["chunk_kind"] == CHUNK_KIND_TABLE_ROW
            ),
            "excluded_unit_count": len(excluded),
        },
    }


def build_document_retrieval_chunks(
    document_ir: dict[str, Any],
    *,
    source_document_id: str,
    parse_run_id: str,
    file_id: str = "",
    visibility_scope: str = "user",
    owner_user_id: str | None = None,
    folder_id: str | None = None,
    doc_title: str = "",
    doc_version: str = "uploaded",
) -> list[dict[str, Any]]:
    """D5 entry point: the only builder allowed to produce canonical KB chunks."""
    return build_document_retrieval_projection(
        document_ir,
        source_document_id=source_document_id,
        parse_run_id=parse_run_id,
        file_id=file_id,
        visibility_scope=visibility_scope,
        owner_user_id=owner_user_id,
        folder_id=folder_id,
        doc_title=doc_title,
        doc_version=doc_version,
    )["chunks"]


def assert_projection_not_empty(projection: dict[str, Any]) -> None:
    """D6: no chunks → keep the parse facts, fail the attempt, never activate."""
    if not projection.get("chunks"):
        raise EmptyProjectionError("empty_projection")


def retrieval_payload(chunk: dict[str, Any], *, projection_write_token: str, is_searchable: bool) -> dict[str, Any]:
    """Shape one builder chunk for retrieval_chunks / Qdrant without renumbering."""
    return {
        "chunk_id": chunk["chunk_id"],
        "source_scope": "kb",
        "run_id": chunk["parse_run_id"],
        "doc_id": chunk["doc_id"],
        "doc_title": chunk.get("doc_title"),
        "doc_version": chunk.get("doc_version"),
        "page_no": chunk.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id"),
        "text": chunk["text"],
        "text_hash": chunk["text_hash"],
        "projection_write_token": projection_write_token,
        "visibility_scope": chunk.get("visibility_scope") or "user",
        "owner_user_id": chunk.get("owner_user_id"),
        "file_id": chunk.get("file_id"),
        "folder_id": chunk.get("folder_id"),
        "lifecycle_status": "active",
        "is_searchable": bool(is_searchable),
    }


# ---------------------------------------------------------------------------
# Retrieval Projection v3
#
# v2 above remains byte-for-byte compatible with the active ingest path.  The
# v3 API is additive until the v3 schema/activation owner wires it in.

RETRIEVAL_PROJECTION_V3_SCHEMA_VERSION = VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION
BODY_SOURCE_POLICY = "position_bound_body/v1"
DETERMINISTIC_UNICODE_TOKENIZER_VERSION = UNICODE_TOKENIZER_VERSION
DEFAULT_V3_CHILD_MAX_TOKENS = CHILD_TOKEN_CAP
DEFAULT_V3_TOKEN_OVERLAP = OVERSIZED_SENTENCE_OVERLAP_TOKENS
DEFAULT_V3_PARENT_MAX_TOKENS = PARENT_TOKEN_CAP


class ProjectionV3Error(ValueError):
    """The v3 projection cannot be deterministically built or replayed."""


def new_projection_id() -> str:
    return "drp_" + secrets.token_hex(16)


def deterministic_unicode_token_spans(text: str) -> list[dict[str, Any]]:
    """Compatibility dict view over the one project-owned tokenizer."""
    return [
        {
            "text": token.text,
            "char_start": token.char_start,
            "char_end": token.char_end,
        }
        for token in unicode_tokenizer_v1(text)
    ]


def lexical_analyze_unicode_v1(text: str) -> dict[str, Any]:
    """Compatibility receipt exposing the frozen analyzer/tokenizer identity."""
    tokens = deterministic_unicode_token_spans(text)
    return {
        "version": LEXICAL_ANALYZER_VERSION,
        "tokenizer_version": DETERMINISTIC_UNICODE_TOKENIZER_VERSION,
        "text": analyze_search_text(text),
        "token_count": len(tokens),
    }


def _trimmed_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def _sentence_char_spans(text: str) -> list[tuple[int, int]]:
    terminators = frozenset("。！？；!?;")
    closers = frozenset("\"'”’」』】）)]}")
    spans: list[tuple[int, int]] = []
    start = 0
    cursor = 0
    while cursor < len(text):
        cursor += 1
        previous = text[cursor - 1]
        period_boundary = previous == "." and (
            cursor == len(text) or text[cursor].isspace()
        )
        if previous not in terminators and not period_boundary:
            continue
        while cursor < len(text) and text[cursor] in closers:
            cursor += 1
        span = _trimmed_span(text, start, cursor)
        if span:
            spans.append(span)
        start = cursor
    span = _trimmed_span(text, start, len(text))
    if span:
        spans.append(span)
    return spans


def source_unit_token_windows(
    text: str,
    *,
    max_tokens: int = DEFAULT_V3_CHILD_MAX_TOKENS,
    overlap_tokens: int = DEFAULT_V3_TOKEN_OVERLAP,
) -> list[dict[str, Any]]:
    """Split one exact source unit at sentence boundaries, then token windows.

    A sentence is never split merely to fill a chunk.  Only a sentence that is
    itself oversized falls back to overlapping token windows.
    """
    source = str(text or "")
    if max_tokens <= 0:
        raise ProjectionV3Error("child_max_tokens_invalid")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ProjectionV3Error("token_overlap_invalid")
    all_tokens = deterministic_unicode_token_spans(source)
    if not all_tokens:
        return []
    if len(all_tokens) <= max_tokens:
        return [
            {
                "char_start": 0,
                "char_end": len(source),
                "text": source,
                "token_count": len(all_tokens),
                "split_kind": "source_unit",
                "window_index": 1,
                "window_count": 1,
            }
        ]

    sentence_spans = _sentence_char_spans(source)
    windows: list[dict[str, Any]] = []
    current_start: int | None = None
    current_end: int | None = None
    current_count = 0

    def _flush() -> None:
        nonlocal current_start, current_end, current_count
        if current_start is not None and current_end is not None:
            windows.append(
                {
                    "char_start": current_start,
                    "char_end": current_end,
                    "text": source[current_start:current_end],
                    "token_count": current_count,
                    "split_kind": "sentence_window",
                }
            )
        current_start = current_end = None
        current_count = 0

    for sentence_start, sentence_end in sentence_spans:
        sentence_tokens = [
            token
            for token in all_tokens
            if token["char_start"] >= sentence_start and token["char_end"] <= sentence_end
        ]
        if len(sentence_tokens) > max_tokens:
            _flush()
            step = max_tokens - overlap_tokens
            token_start = 0
            while token_start < len(sentence_tokens):
                token_slice = sentence_tokens[token_start : token_start + max_tokens]
                char_start = int(token_slice[0]["char_start"])
                char_end = int(token_slice[-1]["char_end"])
                windows.append(
                    {
                        "char_start": char_start,
                        "char_end": char_end,
                        "text": source[char_start:char_end],
                        "token_count": len(token_slice),
                        "split_kind": "oversized_sentence_token_window",
                    }
                )
                if token_start + max_tokens >= len(sentence_tokens):
                    break
                token_start += step
            continue
        if current_start is not None and current_count + len(sentence_tokens) > max_tokens:
            _flush()
        if current_start is None:
            current_start = sentence_start
        current_end = sentence_end
        current_count += len(sentence_tokens)
    _flush()
    count = len(windows)
    for index, window in enumerate(windows, start=1):
        window["window_index"] = index
        window["window_count"] = count
    return windows


def normalize_embedding_identity(value: dict[str, Any] | None) -> dict[str, Any]:
    """Return the exact embedding identity or fail closed for v3."""
    identity = value if isinstance(value, dict) else {}
    model = str(identity.get("model") or "").strip()
    revision = str(identity.get("revision") or "").strip()
    dimension = identity.get("dimension")
    if (
        not model
        or not revision
        or not isinstance(dimension, int)
        or isinstance(dimension, bool)
        or dimension <= 0
    ):
        raise ProjectionV3Error("embedding_identity_incomplete")
    try:
        return contract_embedding_identity(
            model=model,
            revision=revision,
            dimension=dimension,
        )
    except ValueError as exc:
        raise ProjectionV3Error(str(exc)) from exc


def projection_v3_identity_hash(
    *,
    document_ir_hash: str,
    annotation_hash: str,
    chunk_policy: dict[str, Any],
    lexical_analyzer_version: str,
    embedding_identity: dict[str, Any],
    table_page_safety_hash: str = "",
) -> str:
    if not str(document_ir_hash or "").strip():
        raise ProjectionV3Error("document_ir_hash_required")
    if not str(annotation_hash or "").strip():
        raise ProjectionV3Error("annotation_hash_required")
    embedding = normalize_embedding_identity(embedding_identity)
    base_identity = retrieval_projection_identity_hash(
        document_ir_hash=str(document_ir_hash),
        annotation_hash=str(annotation_hash),
        embedding_model=embedding["model"],
        embedding_revision=embedding["revision"],
        embedding_dimension=embedding["dimension"],
        projection_schema_version=RETRIEVAL_PROJECTION_V3_SCHEMA_VERSION,
        tokenizer_version=str(chunk_policy.get("tokenizer_version") or ""),
        lexical_analyzer_version=str(lexical_analyzer_version),
        child_max_tokens=int(chunk_policy.get("child_max_tokens") or 0),
        token_overlap=int(chunk_policy.get("token_overlap") or 0),
        parent_max_tokens=int(chunk_policy.get("parent_max_tokens") or 0),
        sentence_boundary_policy=str(chunk_policy.get("sentence_boundary_policy") or ""),
    )
    body_policy = chunk_policy.get("body_source_policy")
    if body_policy is not None:
        if body_policy != BODY_SOURCE_POLICY:
            raise ProjectionV3Error("body_source_policy_unsupported")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity,
                                        "body_source_policy": body_policy})
    reading_policy = chunk_policy.get("reading_group_policy")
    if reading_policy is not None:
        from app.services.document_reading_group_service import READING_GROUP_POLICY
        if reading_policy != READING_GROUP_POLICY:
            raise ProjectionV3Error("reading_group_policy_unsupported")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity, "reading_group_policy": reading_policy})
    figure_policy = chunk_policy.get("figure_text_policy")
    if figure_policy is not None:
        if figure_policy != FIGURE_TEXT_POLICY:
            raise ProjectionV3Error("figure_text_policy_invalid")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity,
                                        "figure_text_policy": figure_policy})
    caption_policy = chunk_policy.get("figure_caption_policy")
    if caption_policy is not None:
        if caption_policy != FIGURE_CAPTION_POLICY:
            raise ProjectionV3Error("figure_caption_policy_unsupported")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity,
                                        "figure_caption_policy": caption_policy})
    continuation_policy = chunk_policy.get("table_continuation_policy")
    if continuation_policy is not None:
        if continuation_policy not in TABLE_CONTINUATION_POLICIES:
            raise ProjectionV3Error("table_continuation_policy_unsupported")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity,
                                        "table_continuation_policy": continuation_policy})
    self_description_policy = chunk_policy.get("parser_self_description_policy")
    if self_description_policy is not None:
        if self_description_policy not in {PARSER_SELF_DESCRIPTION_POLICY, NON_BODY_POLICY}:
            raise ProjectionV3Error("parser_self_description_policy_unsupported")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity,
                                        "parser_self_description_policy": self_description_policy})
    search_policy = chunk_policy.get("search_text_policy")
    if search_policy is not None:
        if search_policy != SEARCH_TEXT_POLICY:
            raise ProjectionV3Error("search_text_policy_unsupported")
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity,
                                        "search_text_policy": search_policy})
    pages = chunk_policy.get(EXCLUDED_PAGES, [])
    if (not isinstance(pages, list) or any(type(p) is not int or p < 1 for p in pages)
            or pages != sorted(set(pages))):
        raise ProjectionV3Error("projection_ocr_pages_invalid")
    if pages:
        base_identity = canonical_hash({"base_projection_identity_hash": base_identity, EXCLUDED_PAGES: pages})
    if not str(table_page_safety_hash or "").strip():
        return base_identity
    return canonical_hash(
        {
            "base_projection_identity_hash": base_identity,
            "table_page_safety_hash": str(table_page_safety_hash),
            "degradation_mode": "exclude_pages",
        }
    )


def _v3_source_unit_id(kind: str, *values: Any) -> str:
    return "dsu_" + hashlib.sha256(canonical_json([kind, *values]).encode("utf-8")).hexdigest()[:32]


def _v3_chunk_id(projection_id: str, source_unit_id: str, window_index: int) -> str:
    digest = hashlib.sha256(
        canonical_json([projection_id, source_unit_id, int(window_index)]).encode("utf-8")
    ).hexdigest()[:40]
    return f"kbc_{digest}"


def _v3_parent_id(projection_id: str, structure_identity: str, parent_window_index: int) -> str:
    digest = hashlib.sha256(
        canonical_json([projection_id, structure_identity, int(parent_window_index)]).encode("utf-8")
    ).hexdigest()[:40]
    return f"dsp_{digest}"


_FIGURE_CAPTION = re.compile(r"^\s*(?:图|Fig(?:ure)?\.?)\s*\d")


def figure_caption(document_ir: dict[str, Any], figure: dict[str, Any]) -> str:
    """The figure's own caption; else the "图 N …/Figure N …" block right before or after it on its page."""
    own = figure.get("caption")
    if isinstance(own, list):
        own = " ".join(str((item.get("text") if isinstance(item, dict) else item) or "") for item in own)
    if _compact(own):
        return _compact(own)
    order = _int_or_none(figure.get("page_order_index"))
    if order is None:
        return ""
    near = [block for block in document_ir.get("blocks") or [] if isinstance(block, dict)
            and block.get("page_no") == figure.get("page_no")
            and _int_or_none(block.get("page_order_index")) in (order - 1, order + 1)
            and _FIGURE_CAPTION.match(str(block.get("text") or ""))]
    near.sort(key=lambda block: _int_or_none(block.get("page_order_index")) != order + 1)  # caption below first
    return _compact(near[0].get("text")) if near else ""


def _search_context(section_path: list[Any], *extra: str) -> str:
    pieces: list[str] = []
    path = " > ".join(_compact(value) for value in section_path if _compact(value))
    if path:
        pieces.append("章节：" + path)
    pieces.extend(_compact(value) for value in extra if _compact(value))
    return "\n".join(pieces)


def _combine_search_text(context: str, evidence_text: str) -> str:
    return f"{context}\n{evidence_text}" if context else evidence_text


def _projection_v3_hash_payload(projection: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "schema_version": projection.get("schema_version"),
        "projection_id": projection.get("projection_id"),
        "source_document_id": projection.get("source_document_id"),
        "parse_run_id": projection.get("parse_run_id"),
        "structure_annotation_id": projection.get("structure_annotation_id"),
        "annotation_hash": projection.get("annotation_hash"),
        "projection_identity_hash": projection.get("projection_identity_hash"),
        "chunks": [
            {
                key: chunk.get(key)
                for key in (
                    "chunk_id",
                    "chunk_kind",
                    "retrieval_tier",
                    "source_unit_id",
                    "window_index",
                    "window_count",
                    "char_start",
                    "char_end",
                    "evidence_text_hash",
                    "search_text_hash",
                    "semantic_parent_id",
                    "child_order_in_parent",
                    "section_path_json",
                    "structure_source_kind",
                    "resolution_status",
                    "source_ref",
                    "evidence_segments",
                )
            }
            for chunk in projection.get("chunks") or []
        ],
        "semantic_parents": projection.get("semantic_parents") or [],
        "excluded_units": projection.get("excluded_units") or [],
        "unit_coverage": projection.get("unit_coverage") or [],
    }
    if "reading_groups" in projection:
        payload["reading_groups"] = projection["reading_groups"]
    if projection.get("table_page_safety_hash"):
        payload["table_page_safety_hash"] = projection.get("table_page_safety_hash")
        payload["table_page_safety"] = (projection.get("stats") or {}).get(
            "table_page_safety"
        )
    return payload


def build_kb_retrieval_projection_v3(
    document: dict[str, Any],
    document_ir: dict[str, Any],
    annotation: dict[str, Any],
    *,
    projection_id: str,
    embedding_identity: dict[str, Any],
    table_page_safety: dict[str, Any] | None,
    ocr_excluded_pages: list[int] | None,
    previous_chunk_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply the current canonical KB projection rules without persisting anything."""
    return build_document_retrieval_projection_v3(
        document_ir,
        annotation,
        source_document_id=str(document["doc_id"]),
        parse_run_id=str(document_ir["parse_run_id"]),
        projection_id=projection_id,
        embedding_identity=embedding_identity,
        file_id=str(document.get("source_file_id") or ""),
        visibility_scope=str(document.get("visibility_scope") or "user"),
        owner_user_id=document.get("owner_user_id"),
        folder_id=document.get("folder_id"),
        doc_title=str(document.get("doc_title") or ""),
        doc_version=str(document.get("doc_version") or "uploaded"),
        table_page_safety=table_page_safety,
        figure_text_policy=FIGURE_TEXT_POLICY,
        ocr_excluded_pages=ocr_excluded_pages,
        previous_chunk_policy=previous_chunk_policy,
    )


def build_document_retrieval_projection_v3(
    document_ir: dict[str, Any],
    structure_annotation: dict[str, Any],
    *,
    source_document_id: str,
    parse_run_id: str,
    projection_id: str,
    embedding_identity: dict[str, Any] | None,
    file_id: str = "",
    visibility_scope: str = "user",
    owner_user_id: str | None = None,
    folder_id: str | None = None,
    doc_title: str = "",
    doc_version: str = "uploaded",
    child_max_tokens: int = DEFAULT_V3_CHILD_MAX_TOKENS,
    token_overlap: int = DEFAULT_V3_TOKEN_OVERLAP,
    parent_max_tokens: int = DEFAULT_V3_PARENT_MAX_TOKENS,
    table_page_safety: dict[str, Any] | None = None,
    figure_text_policy: str | None = None,
    ocr_excluded_pages: list[int] | None = None,
    cleanup_policy: str = "current",
    replay_chunk_policy: dict[str, Any] | None = None,
    previous_chunk_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Projection v3 without writing local/PG/Qdrant state."""
    from app.services.document_structure_annotation_service import (
        validate_document_structure_annotation,
    )

    document_key = str(source_document_id or "").strip()
    run_key = str(parse_run_id or "").strip()
    version_id = str(projection_id or "").strip()
    if not document_key:
        raise ProjectionV3Error("projection_document_required")
    if not run_key:
        raise ProjectionV3Error("projection_parse_run_required")
    if not version_id:
        raise ProjectionV3Error("projection_id_required")
    if str(document_ir.get("schema_version") or "") != "document_ir/v3":
        raise ProjectionV3Error("document_ir_v3_required")
    ir_hash = str(document_ir.get("ir_hash") or "").strip()
    if not ir_hash:
        raise ProjectionV3Error("document_ir_hash_required")
    if parent_max_tokens < child_max_tokens:
        raise ProjectionV3Error("parent_max_tokens_too_small")
    try:
        validate_document_structure_annotation(structure_annotation, document_ir=document_ir)
    except ValueError as exc:
        raise ProjectionV3Error(str(exc)) from exc
    if str(structure_annotation.get("source_document_id") or "") != document_key:
        raise ProjectionV3Error("annotation_document_scope_mismatch")
    if str(structure_annotation.get("parse_run_id") or "") != run_key:
        raise ProjectionV3Error("annotation_parse_run_scope_mismatch")

    # Historical replay uses its recorded policy. For a new projection,
    # preserve v1 only when the preceding same-source projection already used
    # v1 and the new rule makes no membership difference.
    legacy_ids = projection_parser_self_description_ids(document_ir)
    hits = non_body_hits(document_ir, skip_roles=EXCLUDED_BLOCK_ROLES, skip_kinds=VISUAL_BLOCK_KINDS)
    if replay_chunk_policy is not None:
        exclusion_version = replay_chunk_policy.get("parser_self_description_policy")
    elif cleanup_policy == "current":
        previous = (previous_chunk_policy or {}).get("parser_self_description_policy")
        if previous == PARSER_SELF_DESCRIPTION_POLICY and set(hits) == legacy_ids:
            exclusion_version = previous
        elif previous_chunk_policy is not None and previous is None and not hits:
            exclusion_version = None
        else:
            exclusion_version = NON_BODY_POLICY if hits or legacy_ids else None
    else:
        exclusion_version = PARSER_SELF_DESCRIPTION_POLICY if legacy_ids else None
    self_description_ids = (set(hits) if exclusion_version == NON_BODY_POLICY
                            else legacy_ids if exclusion_version == PARSER_SELF_DESCRIPTION_POLICY else set())
    self_description_policy = ({"parser_self_description_policy": exclusion_version}
                               if exclusion_version else {})
    ocr_pages = ocr_excluded_pages or []
    document_ir = filter_ir_for_ocr_quality(document_ir, ocr_pages)
    safety_hash = ""
    if table_page_safety is not None:
        from app.services.document_table_page_safety_service import (
            filter_document_ir_for_table_page_safety,
            validate_table_page_safety_receipt,
        )

        validate_table_page_safety_receipt(table_page_safety)
        safety_hash = str(table_page_safety["receipt_hash"])
        document_ir = filter_document_ir_for_table_page_safety(
            document_ir,
            table_page_safety,
        )
    embedding = normalize_embedding_identity(embedding_identity)
    from app.services.document_reading_group_service import READING_GROUP_POLICY, build_reading_groups
    chunk_policy = {
        "tokenizer_version": DETERMINISTIC_UNICODE_TOKENIZER_VERSION,
        "child_max_tokens": int(child_max_tokens),
        "token_overlap": int(token_overlap),
        "parent_max_tokens": int(parent_max_tokens),
        "sentence_boundary_policy": "unicode_sentence_then_oversized_token_window/v1",
        "reading_group_policy": READING_GROUP_POLICY,
        "body_source_policy": BODY_SOURCE_POLICY,
        "table_continuation_policy": TABLE_CONTINUATION_POLICY,
        **self_description_policy,
    }
    if ocr_pages:
        chunk_policy[EXCLUDED_PAGES] = ocr_pages
    if figure_text_policy not in {None, FIGURE_TEXT_POLICY}:
        raise ProjectionV3Error("figure_text_policy_invalid")
    if figure_text_policy:
        chunk_policy["figure_text_policy"] = figure_text_policy
        chunk_policy["figure_caption_policy"] = FIGURE_CAPTION_POLICY
    title = _compact(doc_title) or _compact(document_ir.get("source_title")) or "未命名文档"
    annotations = {
        (str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")): item
        for item in structure_annotation.get("unit_annotations") or []
    }
    if ocr_pages:
        # Keep context for sections with a wholly reliable span and ancestry.
        # A title or structural boundary from an excluded page cannot be
        # inherited by otherwise reliable evidence.
        nodes = {node["structure_node_id"]: node for node in structure_annotation.get("structure_nodes", [])}
        keep = set()
        for node in nodes.values():
            owner = node
            while owner:
                start, end = owner.get("start_page_number"), owner.get("end_page_number")
                if type(start) is not int or type(end) is not int or any(start <= page <= end for page in ocr_pages):
                    break
                owner = nodes.get(owner.get("parent_node_id"))
            else:
                keep.add(node["structure_node_id"])
        annotations = {key: item for key, item in annotations.items()
                       if all(not item.get(field) or item[field] in keep for field in
                              ("section_node_id", "semantic_group_node_id", "list_group_node_id"))}
    if self_description_ids:
        # A parser self-description that the structure rules took for a
        # heading must not reach search text or semantic parents through the
        # units it "owns"; those units keep their text but lose the context.
        nodes = {node["structure_node_id"]: node for node in structure_annotation.get("structure_nodes", [])}
        tainted = set()
        for node in nodes.values():
            owner = node
            while owner:
                if owner.get("heading_block_id") in self_description_ids:
                    tainted.add(node["structure_node_id"])
                    break
                owner = nodes.get(owner.get("parent_node_id"))
        annotations = {key: item for key, item in annotations.items()
                       if not any(item.get(field) in tainted for field in
                                  ("section_node_id", "semantic_group_node_id", "list_group_node_id"))}
    if table_page_safety is not None:
        # A retained unit remains usable without inherited headings.  Dropping
        # all annotation context is conservative and prevents an excluded-page
        # heading from contaminating search text or semantic parents.
        annotations = {}
    staged: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    coverage: dict[tuple[str, str], dict[str, Any]] = {}

    def _requires_verified_source_boundary(block: dict[str, Any]) -> bool:
        ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
        source_type = str(ref.get("source_type") or "").strip()
        role = str(block.get("role_hint") or "").strip().lower()
        kind = str(block.get("block_kind") or "").strip().lower()
        return (
            source_type in {"mineru_document_block", "structured_page_text_fallback"}
            and role not in {"header", "footer", "page_number"}
            and kind not in VISUAL_BLOCK_KINDS
        )

    def _begin_coverage(unit_kind: str, unit_id: str, source_unit_id: str) -> None:
        coverage[(unit_kind, unit_id)] = {
            "unit_kind": unit_kind,
            "unit_id": unit_id,
            "source_unit_id": source_unit_id,
            "status": "excluded_with_reason",
            "reason": "no_retrievable_content",
            "chunk_ids": [],
        }

    def _emit_windows(
        *,
        chunk_kind: str,
        unit_kind: str,
        unit_id: str,
        source_unit_id: str,
        page_no: Any,
        page_order_index: Any,
        paragraph_prefix: str,
        source_sort_index: int,
        evidence_source: str,
        source_ref: dict[str, Any],
        annotation: dict[str, Any] | None,
        search_extra: tuple[str, ...] = (),
        evidence_segments: list[dict[str, Any]] | None = None,
        char_offset: int = 0,
    ) -> None:
        windows = source_unit_token_windows(
            evidence_source,
            max_tokens=child_max_tokens,
            overlap_tokens=token_overlap,
        )
        if not windows:
            return
        resolved = str((annotation or {}).get("resolution_status") or "") == "resolved"
        section_path = list((annotation or {}).get("section_path_json") or []) if resolved else []
        group_key = None
        group_kind = None
        if unit_kind == "table" and resolved:
            # A referenced table keeps a table-local semantic parent instead of
            # being folded into the owning prose section. Unresolved table
            # relations remain parentless under the existing fail-closed rule.
            group_key = f"table:{unit_id}"
            group_kind = "table"
        elif resolved:
            group_key = str((annotation or {}).get("semantic_group_node_id") or "") or None
            if (annotation or {}).get("list_group_node_id"):
                group_kind = "list_group"
            elif (
                (annotation or {}).get("semantic_group_node_id")
                and (annotation or {}).get("semantic_group_node_id")
                != (annotation or {}).get("section_node_id")
            ):
                group_kind = "semantic_group"
            else:
                group_kind = "section"
        # A degraded projection deliberately discards every contextual hint,
        # including table-local linearizations. Keeping those hints would
        # violate the fail-closed isolation contract enforced by
        # ``validate_document_retrieval_projection_v3`` even when the table
        # itself is on a retained page.
        effective_search_extra = () if table_page_safety is not None else search_extra
        context = _search_context(section_path, *effective_search_extra)
        for window in windows:
            evidence_text = str(window["text"])
            search_text = _combine_search_text(context, evidence_text)
            evidence_hash = chunk_text_hash(evidence_text)
            search_hash = chunk_text_hash(search_text)
            window_index = int(window["window_index"])
            chunk_id = _v3_chunk_id(version_id, source_unit_id, window_index)
            ref = {
                **source_ref,
                "source_unit_id": source_unit_id,
                "char_start": char_offset + int(window["char_start"]),
                "char_end": char_offset + int(window["char_end"]),
                "window_index": window_index,
                "window_count": int(window["window_count"]),
            }
            staged.append(
                {
                    "chunk_id": chunk_id,
                    "projection_id": version_id,
                    "structure_annotation_id": structure_annotation["annotation_id"],
                    "chunk_kind": chunk_kind,
                    "retrieval_tier": "canonical",
                    "source_scope": "kb",
                    "run_id": run_key,
                    "parse_run_id": run_key,
                    "doc_id": document_key,
                    "file_id": str(file_id or "") or None,
                    "doc_title": title,
                    "doc_version": str(doc_version or "uploaded"),
                    "page_no": _int_or_none(page_no),
                    "page_order_index": _int_or_none(page_order_index),
                    "unit_index": window_index,
                    "paragraph_id": f"{paragraph_prefix}:window:{window_index}",
                    "source_unit_id": source_unit_id,
                    "window_index": window_index,
                    "window_count": int(window["window_count"]),
                    "char_start": char_offset + int(window["char_start"]),
                    "char_end": char_offset + int(window["char_end"]),
                    "token_count": int(window["token_count"]),
                    "split_kind": window["split_kind"],
                    "evidence_text": evidence_text,
                    "search_context": context,
                    "search_text": search_text,
                    "lexical_text": analyze_search_text(search_text),
                    "evidence_text_hash": evidence_hash,
                    "search_text_hash": search_hash,
                    # Compatibility readers must see exact evidence, never the
                    # structure-enriched search document.
                    "text": evidence_text,
                    "text_hash": evidence_hash,
                    "section_path_json": section_path,
                    "structure_source_kind": (annotation or {}).get("structure_source_kind") or "unresolved",
                    "resolution_status": "resolved" if resolved else "unresolved",
                    "semantic_parent_id": None,
                    "child_order_in_parent": None,
                    "source_ref": ref,
                    "evidence_segments": list(evidence_segments or []),
                    "visibility_scope": str(visibility_scope or "user"),
                    "owner_user_id": owner_user_id,
                    "folder_id": folder_id,
                    "lifecycle_status": "staged",
                    "_semantic_group_key": group_key,
                    "_semantic_group_kind": group_kind,
                    "_source_sort_index": int(source_sort_index),
                }
            )
            coverage[(unit_kind, unit_id)]["chunk_ids"].append(chunk_id)
        coverage[(unit_kind, unit_id)]["status"] = "returned"
        coverage[(unit_kind, unit_id)]["reason"] = None

    from app.services.document_label_heading_service import structural_ir_blocks
    rules = structure_annotation.get("ruleset_version")
    blocks = (structural_ir_blocks(document_ir,
        repair_reference_headings=rules in {"document_structure_rules/v14", "document_structure_rules/v15", "document_structure_rules/v16"},
        strict_context=rules in {"document_structure_rules/v15", "document_structure_rules/v16"})
        if rules in {"document_structure_rules/v13", "document_structure_rules/v14", "document_structure_rules/v15", "document_structure_rules/v16"}
        else document_ir.get("blocks") or [])
    original_blocks = {b["block_id"]: b for b in document_ir.get("blocks") or []}
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_id = str(block.get("block_id") or "").strip()
        if not block_id:
            continue
        annotation = annotations.get(("block", block_id))
        span = block.get("label_heading_span") or {}
        original = original_blocks[span.get("block_id", block_id)]
        source_unit_id = str((annotation or {}).get("source_unit_id") or _v3_source_unit_id("block", block_id))
        _begin_coverage("block", block_id, source_unit_id)
        role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
        block_kind = str(block.get("block_kind") or "").strip().lower()
        if role in EXCLUDED_BLOCK_ROLES:
            coverage[("block", block_id)]["reason"] = f"projection_policy_role_excluded:{role}"
            excluded.append(dict(coverage[("block", block_id)]))
            continue
        if block_kind in VISUAL_BLOCK_KINDS:
            coverage[("block", block_id)]["reason"] = f"projection_policy_visual_structure_excluded:{block_kind}"
            excluded.append(dict(coverage[("block", block_id)]))
            continue
        explicit_exclusion = str(block.get("retrieval_exclusion_reason") or "").strip()
        if explicit_exclusion:
            coverage[("block", block_id)]["reason"] = explicit_exclusion
            excluded.append(dict(coverage[("block", block_id)]))
            continue
        if original["block_id"] in self_description_ids:
            coverage[("block", block_id)]["reason"] = PARSER_SELF_DESCRIPTION_REASON
            if exclusion_version == NON_BODY_POLICY:
                coverage[("block", block_id)].update(hits[original["block_id"]])
            excluded.append(dict(coverage[("block", block_id)]))
            continue
        if (
            _requires_verified_source_boundary(block)
            and not mineru_ir.source_boundary_admitted(block.get("source_boundary_status"))
        ):
            boundary_reason = str(
                block.get("source_boundary_reason")
                or "source_boundary_receipt_missing"
            )
            coverage[("block", block_id)]["reason"] = (
                f"source_boundary_unresolved:{boundary_reason}"
            )
            excluded.append(dict(coverage[("block", block_id)]))
            continue
        if (block.get("source_ref") or {}).get("source_type") == "confirmed_document_text":
            from app.services.text_supplement_contract import validate_segmented_source

            validate_segmented_source(original, document_ir)
        # Positions and receipts bind the original IR block. Structural heading
        # children carry only char ranges into that block, never a new receipt.
        boundary = retrieval_source_boundary(original)
        _emit_windows(
            chunk_kind=_BLOCK_KIND_TO_CHUNK_KIND.get(block_kind, CHUNK_KIND_BODY),
            unit_kind="block",
            unit_id=block_id,
            source_unit_id=source_unit_id,
            page_no=block.get("page_no"),
            page_order_index=block.get("page_order_index"),
            paragraph_prefix=f"block:{block_id}",
            source_sort_index=span.get("char_start", 0),
            char_offset=span.get("char_start", 0),
            evidence_source=str(block.get("text") or ""),
            source_ref={
                "unit_kind": "block",
                "block_id": original["block_id"],
                **({"source_item_id": original["source_item_id"]} if original.get("source_item_id") else {}),
                "block_kind": original.get("block_kind"),
                "role_hint": original.get("role_hint"),
                **({"label_heading_span": span} if span else {}),
                "page_no": _int_or_none(block.get("page_no")),
                "page_order_index": _int_or_none(block.get("page_order_index")),
                "locator": block.get("locator") or mineru_ir._block_locator(
                    block.get("page_no"), block.get("page_order_index"), block.get("bbox")
                ),
                "bbox": (boundary or {}).get("bbox", original.get("bbox")),
                "source_fragment_coverage_status": (boundary or {}).get(
                    "source_fragment_coverage_status", block.get("source_fragment_coverage_status")
                ),
                "source_boundary_receipt": boundary,
                **({"page_text_repair": original["source_ref"]["page_text_repair"]}
                   if (original.get("source_ref") or {}).get("source_type") == "reviewed_page_text_repair" else {}),
                **({"program_recognition": document_ir["program_recognition"]}
                   if document_ir.get("program_recognition") else {}),
            },
            annotation=annotation,
        )
        if coverage[("block", block_id)]["status"] != "returned":
            coverage[("block", block_id)]["reason"] = "empty_source_unit"
            excluded.append(dict(coverage[("block", block_id)]))

    table_projection_ir = resolve_table_continuations(document_ir)
    continuation_kind = next(k for k, v in CONTINUATION_EVIDENCE_KINDS.items() if v == TABLE_CONTINUATION_POLICY)
    projected_tables = {str(t.get("table_id") or ""): t for t in table_projection_ir.get("tables") or []}
    cells_by_id = {
        str(cell.get("cell_id") or ""): cell
        for cell in table_projection_ir.get("table_cells") or []
        if isinstance(cell, dict) and str(cell.get("cell_id") or "")
    }
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for row in table_projection_ir.get("table_rows") or []:
        if isinstance(row, dict):
            rows_by_table.setdefault(str(row.get("table_id") or ""), []).append(row)
    for table in document_ir.get("tables") or []:
        if not isinstance(table, dict):
            continue
        table_id = str(table.get("table_id") or "").strip()
        if not table_id:
            continue
        annotation = annotations.get(("table", table_id))
        table_source_unit_id = str(
            (annotation or {}).get("source_unit_id") or _v3_source_unit_id("table", table_id)
        )
        _begin_coverage("table", table_id, table_source_unit_id)
        structure_status = str(table.get("structure_status") or "unknown")
        table_anchor = _int_or_none(page_order_at(table, table.get("page_no")))
        page_numbers = table.get("page_numbers") or [table.get("page_no")]
        # Cross-page footnotes retain their established table-level anchor.
        note_anchor = _int_or_none(table.get("page_order_index")) if len(page_numbers) > 1 else table_anchor
        emitted_before = len(staged)
        table_unit_cursor = 0
        for caption_index, caption in enumerate(table.get("caption") or [], start=1):
            table_unit_cursor += 1
            raw_caption = str(caption or "")
            evidence = f"表题：{_compact(raw_caption)}" if _compact(raw_caption) else ""
            unit_id = _v3_source_unit_id("table_caption", table_id, caption_index)
            _emit_windows(
                chunk_kind=CHUNK_KIND_TABLE_CAPTION,
                unit_kind="table",
                unit_id=table_id,
                source_unit_id=unit_id,
                page_no=table.get("page_no"),
                page_order_index=table_anchor,
                paragraph_prefix=f"table:{table_id}:caption:{caption_index}",
                source_sort_index=table_unit_cursor,
                evidence_source=evidence,
                source_ref={
                    "unit_kind": "table_caption",
                    "table_id": table_id,
                    "caption_index": caption_index,
                    "serialized_evidence_kind": "table_caption/v1",
                    "retrieval_representation": "natural_language_source",
                    "paired_structure_kind": "html",
                    "paired_structure_hash": table.get("structure_html_hash"),
                    "page_no": _int_or_none(table.get("page_no")),
                    "page_order_index": table_anchor,
                },
                annotation=annotation,
                search_extra=(f"表格结构状态：{structure_status}",),
                evidence_segments=[
                    {"kind": "caption", "index": caption_index, "text_hash": chunk_text_hash(raw_caption)}
                ],
            )
        for row in sorted(
            rows_by_table.get(table_id, []),
            key=lambda value: (
                _int_or_none(value.get("page_no")) if _int_or_none(value.get("page_no")) is not None else 1 << 30,
                _int_or_none(value.get("row_index")) or 0,
                str(value.get("row_id") or ""),
            ),
        ):
            row_id = str(row.get("row_id") or "").strip()
            if not row_id:
                continue
            table_unit_cursor += 1
            row_table = projected_tables[table_id]
            evidence = render_table_row(row_table, row, cells_by_id)
            linearization = linearize_table_row(row_table, row, cells_by_id)
            unit_id = _v3_source_unit_id("table_row", table_id, row_id)
            row_segments: list[dict[str, Any]] = [
                {
                    "kind": "continuation_caption" if row_table.get("_continuation_source_table_id") else "caption",
                    "index": index,
                    "text_hash": chunk_text_hash(str(value or "")),
                    **({"source_table_id": row_table["_continuation_source_table_id"]}
                       if row_table.get("_continuation_source_table_id") else {}),
                }
                for index, value in enumerate(row_table.get("caption") or [], start=1)
                if _compact(value)
            ]
            serialized_cell_ids = row_cell_ids_with_merged_origins(table, row)
            for cell_id in serialized_cell_ids:
                cell = cells_by_id.get(str(cell_id))
                if not cell or not _compact(cell.get("text")):
                    continue
                for header_index, header in enumerate(cell.get("header_path_json") or [], start=1):
                    header_text = _header_label(header)
                    if header_text:
                        row_segments.append(
                            {
                                "kind": "header",
                                "cell_id": str(cell_id),
                                "header_index": header_index,
                                "header_cell_id": (
                                    str(header.get("cell_id") or header.get("header_cell_id") or "") or None
                                    if isinstance(header, dict)
                                    else None
                                ),
                                "text_hash": chunk_text_hash(header_text),
                            }
                        )
                row_segments.append(
                    {
                        "kind": "cell",
                        "cell_id": str(cell_id),
                        "text_hash": chunk_text_hash(str(cell.get("text") or "")),
                    }
                )
            linked_footnotes, _ = _table_footnotes_for_row(table, row, cells_by_id)
            row_segments.extend(
                {
                    "kind": "footnote",
                    "index": index,
                    "text_hash": chunk_text_hash(value),
                }
                for index, value in linked_footnotes
            )
            _emit_windows(
                chunk_kind=CHUNK_KIND_TABLE_ROW,
                unit_kind="table",
                unit_id=table_id,
                source_unit_id=unit_id,
                page_no=row.get("page_no") or table.get("page_no"),
                page_order_index=_anchor_for_row(table, row),
                paragraph_prefix=f"table:{table_id}:row:{row_id}",
                source_sort_index=table_unit_cursor,
                evidence_source=evidence,
                source_ref={
                    "unit_kind": "table_row",
                    "table_id": table_id,
                    "row_id": row_id,
                    "row_index": _int_or_none(row.get("row_index")),
                    "cell_ids": serialized_cell_ids,
                    "serialized_evidence_kind": (
                        continuation_kind if row_table.get("_continuation_source_table_id") else "table_row/v1"
                    ),
                    "retrieval_representation": "natural_language_linearization",
                    "paired_structure_kind": "html",
                    "paired_structure_hash": table.get("structure_html_hash"),
                    "linearization_hash": chunk_text_hash(linearization) if linearization else "",
                    "page_no": _int_or_none(row.get("page_no") or table.get("page_no")),
                    "page_order_index": _anchor_for_row(table, row),
                    "bbox": table.get("bbox"),
                },
                annotation=annotation,
                search_extra=(f"表格结构状态：{structure_status}", linearization),
                evidence_segments=row_segments,
            )
        for footnote_index, footnote in enumerate(table.get("footnote") or [], start=1):
            table_unit_cursor += 1
            raw_footnote = str(footnote or "")
            evidence = f"表注：{_compact(raw_footnote)}" if _compact(raw_footnote) else ""
            unit_id = _v3_source_unit_id("table_footnote", table_id, footnote_index)
            note_proof = (table.get("reviewed_table_notes") or {}).get(str(footnote_index))
            _emit_windows(
                chunk_kind=CHUNK_KIND_TABLE_FOOTNOTE,
                unit_kind="table",
                unit_id=table_id,
                source_unit_id=unit_id,
                page_no=page_numbers[-1],
                page_order_index=note_anchor,
                paragraph_prefix=f"table:{table_id}:footnote:{footnote_index}",
                source_sort_index=table_unit_cursor,
                evidence_source=evidence,
                source_ref={
                    "unit_kind": "table_footnote",
                    "table_id": table_id,
                    "footnote_index": footnote_index,
                    **({"reviewed_table_note": note_proof} if note_proof else {}),
                    "serialized_evidence_kind": "table_footnote/v1",
                    "retrieval_representation": "natural_language_source",
                    "paired_structure_kind": "html",
                    "paired_structure_hash": table.get("structure_html_hash"),
                    "page_no": _int_or_none(page_numbers[-1]),
                    "page_order_index": note_anchor,
                },
                annotation=annotation,
                search_extra=(f"表格结构状态：{structure_status}",),
                evidence_segments=[
                    {"kind": "footnote", "index": footnote_index, "text_hash": chunk_text_hash(raw_footnote)}
                ],
            )
        if len(staged) == emitted_before:
            coverage[("table", table_id)]["reason"] = "no_retrievable_table_content"
            excluded.append(dict(coverage[("table", table_id)]))

    all_figure_nodes = [
        value for value in document_ir.get("figure_nodes") or [] if isinstance(value, dict)
    ]
    all_figure_edges = [
        value for value in document_ir.get("figure_edges") or [] if isinstance(value, dict)
    ]
    for figure in document_ir.get("figures") or []:
        if not isinstance(figure, dict):
            continue
        figure_id = str(figure.get("figure_id") or "").strip()
        if not figure_id:
            continue
        figure_source_unit_id = _v3_source_unit_id("figure", figure_id)
        _begin_coverage("figure", figure_id, figure_source_unit_id)
        text_node_ids = set()
        # Degraded table-page safety deliberately admits only blocks/tables:
        # its IR filter clears all figures, and its validator rejects figure
        # membership even on otherwise safe pages. Do not widen that contract.
        # Accepted whole graphs keep the legacy nodes/edges, without duplicating
        # their nodes as unreviewed text sources.
        if (figure_text_policy == FIGURE_TEXT_POLICY and table_page_safety is None
                and not graph_qa_eligible(figure)):
            caption = figure_caption(document_ir, figure)
            for node in all_figure_nodes:
                binding = figure_text_binding(document_ir, figure, node)
                if binding is None:
                    continue
                node_id = node["node_id"]
                text_node_ids.add(node_id)
                _emit_windows(
                    search_extra=(caption,) if caption else (),
                    chunk_kind=CHUNK_KIND_FIGURE_NODE, unit_kind="figure", unit_id=figure_id,
                    source_unit_id=_v3_source_unit_id(FIGURE_TEXT_KIND, figure_id, node_id),
                    page_no=figure["page_no"], page_order_index=figure.get("page_order_index"),
                    paragraph_prefix=f"figure:{figure_id}:node:{node_id}",
                    source_sort_index=len(text_node_ids), evidence_source=node["text"],
                    source_ref={"unit_kind": FIGURE_TEXT_KIND, "figure_text_policy": FIGURE_TEXT_POLICY,
                        "text_only": True, "figure_id": figure_id, "node_id": node_id,
                        "page_no": figure["page_no"], "projection_id": version_id,
                        "source_boundary_receipt": binding,
                        "window_policy": {"max_tokens": child_max_tokens, "overlap_tokens": token_overlap}}, annotation=None,
                )
        if not graph_qa_eligible(figure):
            if text_node_ids:
                continue
            coverage[("figure", figure_id)]["reason"] = "figure_graph_review_required"
            excluded.append(dict(coverage[("figure", figure_id)]))
            continue
        nodes = [
            value
            for value in all_figure_nodes
            if str(value.get("figure_id") or "") == figure_id
        ]
        edges = [
            value
            for value in all_figure_edges
            if str(value.get("figure_id") or "") == figure_id
        ]
        nodes_by_id = {
            str(value.get("node_id") or ""): value
            for value in nodes
            if str(value.get("node_id") or "")
        }
        edge_linearization = {
            str(edge.get("edge_id") or ""): linearize_figure_edge(figure, nodes, edge)
            for edge in edges
            if str(edge.get("edge_id") or "")
        }
        source_sort_index = 0
        for node in nodes:
            node_id = str(node.get("node_id") or "").strip()
            evidence = render_figure_node_evidence(node)
            if not node_id or not evidence:
                continue
            source_sort_index += 1
            _emit_windows(
                chunk_kind=CHUNK_KIND_FIGURE_NODE,
                unit_kind="figure",
                unit_id=figure_id,
                source_unit_id=_v3_source_unit_id("figure_node", figure_id, node_id),
                page_no=figure.get("page_no"),
                page_order_index=figure.get("page_order_index"),
                paragraph_prefix=f"figure:{figure_id}:node:{node_id}",
                source_sort_index=source_sort_index,
                evidence_source=evidence,
                source_ref={
                    "unit_kind": "figure_node",
                    "figure_id": figure_id,
                    "node_id": node_id,
                    "serialized_evidence_kind": "figure_node/v1",
                    "retrieval_representation": "natural_language_linearization",
                    "paired_structure_kind": "mermaid",
                    "paired_structure_hash": figure.get("structure_mermaid_hash"),
                    "graph_hash": figure.get("graph_hash"),
                    "asset_hash": figure.get("asset_hash"),
                    "page_no": _int_or_none(figure.get("page_no")),
                    "page_order_index": _int_or_none(figure.get("page_order_index")),
                    "bbox": figure.get("bbox"),
                    "crop_transform": figure.get("crop_transform"),
                },
                annotation=None,
                search_extra=(f"流程图节点：{_compact(node.get('text'))}",),
                evidence_segments=[
                    {"kind": "figure_node", "node_id": node_id, "text_hash": chunk_text_hash(str(node.get("text") or ""))}
                ],
            )
        for edge in edges:
            edge_id = str(edge.get("edge_id") or "").strip()
            evidence = render_figure_edge_evidence(edge, nodes_by_id)
            if not edge_id or not evidence:
                continue
            source_sort_index += 1
            linearization = edge_linearization.get(edge_id, "")
            _emit_windows(
                chunk_kind=CHUNK_KIND_FIGURE_EDGE,
                unit_kind="figure",
                unit_id=figure_id,
                source_unit_id=_v3_source_unit_id("figure_edge", figure_id, edge_id),
                page_no=figure.get("page_no"),
                page_order_index=figure.get("page_order_index"),
                paragraph_prefix=f"figure:{figure_id}:edge:{edge_id}",
                source_sort_index=source_sort_index,
                evidence_source=evidence,
                source_ref={
                    "unit_kind": "figure_edge",
                    "figure_id": figure_id,
                    "edge_id": edge_id,
                    "from_node_id": edge.get("from_node_id"),
                    "to_node_id": edge.get("to_node_id"),
                    "serialized_evidence_kind": "figure_edge/v1",
                    "retrieval_representation": "natural_language_linearization",
                    "paired_structure_kind": "mermaid",
                    "paired_structure_hash": figure.get("structure_mermaid_hash"),
                    "graph_hash": figure.get("graph_hash"),
                    "asset_hash": figure.get("asset_hash"),
                    "linearization_hash": chunk_text_hash(linearization) if linearization else "",
                    "page_no": _int_or_none(figure.get("page_no")),
                    "page_order_index": _int_or_none(figure.get("page_order_index")),
                    "bbox": figure.get("bbox"),
                    "crop_transform": figure.get("crop_transform"),
                },
                annotation=None,
                search_extra=(linearization,),
                evidence_segments=[
                    {
                        "kind": "figure_edge",
                        "edge_id": edge_id,
                        "from_node_id": edge.get("from_node_id"),
                        "to_node_id": edge.get("to_node_id"),
                        "condition_hash": chunk_text_hash(str(edge.get("condition_label") or "")),
                    }
                ],
            )
        if coverage[("figure", figure_id)]["status"] != "returned":
            coverage[("figure", figure_id)]["reason"] = "no_retrievable_figure_content"
            excluded.append(dict(coverage[("figure", figure_id)]))

    ordered = sorted(
        staged,
        key=lambda chunk: (
            chunk["page_no"] if chunk["page_no"] is not None else 1 << 30,
            chunk["page_order_index"] if chunk["page_order_index"] is not None else 1 << 30,
            chunk["_source_sort_index"],
            chunk["paragraph_id"],
            chunk["window_index"],
            chunk["chunk_id"],
        ),
    )
    if len(ordered) != len({chunk["chunk_id"] for chunk in ordered}):
        raise ProjectionV3Error("projection_duplicate_chunk_ids")

    derive_search = (replay_chunk_policy.get("search_text_policy") == SEARCH_TEXT_POLICY
                     if replay_chunk_policy is not None else cleanup_policy == "current")
    if derive_search:
        derived = _derive_projection_search_texts(document_ir, ordered)
        for chunk, search in zip(ordered, derived):
            if search != chunk["search_text"]:
                chunk_policy["search_text_policy"] = SEARCH_TEXT_POLICY
                chunk["search_text"] = search
                chunk["search_text_hash"] = chunk_text_hash(search)
                chunk["lexical_text"] = analyze_search_text(search)
    # Equal v1/v2 membership may retain the old head only while the entire
    # derived output is unchanged. A new formula projection records v2 and
    # its audit ledger, even when its exclusion membership was already right.
    if (replay_chunk_policy is None and cleanup_policy == "current"
            and (exclusion_version == PARSER_SELF_DESCRIPTION_POLICY
                 or (exclusion_version is None and legacy_ids))
            and chunk_policy.get("search_text_policy")):
        chunk_policy["parser_self_description_policy"] = NON_BODY_POLICY
        original_ids = {b["block_id"]: (b.get("label_heading_span") or {}).get("block_id", b["block_id"])
                        for b in blocks}
        for item in excluded:
            if item.get("reason") == PARSER_SELF_DESCRIPTION_REASON:
                item.update(hits[original_ids[item["unit_id"]]])
                coverage[(item["unit_kind"], item["unit_id"])].update(item)
    identity_hash = projection_v3_identity_hash(
        document_ir_hash=ir_hash,
        annotation_hash=str(structure_annotation["annotation_hash"]),
        chunk_policy=chunk_policy,
        lexical_analyzer_version=LEXICAL_ANALYZER_VERSION,
        embedding_identity=embedding,
        table_page_safety_hash=safety_hash,
    )

    parents: list[dict[str, Any]] = []
    active_group: str | None = None
    active_parent: dict[str, Any] | None = None
    group_window_counts: dict[str, int] = {}
    for chunk_order, chunk in enumerate(ordered):
        chunk["chunk_order"] = chunk_order
        chunk.pop("_source_sort_index")
        group = chunk.pop("_semantic_group_key")
        group_kind = chunk.pop("_semantic_group_kind")
        if not group:
            active_group = None
            active_parent = None
            continue
        if (
            active_group != group
            or active_parent is None
            or int(active_parent["token_count"]) + int(chunk["token_count"]) > parent_max_tokens
        ):
            window = group_window_counts.get(group, 0) + 1
            group_window_counts[group] = window
            active_parent = {
                "semantic_parent_id": _v3_parent_id(version_id, group, window),
                "projection_id": version_id,
                "structure_identity": group,
                "structure_kind": group_kind,
                "parent_window_index": window,
                "child_chunk_ids": [],
                "token_count": 0,
            }
            parents.append(active_parent)
            active_group = group
        chunk["semantic_parent_id"] = active_parent["semantic_parent_id"]
        chunk["child_order_in_parent"] = len(active_parent["child_chunk_ids"])
        active_parent["child_chunk_ids"].append(chunk["chunk_id"])
        active_parent["token_count"] += int(chunk["token_count"])

    unit_coverage = sorted(
        coverage.values(),
        key=lambda item: (item["unit_kind"], item["unit_id"]),
    )
    projection = {
        "schema_version": RETRIEVAL_PROJECTION_V3_SCHEMA_VERSION,
        "projection_id": version_id,
        "source_document_id": document_key,
        "parse_run_id": run_key,
        "structure_annotation_id": structure_annotation["annotation_id"],
        "document_ir_hash": ir_hash,
        "annotation_hash": structure_annotation["annotation_hash"],
        "chunk_policy": chunk_policy,
        "lexical_analyzer_version": LEXICAL_ANALYZER_VERSION,
        "embedding_identity": embedding,
        "projection_identity_hash": identity_hash,
        "chunks": ordered,
        "semantic_parents": parents,
        "excluded_units": excluded,
        "unit_coverage": unit_coverage,
        "stats": {
            "chunk_count": len(ordered),
            "parent_count": len(parents),
            "excluded_unit_count": len(excluded),
            "resolved_chunk_count": sum(1 for chunk in ordered if chunk["resolution_status"] == "resolved"),
            "unresolved_chunk_count": sum(1 for chunk in ordered if chunk["resolution_status"] == "unresolved"),
        },
    }
    if table_page_safety is not None:
        projection["table_page_safety_hash"] = safety_hash
        projection["stats"]["table_page_safety"] = table_page_safety
        projection["stats"]["table_page_safety_hash"] = safety_hash
    if ocr_pages:
        projection["stats"][EXCLUDED_PAGES] = ocr_pages
    projection["reading_groups"] = build_reading_groups(projection)
    group_by_chunk = {m["chunk_id"]: g["group_id"] for g in projection["reading_groups"] for m in g["members"]}
    for chunk in ordered:
        if chunk["chunk_id"] in group_by_chunk:
            chunk["source_ref"]["reading_group_id"] = group_by_chunk[chunk["chunk_id"]]
    projection["projection_hash"] = canonical_hash(_projection_v3_hash_payload(projection))
    return projection


def build_document_retrieval_chunks_v3(
    document_ir: dict[str, Any],
    structure_annotation: dict[str, Any],
    **kwargs: Any,
) -> list[dict[str, Any]]:
    return build_document_retrieval_projection_v3(
        document_ir,
        structure_annotation,
        **kwargs,
    )["chunks"]


def rebuild_v3_evidence_text(
    document_ir: dict[str, Any],
    chunk: dict[str, Any],
    *,
    continuation_views: dict[str, dict[str, Any]] | None = None,
    full_source: bool = False,
) -> str:
    """Rebuild from exact IR and range, with optional views scoped to that IR's validation."""
    ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
    unit_kind = str(ref.get("unit_kind") or "")
    serialized = ""
    if unit_kind == FIGURE_TEXT_KIND:
        try:
            return figure_text_from_ref(document_ir, ref)
        except ValueError as exc:
            raise ProjectionV3Error(str(exc)) from exc
    if unit_kind == "block":
        block_id = str(ref.get("block_id") or "")
        block = next(
            (value for value in document_ir.get("blocks") or [] if str(value.get("block_id") or "") == block_id),
            None,
        )
        if not block:
            raise ProjectionV3Error("evidence_source_unit_missing")
        serialized = str(block.get("text") or "")
    elif unit_kind in {"figure_node", "figure_edge"}:
        figure_id = str(ref.get("figure_id") or "")
        figure = next(
            (
                value
                for value in document_ir.get("figures") or []
                if str(value.get("figure_id") or "") == figure_id
            ),
            None,
        )
        if not figure or not graph_qa_eligible(figure):
            raise ProjectionV3Error("evidence_source_unit_missing")
        nodes_by_id = {
            str(value.get("node_id") or ""): value
            for value in document_ir.get("figure_nodes") or []
            if str(value.get("figure_id") or "") == figure_id
            and str(value.get("node_id") or "")
        }
        if unit_kind == "figure_node":
            node = nodes_by_id.get(str(ref.get("node_id") or ""))
            if not node:
                raise ProjectionV3Error("evidence_source_unit_missing")
            serialized = render_figure_node_evidence(node)
        else:
            edge_id = str(ref.get("edge_id") or "")
            edge = next(
                (
                    value
                    for value in document_ir.get("figure_edges") or []
                    if str(value.get("figure_id") or "") == figure_id
                    and str(value.get("edge_id") or "") == edge_id
                ),
                None,
            )
            if not edge:
                raise ProjectionV3Error("evidence_source_unit_missing")
            serialized = render_figure_edge_evidence(edge, nodes_by_id)
    else:
        table_id = str(ref.get("table_id") or "")
        table = next(
            (value for value in document_ir.get("tables") or [] if str(value.get("table_id") or "") == table_id),
            None,
        )
        if not table:
            raise ProjectionV3Error("evidence_source_unit_missing")
        if unit_kind == "table_caption":
            index = int(ref.get("caption_index") or 0)
            values = table.get("caption") or []
            if index <= 0 or index > len(values):
                raise ProjectionV3Error("evidence_source_unit_missing")
            serialized = f"表题：{_compact(values[index - 1])}"
        elif unit_kind == "table_footnote":
            index = int(ref.get("footnote_index") or 0)
            values = table.get("footnote") or []
            if index <= 0 or index > len(values):
                raise ProjectionV3Error("evidence_source_unit_missing")
            serialized = f"表注：{_compact(values[index - 1])}"
        elif unit_kind == "table_row":
            continuation_policy = CONTINUATION_EVIDENCE_KINDS.get(str(ref.get("serialized_evidence_kind") or ""))
            if continuation_policy:
                view = continuation_views.get(continuation_policy) if continuation_views is not None else None
                if view is None:
                    view = resolve_table_continuations(document_ir, policy=continuation_policy)
                    if continuation_views is not None:
                        continuation_views[continuation_policy] = view
                document_ir = view
                table = next(value for value in document_ir.get("tables") or [] if value.get("table_id") == table_id)
            row_id = str(ref.get("row_id") or "")
            row = next(
                (value for value in document_ir.get("table_rows") or [] if str(value.get("row_id") or "") == row_id),
                None,
            )
            if not row:
                raise ProjectionV3Error("evidence_source_unit_missing")
            cells = {
                str(value.get("cell_id") or ""): value
                for value in document_ir.get("table_cells") or []
                if str(value.get("cell_id") or "")
            }
            serialized = render_table_row(table, row, cells)
        else:
            raise ProjectionV3Error("evidence_source_kind_unsupported")
    if full_source:
        return serialized
    start = ref.get("char_start")
    end = ref.get("char_end")
    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(end, int)
        or isinstance(end, bool)
        or start < 0
        or end < start
        or end > len(serialized)
    ):
        raise ProjectionV3Error("evidence_char_range_invalid")
    return serialized[start:end]


def _source_occurrences(rendered: str, sources: dict[str, str]) -> list[tuple[str, int, int]]:
    """Map complete source constituents in the deterministic table rendering.

    Delimiters are the ones used by render_table_row and linearize_table_row.
    A shorter cell that happens to occur inside another constituent is never
    treated as a second source. Ambiguous overlapping mappings are discarded.
    """
    found = []
    for key, raw in sources.items():
        value = _compact(raw)
        if not value:
            continue
        offset = 0
        while True:
            start = rendered.find(value, offset)
            if start < 0:
                break
            end = start + len(value)
            offset = start + 1
            before = rendered[:start]
            after = rendered[end:]
            if (not before or before.endswith(("：", ": ", "；", " > ", "“", "\n"))) and (
                    not after or after.startswith(("；", ": ", " > ", "”", "\n"))):
                found.append((key, start, end))
    # A compacted source still occupies its interval, but cannot be changed.
    return [(key, start, end) for key, start, end in found
            if sources[key] == rendered[start:end]
            and not any(other != key and a < end and start < b
                        for other, a, b in found)]


def _derive_projection_search_texts(document_ir: dict[str, Any], chunks: list[dict]) -> list[str]:
    """Derive from full original constituents and ALL emitted window ranges.

    The caller may use this on staged chunks or persisted chunks. Nothing is
    written to the IR, source refs, offsets, or exact evidence.
    """
    from collections import defaultdict

    blocks = {b["block_id"]: b for b in document_ir.get("blocks") or []}
    sources: dict[str, str] = {}
    ranges: dict[str, list[tuple[int, int]]] = defaultdict(list)
    blocked = set()
    families = defaultdict(list)
    for key, block in blocks.items():
        raw = str(block.get("text") or "")
        sources[key] = raw
        if block.get("source_item_id"):
            families[block["source_item_id"]].append(key)
    for keys in families.values():
        if len(keys) > 1:
            blocked.update(keys)
    # A fragment can close several parser items after the opening item.
    ordered_blocks = sorted(blocks.values(), key=lambda b: (
        b.get("page_no") or 0, b.get("page_order_index") or 0))
    ordered_keys = [block["block_id"] for block in ordered_blocks]
    blocked.update(ordered_keys[index] for index in blocked_formula_fragments(
        [sources[key] for key in ordered_keys]))

    view = resolve_table_continuations(document_ir) if document_ir.get("tables") else document_ir
    cells = {c["cell_id"]: c for c in view.get("table_cells") or []}
    tables = {t["table_id"]: t for t in view.get("tables") or []}
    rows = {r["row_id"]: r for r in view.get("table_rows") or []}
    original_tables = {t["table_id"]: t for t in document_ir.get("tables") or []}
    bad_tables = {c["table_id"] for c in cells.values()
                  if has_open_formula(str(c.get("text") or ""))}
    for cell_id, cell in cells.items():
        key = f"table-cell:{cell_id}"
        sources[key] = str(cell.get("text") or "")
        if cell.get("table_id") in bad_tables:
            blocked.add(key)
    for table_id, table in original_tables.items():
        for kind in ("caption", "footnote"):
            for index, value in enumerate(table.get(kind) or [], start=1):
                key = _table_note_key(table_id, kind, index)
                sources[key] = str(value or "")
                if table_id in bad_tables:
                    blocked.add(key)
    for table in tables.values():
        # A continuation title is synthesized (possibly from several titles).
        # Do not edit a source title in only some of its representations.
        source_id = table.get("_continuation_source_table_id")
        if source_id:
            blocked.update(_table_note_key(source_id, "caption", index)
                           for index, _ in enumerate(original_tables[source_id].get("caption") or [], start=1))

    # Source paths are raw. Only an exact, unique, actually returned heading
    # can be normalized in other units' context.
    headings = defaultdict(list)
    for key, block in blocks.items():
        if block.get("role_hint") == "heading" or block.get("block_kind") == "section_heading":
            headings[sources[key]].append(key)

    def exact_occurrences(rendered, occurrences):
        exact = []
        for key, a, b in occurrences:
            if sources.get(key) == rendered[a:b]:
                exact.append((key, a, b))
            else:
                # Compaction or a stale header copy cannot authorize a change
                # in any representation of this source cell/title/note.
                blocked.add(key)
        return exact

    mappings = []
    full_table_sources = {}
    for chunk in chunks:
        ref = chunk.get("source_ref") or {}
        kind = ref.get("unit_kind")
        context = str(chunk.get("search_context") or "")
        start, end = chunk["char_start"], chunk["char_end"]
        source_occurrences = []
        context_occurrences = []
        if kind == "block":
            key = ref.get("block_id")
            if key in sources:
                source_occurrences = [(key, 0, len(sources[key]))]
        elif kind in {"table_caption", "table_footnote", "table_row"}:
            table_id = ref.get("table_id")
            unit_id = chunk["source_unit_id"]
            if unit_id not in full_table_sources:
                evidence_spans = []
                linear_spans = []
                linearization = ""
                if kind == "table_row":
                    table, row = tables[table_id], rows[ref["row_id"]]
                    full = render_table_row(table, row, cells, source_spans=evidence_spans)
                    linearization = linearize_table_row(table, row, cells, source_spans=linear_spans)
                else:
                    note_kind = kind.removeprefix("table_")
                    key = _table_note_key(table_id, note_kind, ref[f"{note_kind}_index"])
                    raw = _compact(sources[key])
                    prefix = "表题：" if note_kind == "caption" else "表注："
                    full = prefix + raw
                    evidence_spans.append((key, len(prefix), len(full)))
                if table_id in bad_tables:
                    blocked.update(key for key, _, _ in evidence_spans + linear_spans)
                full_table_sources[unit_id] = (
                    exact_occurrences(full, evidence_spans), linearization,
                    exact_occurrences(linearization, linear_spans))
            source_occurrences, linearization, linear_occurrences = full_table_sources[unit_id]
            if linearization and context.endswith(linearization):
                offset = len(context) - len(linearization)
                if offset == 0 or context[offset - 1] == "\n":
                    context_occurrences.extend((key, a + offset, b + offset)
                                               for key, a, b in linear_occurrences)
        for key, a, b in source_occurrences:
            if a < end and start < b:
                ranges[key].append((max(start, a) - a, min(end, b) - a))
        section_path = chunk.get("section_path_json") or []
        heading_context = _search_context(section_path)
        heading_sources = {}
        for title in section_path:
            keys = headings.get(str(title), [])
            if len(keys) == 1:
                heading_sources[keys[0]] = sources[keys[0]]
        if heading_context and context.startswith(heading_context):
            context_occurrences.extend(_source_occurrences(heading_context, heading_sources))
        mappings.append((source_occurrences, context_occurrences))

    edits = {key: formula_edits(sources[key], windows) for key, windows in ranges.items()
             if key not in blocked and key in sources}

    def mapped_edits(occurrences, start, end):
        return sorted((FormulaEdit(a + edit.start - start, a + edit.end - start, edit.replacement)
                       for key, a, b in occurrences for edit in edits.get(key, [])
                       if start <= a + edit.start < a + edit.end <= min(end, b)),
                      key=lambda edit: edit.start)

    results = []
    for chunk, (evidence_occurrences, context_occurrences) in zip(chunks, mappings):
        evidence = str(chunk.get("evidence_text") or "")
        context = str(chunk.get("search_context") or "")
        derived_evidence = apply_formula_edits(evidence, mapped_edits(
            evidence_occurrences, chunk["char_start"], chunk["char_end"]))
        derived_context = apply_formula_edits(context, mapped_edits(context_occurrences, 0, len(context)))
        results.append(_combine_search_text(derived_context, derived_evidence))
    return results


def projection_display_text(chunk: dict[str, Any]) -> str:
    """The exact projected window's readable representation, without context.

    The raw evidence remains the citation and copy authority. This function
    never attempts to convert an arbitrary excerpt in isolation.
    """
    context = str(chunk.get("search_context") or "")
    search = str(chunk.get("search_text") or "")
    return search.split("\n", context.count("\n") + 1)[-1] if context else search


def validate_document_retrieval_projection_v3(
    projection: dict[str, Any],
    *,
    document_ir: dict[str, Any] | None = None,
    structure_annotation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if str(projection.get("schema_version") or "") != RETRIEVAL_PROJECTION_V3_SCHEMA_VERSION:
        raise ProjectionV3Error("projection_schema_mismatch")
    for field in (
        "projection_id",
        "source_document_id",
        "parse_run_id",
        "structure_annotation_id",
        "document_ir_hash",
        "annotation_hash",
        "projection_identity_hash",
        "projection_hash",
    ):
        if not str(projection.get(field) or "").strip():
            raise ProjectionV3Error(f"projection_field_required:{field}")
    expected_identity = projection_v3_identity_hash(
        document_ir_hash=str(projection["document_ir_hash"]),
        annotation_hash=str(projection["annotation_hash"]),
        chunk_policy=dict(projection.get("chunk_policy") or {}),
        lexical_analyzer_version=str(projection.get("lexical_analyzer_version") or ""),
        embedding_identity=dict(projection.get("embedding_identity") or {}),
        table_page_safety_hash=str(projection.get("table_page_safety_hash") or ""),
    )
    if str(projection["projection_identity_hash"]) != expected_identity:
        raise ProjectionV3Error("projection_identity_mismatch")
    if str(projection["projection_hash"]) != canonical_hash(_projection_v3_hash_payload(projection)):
        raise ProjectionV3Error("projection_hash_mismatch")
    original_ir = document_ir
    pages = (projection.get("chunk_policy") or {}).get(EXCLUDED_PAGES, [])
    if pages != (projection.get("stats") or {}).get(EXCLUDED_PAGES, []):
        raise ProjectionV3Error("projection_ocr_pages_mismatch")
    if document_ir is not None:
        if EXCLUDED_PAGES in document_ir and document_ir[EXCLUDED_PAGES] != pages:
            raise ProjectionV3Error("projection_ocr_pages_mismatch")
        exclusion_version = (projection.get("chunk_policy") or {}).get("parser_self_description_policy")
        if exclusion_version:
            hits = (non_body_hits(document_ir, skip_roles=EXCLUDED_BLOCK_ROLES, skip_kinds=VISUAL_BLOCK_KINDS)
                    if exclusion_version == NON_BODY_POLICY else {})
            hidden = set(hits) if exclusion_version == NON_BODY_POLICY else projection_parser_self_description_ids(document_ir)
            if exclusion_version == NON_BODY_POLICY:
                for item in projection.get("excluded_units") or []:
                    if item.get("rule_version") == NON_BODY_POLICY or item.get("reason") == PARSER_SELF_DESCRIPTION_REASON:
                        expected = hits.get(item.get("block_id"))
                        if not expected or any(item.get(k) != v for k, v in expected.items()):
                            raise ProjectionV3Error("projection_non_body_audit_mismatch")
            if any(str((chunk.get("source_ref") or {}).get("block_id") or "") in hidden
                   for chunk in projection.get("chunks") or []):
                raise ProjectionV3Error("projection_parser_self_description_returned")
        document_ir = filter_ir_for_ocr_quality(document_ir, pages)
    from app.services.document_reading_group_service import validate_reading_groups
    try:
        validate_reading_groups(projection, document_ir=document_ir)
    except ValueError as exc:
        raise ProjectionV3Error(str(exc)) from exc

    chunks = list(projection.get("chunks") or [])
    chunk_ids = [str(chunk.get("chunk_id") or "") for chunk in chunks]
    if not all(chunk_ids) or len(chunk_ids) != len(set(chunk_ids)):
        raise ProjectionV3Error("projection_duplicate_chunk_ids")
    parents = list(projection.get("semantic_parents") or [])
    parent_by_id = {str(parent.get("semantic_parent_id") or ""): parent for parent in parents}
    if "" in parent_by_id or len(parent_by_id) != len(parents):
        raise ProjectionV3Error("projection_duplicate_parent_ids")
    stats = projection.get("stats") if isinstance(projection.get("stats"), dict) else {}
    safety_receipt = stats.get("table_page_safety")
    if safety_receipt is not None or projection.get("table_page_safety_hash"):
        from app.services.document_table_page_safety_service import (
            filter_document_ir_for_table_page_safety,
            validate_table_page_safety_receipt,
        )

        try:
            validate_table_page_safety_receipt(safety_receipt)
        except ValueError as exc:
            raise ProjectionV3Error(str(exc)) from exc
        safety_hash = str(safety_receipt.get("receipt_hash") or "")
        if (
            str(projection.get("table_page_safety_hash") or "") != safety_hash
            or str(stats.get("table_page_safety_hash") or "") != safety_hash
        ):
            raise ProjectionV3Error("projection_table_page_safety_mismatch")
        if document_ir is not None:
            safe_ir = filter_document_ir_for_table_page_safety(document_ir, safety_receipt)
            safe_block_ids = {
                str(item.get("block_id") or "") for item in safe_ir.get("blocks") or []
            }
            safe_table_ids = {
                str(item.get("table_id") or "") for item in safe_ir.get("tables") or []
            }
            for chunk in projection.get("chunks") or []:
                ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
                unit_kind = str(ref.get("unit_kind") or "")
                if unit_kind == "block":
                    safe = str(ref.get("block_id") or "") in safe_block_ids
                elif unit_kind.startswith("table_"):
                    safe = str(ref.get("table_id") or "") in safe_table_ids
                else:
                    safe = False
                if not safe:
                    raise ProjectionV3Error("projection_excluded_page_membership")
                if (
                    chunk.get("search_context")
                    or chunk.get("section_path_json")
                    or chunk.get("semantic_parent_id") is not None
                    or str(chunk.get("resolution_status") or "") != "unresolved"
                ):
                    raise ProjectionV3Error("projection_degraded_context_not_isolated")
    expected_stats = {
        "chunk_count": len(chunks),
        "parent_count": len(parents),
        "excluded_unit_count": len(projection.get("excluded_units") or []),
        "resolved_chunk_count": sum(
            1 for chunk in chunks if chunk.get("resolution_status") == "resolved"
        ),
        "unresolved_chunk_count": sum(
            1 for chunk in chunks if chunk.get("resolution_status") == "unresolved"
        ),
    }
    if any(stats.get(key) != value for key, value in expected_stats.items()):
        raise ProjectionV3Error("projection_stats_mismatch")
    continuation_views: dict[str, dict[str, Any]] = {}
    search_policy = (projection.get("chunk_policy") or {}).get("search_text_policy")
    search_ir = (filter_document_ir_for_table_page_safety(document_ir, safety_receipt)
                 if document_ir is not None and safety_receipt is not None else document_ir)
    expected_searches = (_derive_projection_search_texts(search_ir, chunks)
                         if search_policy and search_ir is not None else None)
    for chunk_index, chunk in enumerate(chunks):
        if chunk.get("page_no") in pages:
            raise ProjectionV3Error("projection_excluded_page_membership")
        ref = chunk.get("source_ref") or {}
        if ref.get("unit_kind") == FIGURE_TEXT_KIND:
            if (projection.get("chunk_policy", {}).get("figure_text_policy") != FIGURE_TEXT_POLICY
                    or ref.get("projection_id") != projection.get("projection_id")
                    or chunk.get("projection_id") != ref.get("projection_id")
                    or chunk.get("doc_id") != projection.get("source_document_id")
                    or chunk.get("parse_run_id") != projection.get("parse_run_id")
                    or ref.get("source_boundary_receipt", {}).get("document_ir_hash") != projection.get("document_ir_hash")
                    or ref.get("source_boundary_receipt", {}).get("document_id") != chunk.get("doc_id")
                    or ref.get("source_boundary_receipt", {}).get("parse_run_id") != chunk.get("parse_run_id")
                    or ref.get("page_no") != chunk.get("page_no")
                    or ref.get("window_policy") != {"max_tokens": projection["chunk_policy"]["child_max_tokens"],
                                                     "overlap_tokens": projection["chunk_policy"]["token_overlap"]}):
                raise ProjectionV3Error("figure_text_projection_binding_invalid")
        if str(chunk.get("retrieval_tier") or "") != "canonical":
            raise ProjectionV3Error("projection_retrieval_tier_invalid")
        evidence = str(chunk.get("evidence_text") or "")
        search = str(chunk.get("search_text") or "")
        context = str(chunk.get("search_context") or "")
        if chunk.get("text") != evidence or chunk.get("text_hash") != chunk.get("evidence_text_hash"):
            raise ProjectionV3Error("projection_evidence_compatibility_mismatch")
        if chunk_text_hash(evidence) != str(chunk.get("evidence_text_hash") or ""):
            raise ProjectionV3Error("projection_evidence_hash_mismatch")
        if chunk_text_hash(search) != str(chunk.get("search_text_hash") or ""):
            raise ProjectionV3Error("projection_search_hash_mismatch")
        if ((not search_policy and search != _combine_search_text(context, evidence))
                or (expected_searches is not None and search != expected_searches[chunk_index])):
            raise ProjectionV3Error("projection_search_text_mismatch")
        if search_policy and not preserves_digit_runs(_combine_search_text(context, evidence), search):
            raise ProjectionV3Error("projection_search_text_mismatch")
        if analyze_search_text(search) != str(chunk.get("lexical_text") or ""):
            raise ProjectionV3Error("projection_lexical_text_mismatch")
        parent_id = chunk.get("semantic_parent_id")
        if str(chunk.get("resolution_status") or "") == "unresolved" and parent_id is not None:
            raise ProjectionV3Error("unresolved_child_has_parent")
        if parent_id and str(parent_id) not in parent_by_id:
            raise ProjectionV3Error("projection_parent_missing")
        if document_ir is not None:
            rebuilt = rebuild_v3_evidence_text(document_ir, chunk, continuation_views=continuation_views)
            if rebuilt != evidence:
                raise ProjectionV3Error("projection_evidence_replay_mismatch")
            ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
            if str(ref.get("unit_kind") or "") == "block":
                block_id = str(ref.get("block_id") or "")
                block = next(
                    (
                        value
                        for value in document_ir.get("blocks") or []
                        if str(value.get("block_id") or "") == block_id
                    ),
                    None,
                )
                if not isinstance(block, dict):
                    raise ProjectionV3Error("projection_source_block_missing")
                if ref.get("source_item_id") is not None and ref["source_item_id"] != block.get("source_item_id"):
                    raise ProjectionV3Error("projection_source_item_mismatch")
                boundary = (
                    block.get("source_boundary_receipt")
                    if isinstance(block.get("source_boundary_receipt"), dict)
                    else None
                )
                chunk_boundary = (
                    ref.get("source_boundary_receipt")
                    if isinstance(ref.get("source_boundary_receipt"), dict)
                    else None
                )
                source_type = str(
                    (block.get("source_ref") or {}).get("source_type")
                    if isinstance(block.get("source_ref"), dict)
                    else ""
                )
                if source_type == "confirmed_document_text":
                    from app.services.text_supplement_contract import validate_segmented_source

                    validate_segmented_source(block, document_ir)
                    if not retrieval_source_boundary_matches(block, chunk_boundary):
                        raise ProjectionV3Error("projection_source_boundary_receipt_mismatch")
                if source_type in {
                    "mineru_document_block",
                    "structured_page_text_fallback",
                } and str(block.get("block_kind") or "").lower() not in VISUAL_BLOCK_KINDS:
                    role = str(block.get("role_hint") or "").lower()
                    if role not in {"header", "footer", "page_number"}:
                        verified_proof = bool(
                            boundary and boundary.get("status") == "verified"
                            and str(boundary.get("source_page_text_hash") or "").startswith("sha256:")
                            and str(boundary.get("source_bbox_text_hash") or "").startswith("sha256:")
                            and str(boundary.get("verifier_engine") or "").startswith("pymupdf/")
                        )
                        ocr_proof = bool(
                            boundary and source_type == "mineru_document_block"
                            and boundary.get("status") == "ocr_accepted"
                            and boundary.get("contract_version") == "ocr_accepted_unmappable_text_layer/v1"
                            and boundary.get("reason") == "text_layer_unmappable"
                            and boundary.get("source_fragment_coverage_status") == "complete"
                            and boundary.get("verifier_engine") is None
                        )
                        if (boundary and document_ir.get("mineru_content_policy") == mineru_ir.MINERU_CONTENT_POLICY
                            and source_type == "mineru_document_block"
                            and boundary.get("contract_version") == mineru_ir.MINERU_CONTENT_POLICY):
                            ocr_proof = (boundary.get("status") == "ocr_accepted"
                                and boundary.get("reason") == "mineru_source_bound"
                                and boundary.get("source_fragment_coverage_status") == "complete"
                                and boundary.get("verifier_engine") is None
                                and boundary.get("source_item_id") == block.get("source_item_id")
                                and type(boundary.get("source_page_count")) is int
                                and type(boundary.get("page_no")) is int
                                and 1 <= boundary["page_no"] <= boundary["source_page_count"])
                        if (
                            not boundary
                            or not (verified_proof or ocr_proof)
                            or not (retrieval_source_boundary_matches(block, chunk_boundary)
                                if projection.get("chunk_policy", {}).get("body_source_policy") == BODY_SOURCE_POLICY
                                else chunk_boundary == boundary)
                            or boundary.get("page_no") != chunk.get("page_no")
                            or block.get("page_no") != chunk.get("page_no")
                            or boundary.get("bbox") != ref.get("bbox")
                            or boundary.get("bbox") != block.get("bbox")
                            or boundary.get("source_file_sha256")
                            != document_ir.get("source_file_sha256")
                            or boundary.get("parser_text_hash")
                            != chunk_text_hash(str(block.get("text") or ""))
                        ):
                            raise ProjectionV3Error(
                                "projection_source_boundary_receipt_mismatch"
                            )
    for parent_id, parent in parent_by_id.items():
        children = list(parent.get("child_chunk_ids") or [])
        actual = [chunk["chunk_id"] for chunk in chunks if chunk.get("semantic_parent_id") == parent_id]
        if children != actual:
            raise ProjectionV3Error("projection_parent_membership_mismatch")
        for index, child_id in enumerate(children):
            child = next(chunk for chunk in chunks if chunk["chunk_id"] == child_id)
            if child.get("child_order_in_parent") != index:
                raise ProjectionV3Error("projection_parent_order_mismatch")
        if int(parent.get("token_count") or 0) != sum(
            int(next(chunk for chunk in chunks if chunk["chunk_id"] == child_id).get("token_count") or 0)
            for child_id in children
        ):
            raise ProjectionV3Error("projection_parent_token_count_mismatch")
    coverage = list(projection.get("unit_coverage") or [])
    coverage_keys = [(str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")) for item in coverage]
    if not all(kind and unit_id for kind, unit_id in coverage_keys) or len(coverage_keys) != len(set(coverage_keys)):
        raise ProjectionV3Error("projection_unit_coverage_invalid")
    chunk_id_set = set(chunk_ids)
    for item in coverage:
        returned_ids = list(item.get("chunk_ids") or [])
        if any(chunk_id not in chunk_id_set for chunk_id in returned_ids):
            raise ProjectionV3Error("projection_unit_coverage_chunk_missing")
        if item.get("status") == "returned" and not returned_ids:
            raise ProjectionV3Error("projection_unit_coverage_silent_drop")
        if item.get("status") == "excluded_with_reason" and not str(item.get("reason") or ""):
            raise ProjectionV3Error("projection_unit_coverage_reason_missing")
    if document_ir is not None and str(document_ir.get("ir_hash") or "") != str(projection["document_ir_hash"]):
        raise ProjectionV3Error("projection_document_ir_hash_mismatch")
    if structure_annotation is not None:
        if str(structure_annotation.get("annotation_id") or "") != str(projection["structure_annotation_id"]):
            raise ProjectionV3Error("projection_annotation_id_mismatch")
        if str(structure_annotation.get("annotation_hash") or "") != str(projection["annotation_hash"]):
            raise ProjectionV3Error("projection_annotation_hash_mismatch")
        policy = projection["chunk_policy"]
        if original_ir is not None and (search_policy or policy.get("parser_self_description_policy") == NON_BODY_POLICY):
            first = chunks[0] if chunks else {}
            replay = build_document_retrieval_projection_v3(
                original_ir, structure_annotation,
                source_document_id=projection["source_document_id"], parse_run_id=projection["parse_run_id"],
                projection_id=projection["projection_id"], embedding_identity=projection["embedding_identity"],
                file_id=first.get("file_id") or "", visibility_scope=first.get("visibility_scope") or "user",
                owner_user_id=first.get("owner_user_id"), folder_id=first.get("folder_id"),
                doc_title=first.get("doc_title") or "", doc_version=first.get("doc_version") or "uploaded",
                child_max_tokens=policy["child_max_tokens"], token_overlap=policy["token_overlap"],
                parent_max_tokens=policy["parent_max_tokens"], table_page_safety=safety_receipt,
                figure_text_policy=policy.get("figure_text_policy"), ocr_excluded_pages=pages,
                replay_chunk_policy=policy,
            )
            if replay["projection_hash"] != projection["projection_hash"]:
                raise ProjectionV3Error("projection_cleanup_replay_mismatch")
    return projection


def retrieval_payload_v3(
    chunk: dict[str, Any],
    *,
    projection_write_token: str,
    is_searchable: bool,
) -> dict[str, Any]:
    """Shape a v3 child for PG/Qdrant; parent rows are never emitted here."""
    return {
        "chunk_id": chunk["chunk_id"],
        "retrieval_tier": chunk["retrieval_tier"],
        "source_scope": "kb",
        "run_id": chunk["parse_run_id"],
        "parse_run_id": chunk["parse_run_id"],
        "projection_id": chunk["projection_id"],
        "structure_annotation_id": chunk["structure_annotation_id"],
        "doc_id": chunk["doc_id"],
        "doc_title": chunk.get("doc_title"),
        "doc_version": chunk.get("doc_version"),
        "page_no": chunk.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id"),
        "source_unit_id": chunk.get("source_unit_id"),
        "semantic_parent_id": chunk.get("semantic_parent_id"),
        "child_order_in_parent": chunk.get("child_order_in_parent"),
        "evidence_text": chunk["evidence_text"],
        "search_text": chunk["search_text"],
        "lexical_text": chunk["lexical_text"],
        "evidence_text_hash": chunk["evidence_text_hash"],
        "search_text_hash": chunk["search_text_hash"],
        "text": chunk["evidence_text"],
        "text_hash": chunk["evidence_text_hash"],
        "source_ref": chunk.get("source_ref") or {},
        "projection_write_token": projection_write_token,
        "visibility_scope": chunk.get("visibility_scope") or "user",
        "owner_user_id": chunk.get("owner_user_id"),
        "file_id": chunk.get("file_id"),
        "folder_id": chunk.get("folder_id"),
        "lifecycle_status": "staged",
        "is_searchable": bool(is_searchable),
    }
