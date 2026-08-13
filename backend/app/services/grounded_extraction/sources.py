from __future__ import annotations

import hashlib
from typing import Any

from app.parsing.native_document_packet import sha256_uri
from app.services.document_distillation_scope import canonical_hash
from app.services.grounded_extraction.schemas import SourceLocator, SourceUnit


def _stable_unit_id(prefix: str, parts: list[Any]) -> str:
    digest = hashlib.sha256(canonical_hash(parts).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


def _document_ir_structural_path(value: Any, *, collection: str, index: int) -> str:
    """Return a stable absolute path for both native and legacy Document IR.

    Native-document IR already carries JSON-pointer-like paths. Older PDF IR
    does not, so the runtime evidence packet must derive one from the canonical
    collection position instead of rejecting the source after ingest.
    """
    candidate = str(value or "").strip()
    return candidate if candidate.startswith("/") else f"/{collection}/{index}"


def build_case_source_units(state: dict[str, Any]) -> list[SourceUnit]:
    run_id = str(state.get("run_id") or "")
    case_id = str(state.get("case_id") or "")
    file_id = str(state.get("file_id") or state.get("source_file_id") or "") or None
    units: list[SourceUnit] = []
    for page in state.get("parsed_pages") or []:
        if not isinstance(page, dict):
            continue
        text = str(page.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        page_no = int(page.get("page_no") or 0)
        if not text or page_no <= 0:
            continue
        text_hash = sha256_uri(text)
        file_sha_by_id = {
            str(item.get("file_id") or item.get("source_file_id") or ""): str(item.get("file_sha256") or "")
            for item in state.get("files") or []
            if isinstance(item, dict)
        }
        page_file_id = str(page.get("file_id") or file_id or "") or None
        source_version = str(
            page.get("source_hash")
            or file_sha_by_id.get(str(page_file_id or ""))
            or state.get("source_file_sha256")
            or text_hash
        )
        unit_id = _stable_unit_id("case_page", [case_id, run_id, page_no, text_hash])
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="case_page",
                    source_id=case_id or run_id,
                    source_version=source_version,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=page_no,
                    page_semantics="physical_page",
                    file_id=page_file_id,
                    run_id=run_id,
                    case_id=case_id or None,
                ),
            )
        )
    patient_context = state.get("patient_context") if isinstance(state.get("patient_context"), dict) else {}
    manual_note = str(patient_context.get("manual_notes") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if manual_note:
        text_hash = sha256_uri(manual_note)
        case_version = str(state.get("case_version") or state.get("source_file_sha256") or "current")
        unit_id = _stable_unit_id("case_note", [case_id, case_version, text_hash])
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=manual_note,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="case_manual_note",
                    source_id=case_id or run_id,
                    source_version=case_version,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=None,
                    page_semantics="manual_note",
                    run_id=run_id,
                    case_id=case_id or None,
                ),
            )
        )
    return units


def build_document_ir_source_units(document_ir: dict[str, Any]) -> list[SourceUnit]:
    source_id = str(document_ir.get("source_id") or "")
    parse_run_id = str(document_ir.get("parse_run_id") or "")
    ir_hash = str(document_ir.get("ir_hash") or "")
    page_semantics = str(document_ir.get("page_semantics") or "physical_page")
    units: list[SourceUnit] = []
    for block_index, block in enumerate(document_ir.get("blocks") or []):
        if not isinstance(block, dict):
            continue
        text = str(block.get("text") or "")
        if not text:
            continue
        text_hash = str(block.get("text_hash") or sha256_uri(text))
        unit_id = str(block.get("block_id") or _stable_unit_id("dblock", [ir_hash, text_hash]))
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="document_ir_block",
                    source_id=source_id,
                    source_version=ir_hash,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=block.get("page_no"),
                    page_semantics="logical_partition" if page_semantics == "logical_partition" else "physical_page",
                    structural_path=_document_ir_structural_path(
                        block.get("structural_path"),
                        collection="blocks",
                        index=block_index,
                    ),
                    parse_run_id=parse_run_id or None,
                    document_ir_hash=ir_hash or None,
                ),
            )
        )
    for cell_index, cell in enumerate(document_ir.get("table_cells") or []):
        if not isinstance(cell, dict):
            continue
        text = str(cell.get("text") or "")
        if not text:
            continue
        text_hash = str(cell.get("text_hash") or sha256_uri(text))
        unit_id = str(cell.get("cell_id") or _stable_unit_id("dcell", [ir_hash, text_hash]))
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="document_ir_cell",
                    source_id=source_id,
                    source_version=ir_hash,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=cell.get("page_no"),
                    page_semantics="logical_partition" if page_semantics == "logical_partition" else "physical_page",
                    structural_path=_document_ir_structural_path(
                        cell.get("structural_path"),
                        collection="table_cells",
                        index=cell_index,
                    ),
                    parse_run_id=parse_run_id or None,
                    document_ir_hash=ir_hash or None,
                ),
            )
        )
    return units
