"""Deterministic checks on source units, before they are split for search."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable

REJECT_CODE = "ocr_quality_rejected"
UNRELIABLE = "unreliable"
PARTIAL = "partial"
PARTIAL_CODE = "ocr_quality_pages_excluded"
EXCLUDED_PAGES = "ocr_excluded_page_numbers"
CONFIRMED_TEXT_POLICY = "ocr_confirmed_text_policy"
REPLACE_SOURCE_MESSAGE = "识别结果质量差：原件可能模糊、过密或倾斜，请上传清晰的扫描件或电子版。"

_OCR_SOURCES = {"mineru", "mineru_table_first", "vlm_ocr", "force_vlm_ocr"}
_LOOP = re.compile(r"([^\W_][\s\S]{0,29}?)\1{3,}")
_NON_CONTENT = re.compile(r"\\[a-zA-Z]+|[{}\s]")
_SENTENCE_BREAK = re.compile(r"[。；;\n]")
_SENTENCE_NUMBER = re.compile(r"^[a-z0-9（(]{1,3}[)）.、]")


@dataclass(frozen=True)
class SourceUnit:
    source_id: str
    page: int
    text: str
    cells: tuple[str, ...] = ()
    machine: bool = True
    table_like: bool = False


def _character_count(text: str) -> int:
    # Count content, not whitespace or OCR's LaTeX command markup.
    return len(_NON_CONTENT.sub("", text))


def _has_substantial_redundancy(redundant_chars: int, page_chars: int) -> bool:
    return redundant_chars >= 80 or (redundant_chars >= 64 and redundant_chars * 100 >= page_chars * 3)


def _has_unreliable_loop(text: str, *, page_chars: int, table: bool, peer_chars: int) -> bool:
    for match in _LOOP.finditer(text):
        matched_chars = len(match[0])
        if matched_chars < 64:
            continue
        # A captured group can itself be periodic.
        group = match[1]
        period = next(
            group[:length] for length in range(1, len(group) + 1)
            if len(group) % length == 0 and group[:length] * (len(group) // length) == group
        )
        copies = matched_chars // len(period)
        redundant_chars = _character_count(match[0]) - _character_count(period)
        if not _has_substantial_redundancy(redundant_chars, page_chars):
            continue
        if table and len(period) <= 4:
            # A merged cell can legitimately enumerate short labels. Require
            # excess copies and more redundant text than any companion cell.
            if copies < 32 or redundant_chars <= peer_chars:
                continue
        elif period.endswith("\n") and len(period) <= 9 and period[:-1].isalpha():
            # OCR can linearize a roster column into one short label per line.
            if copies < 32:
                continue
        return True
    return False


def _has_repeated_sentences(text: str, *, page_chars: int) -> bool:
    sentences = [
        _SENTENCE_NUMBER.sub("", sentence.strip())
        for sentence in _SENTENCE_BREAK.split(text)
        if len(sentence.strip()) >= 10
    ]
    if len(sentences) < 6:
        return False
    counts = Counter(sentences)
    if len(counts) * 2 > len(sentences):
        return False
    redundant_chars = sum(_character_count(sentence) * (copies - 1) for sentence, copies in counts.items())
    return _has_substantial_redundancy(redundant_chars, page_chars)


def check_source_units(units: Iterable[SourceUnit]) -> dict:
    """Locate pages with substantial OCR corruption before evidence projection."""
    fragments_by_unit = {
        unit: tuple(map(_character_count, unit.cells or (unit.text,)))
        for unit in set(units)
        if unit.machine and unit.page > 0 and unit.source_id
    }
    source_chars: dict[tuple[int, str], int] = {}
    for unit, sizes in fragments_by_unit.items():
        source = (unit.page, unit.source_id)
        # Multiple representations of one source item must not inflate the page.
        source_chars[source] = max(source_chars.get(source, 0), sum(sizes))
    page_chars: Counter[int] = Counter()
    for (page, _), size in source_chars.items():
        page_chars[page] += size

    hits = set()
    for unit, sizes in fragments_by_unit.items():
        largest, second_largest = (sorted(sizes, reverse=True) + [0])[:2]
        for fragment, size in zip(unit.cells or (unit.text,), sizes):
            # Only inspect within a single cell or block. Similar content in
            # separate cells can be correct, even when the table is very wide.
            peer_chars = second_largest if size == largest else largest
            if _has_unreliable_loop(fragment, page_chars=page_chars[unit.page],
                                    table=bool(unit.cells) or unit.table_like, peer_chars=peer_chars):
                hits.add((unit.page, unit.source_id, "repeat_loop"))
            if _has_repeated_sentences(fragment, page_chars=page_chars[unit.page]):
                hits.add((unit.page, unit.source_id, "repeated_sentences"))
    return {
        "outcome": UNRELIABLE if hits else "ok",
        "hits": [
            {"page": page, "source_id": source_id, "reason": reason}
            for page, source_id, reason in sorted(hits)
        ],
    }


def pdf_source_units(document_ir: dict, *, is_pdf: bool) -> list[SourceUnit]:
    """Extract PDF units from the candidate IR, excluding manual input from scoring."""
    if not is_pdf:
        return []
    sources = set(document_ir.get("parser_sources") or [document_ir.get("parse_strategy")])
    ocr_document = bool(_OCR_SOURCES.intersection(sources))
    mixed_sources = "pymupdf" in sources
    ocr_pages = set(document_ir.get("ocr_page_numbers") or [])
    units = []
    for block in document_ir.get("blocks") or []:
        ref = block.get("source_ref") or {}
        page = ref.get("source_item_page_no") or block.get("page_no")
        identity = (
            ref.get("source_item_id") or block.get("source_item_id")
            or block.get("source_block_id") or block.get("block_id")
        )
        if not page or not identity:
            continue
        # Flat text for an already structured page can include the same
        # table cells again, without their row boundaries.
        if ref.get("source_type") == "structured_page_text_fallback":
            continue
        machine = (
            ocr_document and ref.get("source_type") != "confirmed_document_text"
            and block.get("source_boundary_status") != "verified"
            and (not mixed_sources or page in ocr_pages or ref.get("source_type") == "mineru_document_block")
            and block.get("role_hint") not in {"header", "footer"}
            and block.get("block_kind") not in {"figure", "table_placeholder"}
        )
        if ref.get("source_type") == "reviewed_page_text_repair":
            machine = (ref.get("page_text_repair") or {}).get("source") == "rapidocr_candidate_verified"
        units.append(SourceUnit(
            "block:" + str(identity), page, str(block.get("text") or ""), machine=machine,
            table_like=block.get("block_kind") == "table_like_text_candidate",
        ))

    tables = {table["table_id"]: table for table in document_ir.get("tables") or []}
    cells_by_id = {str(cell["cell_id"]): cell for cell in document_ir.get("table_cells") or []}
    for row in document_ir.get("table_rows") or []:
        if not row.get("page_no") or not row.get("table_id") or row.get("row_index") is None:
            continue
        cells = [cells_by_id[cell_id] for cell_id in dict.fromkeys(row.get("cell_ids") or []) if cell_id in cells_by_id]
        if not cells:
            continue
        texts = tuple(str(cell.get("text") or "") for cell in cells)
        table = tables.get(row["table_id"], {})
        machine = (
            ocr_document and table.get("parser") != "manual_structure_repair"
            and all(cell.get("source") not in {"manual_structure_repair", "pymupdf_find_tables"} for cell in cells)
            and (not mixed_sources or row["page_no"] in ocr_pages
                 or any(cell.get("source") in {"mineru_html", "mineru_markdown"} for cell in cells))
        )
        units.append(SourceUnit(
            f"row:{row['table_id']}:{row['row_index']}", row["page_no"], " | ".join(texts), texts, machine,
        ))

    return units


def check_document_ir(document_ir: dict, *, is_pdf: bool) -> dict:
    return check_source_units(pdf_source_units(document_ir, is_pdf=is_pdf))


def unreliable_pages(quality: dict | None) -> list[int]:
    return sorted({hit["page"] for hit in (quality or {}).get("hits", [])})


def source_replacement_notice(title: str, pages: list[int]) -> str:
    locations = "、".join(map(str, pages))
    return f"《{title}》第 {locations} 页识别内容不可靠，请核对原件或上传清晰版。"


def filter_ir_for_ocr_quality(document_ir: dict, pages: list[int]) -> dict:
    if not pages or document_ir.get(EXCLUDED_PAGES) == pages:
        return document_ir
    from app.services.document_distillation_scope import sha256_uri
    from app.services.document_table_page_safety_service import filter_document_ir_pages
    from app.services.text_supplement_contract import confirmed_text_on_excluded_pages

    excluded = set(pages)

    def verified_fragment(block: dict) -> bool:
        # The original parser item can start on a different page. An exact
        # source-fragment repair proves the emitted text on its physical page.
        ref = block.get("source_ref") or {}
        receipt = block.get("source_boundary_receipt") or {}
        page = block.get("page_no")
        return (
            type(page) is int and page > 0 and page not in excluded
            and ref.get("page_no") == page == receipt.get("page_no")
            and ref.get("source_boundary_receipt") == receipt
            and block.get("source_boundary_status") == receipt.get("status") == "verified"
            and receipt.get("repair_contract_version") == "source_fragment_repair/v2"
            and receipt.get("repair_kind") in {"page_continuation", "column_and_page_split"}
            and receipt.get("source_file_sha256") == document_ir.get("source_file_sha256")
            and bool(receipt.get("source_file_sha256"))
            and receipt.get("parser_text_hash") == sha256_uri(block.get("text") or "")
        )

    filtered = filter_document_ir_pages(document_ir, excluded, allow_block=verified_fragment, keep_figures=True)
    confirmed = confirmed_text_on_excluded_pages(document_ir, excluded)
    return {**filtered, "blocks": [*filtered["blocks"], *confirmed], EXCLUDED_PAGES: pages}


def ocr_confirmed_text_chunk_policy(filtered_ir: dict) -> dict[str, str]:
    if any(block.get("ocr_confirmed_text") for block in filtered_ir.get("blocks") or []):
        return {CONFIRMED_TEXT_POLICY: "confirmed_spans/v1"}
    return {}
