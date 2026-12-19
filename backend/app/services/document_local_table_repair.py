"""Human-confirmed table edits on one physical page of an active IR."""
from __future__ import annotations

from base64 import b64encode
from collections import Counter, defaultdict
from copy import deepcopy
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services import document_ingest_contract as ingest
from app.services import document_page_repair_structure as structure
from app.services import document_table_cell_text_repair as cell_text
from app.services import document_page_text_repair_service as page_repair
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_failed_table_repair_service import verify_source_file
from app.services.document_page_repair_review import box_valid, contains, literal, overlaps
from app.services.document_page_repair_v2 import supplement_dependencies
from app.services.document_parsed_content_service import ParsedContentError, render_pdf_bbox_crop
from app.services.document_structure_contract import CELL_SOURCE_BLANK, CELL_SOURCE_VALUE
from app.services.document_structure_repair_service import (
    MAX_CELL_CHARS, MAX_COLUMNS, MAX_PAYLOAD_BYTES, MAX_ROWS, DocumentStructureRepairError,
)
from app.services.text_supplement_service import base_identity, pair

VERSION = "local-table-repair/v1"
Index = Annotated[int, Field(ge=1)]
Text = Annotated[str, Field(min_length=1, max_length=MAX_CELL_CHARS)]
Box = Annotated[list[float], Field(min_length=4, max_length=4)]
Hash = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False)


class SourceBlock(StrictModel):
    block_id: Text
    block_hash: Hash | None = None


class Note(StrictModel):
    text: Text
    bbox: Box
    old_block: SourceBlock | None = None


class NoteCell(StrictModel):
    row_index: Index
    column_index: Index
    bbox: Box
    observed: Text


class MarkedNote(Note):
    scope: Literal["table", "cells"]
    marker: Text | None = None
    cells: list[NoteCell] = Field(default_factory=list, max_length=MAX_ROWS * MAX_COLUMNS)


class GridCell(StrictModel):
    row_index: Index
    column_index: Index
    rowspan: Index
    colspan: Index
    bbox: Box
    text: str = Field(max_length=MAX_CELL_CHARS)


class AddNote(StrictModel):
    operation: Literal["attach_note"]
    page_no: Index
    crop: Box
    table_id: Text
    table_hash: Hash | None = None
    caption: Text
    note: MarkedNote


class SplitBox(StrictModel):
    table_id: Text
    table_hash: Hash | None = None
    actual_bbox: Box


class AddTable(StrictModel):
    operation: Literal["add_table"]
    page_no: Index
    crop: Box
    bbox: Box
    caption: Text
    caption_bbox: Box
    row_count: int = Field(ge=2, le=MAX_ROWS)
    column_count: int = Field(ge=2, le=MAX_COLUMNS)
    cells: list[GridCell] = Field(min_length=2, max_length=MAX_ROWS * MAX_COLUMNS)
    notes: list[Note] = Field(default_factory=list, max_length=32)
    before: Text | None = None
    after: Text | None = None
    split: SplitBox | None = None


class LocalTableDraft(StrictModel):
    edit: Annotated[AddNote | AddTable | cell_text.CorrectCellText, Field(discriminator="operation")]


class LocalTableConfirmation(LocalTableDraft):
    base: dict[str, str] = Field(min_length=10, max_length=10)
    confirmation_hash: Hash


def _reject(code, status=409):
    raise DocumentStructureRepairError("local_table_" + code, status=status)


def normalize(draft):
    try:
        edit = (cell_text.normalize(draft) if cell_text.is_cell_edit(draft) else
                LocalTableDraft.model_validate({"edit": draft}).model_dump()["edit"])
    except ValidationError:
        _reject("invalid_edit", 422)
    if "cells" in edit:
        edit["cells"].sort(key=lambda c: (c["row_index"], c["column_index"]))
    if edit["operation"] == "attach_note":
        edit["note"]["cells"].sort(key=lambda c: (c["row_index"], c["column_index"]))
    elif edit["operation"] == "add_table":
        edit["notes"].sort(key=lambda note: (note["bbox"][1], note["bbox"][0]))
    if len(dumps_json(edit).encode("utf-8", "surrogatepass")) > MAX_PAYLOAD_BYTES:
        _reject("payload_too_large", 422)
    return edit


def _box(box, *, within=None):
    if not box_valid(box) or (within is not None and not contains(within, box, tolerance=2)):
        _reject("invalid_region", 422)
    return box


def _member_box(member):
    bbox = member.get("bbox")
    space = member.get("bbox_space")
    if space not in {"mineru_normalized_1000", "source_image_normalized_1000"} and not (
        space is None and (member.get("parser") == "mineru_structured_content"
                           or (member.get("source_ref") or {}).get("source_type") == "mineru_document_block")
    ):
        _reject("unverified_coordinates")
    return _box(bbox)


def _same_column(upper, lower):
    return _ordered_vertical(upper, lower) and contains(
        [upper[0], 0, upper[2], 1000], lower, tolerance=3)


def _ordered_vertical(upper, lower):
    return structure._ordered_before(upper, lower, 1)


def table_hash(ir, table):
    return canonical_hash([table, structure._cells(ir, table["table_id"])])


def _consume(ir, note, page, consumed, *, allow_missing_leading_marker=False):
    wanted = note["old_block"]
    if wanted is None:
        return
    block_id = wanted["block_id"]
    matches = [b for b in ir["blocks"] if b["block_id"] == block_id]
    if len(matches) != 1 or block_id in consumed or block_id in supplement_dependencies(ir):
        _reject("unverified_old_block")
    block = matches[0]
    box = _member_box(block)
    if (block["page_no"] != page or canonical_hash(block) != wanted["block_hash"]
            or not contains(note["bbox"], box, tolerance=2)
            or not contains(box, note["bbox"], tolerance=4)
            or not block.get("text")):
        _reject("unverified_old_block")
    old = structure.note_literal(block["text"])
    text = note["text"]
    leading_marker = structure._CELL_MARKER.match(text) if allow_missing_leading_marker else None
    if (old != structure.note_literal(text)
            and not (leading_marker and old == structure.note_literal(text[leading_marker.end():]))):
        _reject("unverified_old_block")
    consumed.add(block_id)


def _attach_note(ir, edit, proof, consumed):
    page, note = edit["page_no"], edit["note"]
    table = next((t for t in ir["tables"] if t["table_id"] == edit["table_id"]), None)
    if (not table or (table.get("page_numbers") or [table.get("page_no")]) != [page]
            or table.get("matrix_status") != "matrix_safe" or table_hash(ir, table) != edit["table_hash"]
            or edit["caption"] not in table.get("caption", [])):
        _reject("target_table_changed")
    bbox = _box(_member_box(table), within=edit["crop"])
    note_box = _box(note["bbox"], within=edit["crop"])
    if not _same_column(bbox, note_box):
        _reject("note_outside_table_column")
    # Any intervening table in this column defeats an unambiguous table boundary.
    band = [bbox[0], bbox[3] - 2, bbox[2], note_box[3]]
    for other in ir["tables"]:
        if other is not table and structure._belongs(other, page) and overlaps(band, _member_box(other)):
            _reject("note_table_ambiguous")
    _consume(ir, note, page, consumed, allow_missing_leading_marker=note["scope"] == "cells")
    for block in ir["blocks"]:
        if block["page_no"] != page or block["block_id"] in consumed:
            continue
        body = _member_box(block)
        # Earlier, disjoint blocks stay in place. Reject a block sharing the
        # printed note region, with a small tolerance for OCR box edges.
        if overlaps([note_box[0], note_box[1] + 3, note_box[2], note_box[3]], body):
            _reject("note_block_ambiguous")
    cells = structure._cells(ir, table["table_id"])
    by_position = {(c["row_index"], c["column_index"]): c for c in cells}
    witnesses = {}
    for observed in note["cells"]:
        rc = observed["row_index"], observed["column_index"]
        cell = by_position.get(rc)
        witness = _box(observed["bbox"], within=bbox)
        if (rc in witnesses or not cell or cell["page_no"] != page
                or cell.get("bbox") is not None and not contains(_member_box(cell), witness, tolerance=2)):
            _reject("invalid_marker_location")
        witnesses[rc] = observed["observed"]
    op = {"note_scope": note["scope"], "marker": note["marker"], "cells": [list(rc) for rc in witnesses]}
    structure._table_footnote(table, cells, op, note["text"], [],
                              {**proof, "bbox": note_box, "marker_witnesses": note["cells"]},
                              witnesses, allow_plain_marker=True)
    table["table_asset_hash"] = canonical_hash([table["table_id"], table["reviewed_table_notes"], cells])
    return table["table_id"]


def _grid(edit, table_id):
    bbox, slots, cells, positions = edit["bbox"], set(), [], []
    width, height = edit["column_count"], edit["row_count"]
    for cell in edit["cells"]:
        box = _box(cell["bbox"], within=bbox)
        row, col, rs, cs = (cell[key] for key in ("row_index", "column_index", "rowspan", "colspan"))
        if row + rs - 1 > height or col + cs - 1 > width or (row == 1 and (rs != 1 or not cell["text"])):
            _reject("invalid_grid_cell", 422)
        used = {(y, x) for y in range(row, row + rs) for x in range(col, col + cs)}
        structure.check_cell_placement(slots, positions, used, (row, col, rs, cs), box)
        slots.update(used)
        positions.append(((row, col, rs, cs), box))
        cells.append({**cell, "table_id": table_id, "page_no": edit["page_no"],
                      "cell_id": "dcell_" + canonical_hash([table_id, row, col])[7:31],
                      "is_header": row == 1, "text_hash": sha256_uri(cell["text"]),
                      "cell_value_state": CELL_SOURCE_VALUE if cell["text"] else CELL_SOURCE_BLANK,
                      "bbox_space": "mineru_normalized_1000", "source": "manual_structure_repair",
                      "locator": f"table:{table_id};row:{row};col:{col}"})
    if len(slots) != width * height:
        _reject("incomplete_grid", 422)
    return cells


def _add_table(ir, edit, proof, consumed, repair_hash):
    page, split = edit["page_no"], edit["split"]
    bbox = _box(edit["bbox"], within=edit["crop"])
    caption_bbox = _box(edit["caption_bbox"], within=edit["crop"])
    if not (_ordered_vertical(caption_bbox, bbox) and (
            contains([bbox[0], 0, bbox[2], 1000], caption_bbox, tolerance=5)
            or contains([caption_bbox[0], 0, caption_bbox[2], 1000], bbox, tolerance=5))):
        _reject("caption_outside_table_column")
    top = [min(bbox[0], caption_bbox[0]), caption_bbox[1], max(bbox[2], caption_bbox[2]), bbox[3]]
    prior_box = bbox
    for note in edit["notes"]:
        note_box = _box(note["bbox"], within=edit["crop"])
        if not _same_column(bbox, note_box) or not _ordered_vertical(prior_box, note_box):
            _reject("note_outside_table_column")
        _consume(ir, note, page, consumed)
        prior_box = note_box
    end = max([bbox[3], *(note["bbox"][3] for note in edit["notes"])])
    footprint = [top[0], top[1], top[2], end]
    split_used = False
    for other in ir["tables"]:
        if not structure._belongs(other, page):
            continue
        other_box = _member_box(other)
        if not overlaps(footprint, other_box):
            continue
        if (not split or other["table_id"] != split["table_id"]
                or (other.get("page_numbers") or [other.get("page_no")]) != [page]
                or table_hash(ir, other) != split["table_hash"]):
            _reject("existing_table_overlap")
        actual = _box(split["actual_bbox"], within=other_box)
        _box(actual, within=edit["crop"])
        if overlaps(footprint, actual) or (actual[2] > bbox[0] and bbox[2] > actual[0]):
            _reject("split_table_overlap")
        if (any(abs(actual[i] - other_box[i]) > 3 for i in (1, 3))
                or min(abs(actual[i] - other_box[i]) for i in (0, 2)) > 3):
            _reject("split_table_boundary_unproven")
        split_used = True
    if bool(split) != split_used:
        _reject("split_table_not_conflicting")
    page_blocks = [b for b in ir["blocks"] if b["page_no"] == page]
    for block in page_blocks:
        if block["block_id"] in consumed:
            continue
        if overlaps(footprint, _member_box(block)):
            _reject("existing_block_overlap")
    if any(overlaps(footprint, _member_box(figure)) for figure in ir.get("figures", [])
           if structure._belongs(figure, page)):
        _reject("existing_figure_overlap")
    ordered = sorted(page_blocks, key=lambda b: (b["page_order_index"], b["block_id"]))
    # Anchor insertion to the existing page order. Use the absorbed source band's
    # first slot when present. Otherwise the explicitly adjacent blocks bound it.
    if consumed:
        index = next(i for i, b in enumerate(ordered) if b["block_id"] in consumed)
        end_index = max(i for i, b in enumerate(ordered) if b["block_id"] in consumed) + 1
        if any(b["block_id"] not in consumed for b in ordered[index:end_index]):
            _reject("old_blocks_not_contiguous")
    else:
        index = next((i for i, b in enumerate(ordered) if b["block_id"] == edit["after"]), len(ordered))
        end_index = index
    previous = ordered[index - 1] if index else None
    following = ordered[end_index] if end_index < len(ordered) else None
    if (not (previous or following or consumed) or (previous or {}).get("block_id") != edit["before"]
            or (following or {}).get("block_id") != edit["after"]):
        _reject("insertion_anchors_changed")
    order = ordered[index]["page_order_index"] if index < len(ordered) else previous["page_order_index"] + 1
    table_id = "dtable_" + repair_hash[7:31]
    cells = _grid(edit, table_id)
    from app.services.document_mineru_ir_service import assign_table_header_paths

    table = {"table_id": table_id, "source_item_id": table_id, "source_item_ids": [table_id], "source_block_ids": [],
             "unit_kind": "table", "parser": "manual_structure_repair", "structure_status": "structured",
             "page_no": page, "page_numbers": [page], "bbox": bbox, "bbox_space": "mineru_normalized_1000",
             "page_order_index": order, "page_order_index_by_page": {str(page): order}, "order_index": order,
             "caption": [edit["caption"]], "footnote": [], "matrix_source_version": "v3",
             "row_count": edit["row_count"], "column_count": edit["column_count"],
             "header_rows_json": assign_table_header_paths(cells), "source_span_receipts": [proof],
             "table_asset_hash": canonical_hash([proof, cells])}
    for note in edit["notes"]:
        structure._table_footnote(table, cells, {"note_scope": "table", "cells": []},
                                  note["text"], [], {**proof, "bbox": note["bbox"]})
    ir["tables"].append(table)
    ir["table_cells"].extend(cells)
    return table_id


def derive(ir, payload, repair_hash):
    edit = payload["edit"]
    if cell_text.is_cell_edit(edit):
        return cell_text.derive(ir, payload, repair_hash)
    _box(edit["crop"])
    proof = {"kind": VERSION, "crop_hash": payload["crop_hash"], "page_no": edit["page_no"],
             "crop": edit["crop"], "source_file_sha256": payload["base"]["source_file_sha256"]}
    repaired = deepcopy(ir)
    consumed = set()
    try:
        target = (_attach_note(repaired, edit, proof, consumed) if edit["operation"] == "attach_note"
                  else _add_table(repaired, edit, proof, consumed, repair_hash))
    except structure.ReviewError as exc:
        _reject(exc.code, 422)
    table = next(table for table in repaired["tables"] if table["table_id"] == target)
    table["repair_hash"] = repair_hash
    repaired["parser_sources"] = list(dict.fromkeys([
        *(repaired.get("parser_sources") or []), "manual_structure_repair",
    ]))
    repaired["blocks"] = [b for b in repaired["blocks"] if b["block_id"] not in consumed]
    return repaired, target, consumed


def is_local_payload(payload):
    return isinstance(payload, dict) and payload.get("schema_version") == VERSION


def _document(conn, *, file_id=None, doc_id=None, lock=False):
    key = "d.source_file_id" if file_id is not None else "d.doc_id"
    rows = fetch_all(
        conn,
        f"""SELECT d.doc_id,d.source_file_id,d.active_parse_run_id,d.active_retrieval_projection_id,
                   d.active_projection_hash,d.is_searchable,d.retrieval_tier,
                   f.storage_backend,f.storage_key,f.stored_path,f.file_sha256,f.lifecycle_status,
                   f.visibility_scope,f.owner_user_id
              FROM kb_documents d JOIN files f ON d.source_file_id=f.file_id
             WHERE {key}=%s""" + (" FOR UPDATE OF d" if lock else ""),
        (file_id if file_id is not None else doc_id,),
    )
    if len(rows) != 1 or rows[0]["lifecycle_status"] not in (None, "active"):
        _reject("document_unavailable", 404)
    return dict(rows[0])


def physical_page_rows(coverage):
    return [{**{k: p[k] for k in ("page_no", "status", "failure_reason", "retry_count")},
             "attempts": p["retry_count"] + 1} for p in coverage.get("pages", [])]


def _physical_coverage(conn, ir, page_no):
    run = fetch_one(conn, """SELECT parse_status,coverage_state_hash FROM document_parse_runs
                            WHERE parse_run_id=%s""", (ir["parse_run_id"],))
    if not run or run["parse_status"] != "success":
        _reject("complete_base_required")
    coverage = ir.get("page_coverage") or {}
    pages = coverage.get("pages") or []
    if (coverage.get("schema_version") != "pdf_page_coverage/v1"
            or coverage.get("missing_page_numbers") != []
            or not 1 <= page_no <= len(pages)
            or [p.get("page_no") for p in pages] != list(range(1, len(pages) + 1))
            or any(p.get("status") not in {"success", "suspected_blank"} or p.get("failure_reason")
                   or type(p.get("retry_count")) is not int or p["retry_count"] < 0 for p in pages)
            or pages[page_no - 1]["status"] != "success"):
        _reject("complete_physical_coverage_required")
    stored = fetch_all(conn, """SELECT page_no,status,failure_reason,retry_count,attempts
                                FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no""",
                       (ir["parse_run_id"],))
    if stored != physical_page_rows(coverage):
        _reject("physical_coverage_readback_changed")
    return canonical_hash(coverage), run["coverage_state_hash"]


def _baseline(conn, document, page_no):
    try:
        _, loaded, record = page_repair._baseline(conn, document, v2=True)
        ir = loaded["document_ir"]
        projection = page_repair._load_projection(conn, record, ir)
    except page_repair.PageTextRepairError as exc:
        _reject(exc.code)
    if projection["projection_hash"] != document["active_projection_hash"]:
        _reject("active_projection_hash_changed")
    if page_no in page_repair._excluded_pages(projection)[0]:
        _reject("ocr_page_excluded")
    coverage_hash, ledger_hash = _physical_coverage(conn, ir, page_no)
    baseline = {**base_identity(document, loaded), "doc_id": document["doc_id"],
                "base_projection_hash": projection["projection_hash"], "physical_coverage_hash": coverage_hash,
                "coverage_state_hash": ledger_hash}
    if not all(baseline.values()):
        _reject("incomplete_base")
    return baseline, loaded, record, projection


def _review_document(conn, file_id, actor, *, lock=False):
    document = _document(conn, file_id=file_id, lock=lock)
    if document["visibility_scope"] != "system" and document["owner_user_id"] != actor:
        _reject("forbidden", 403)
    return document


def _render(document, edit, page_count):
    import fitz

    try:
        path = page_repair._source_path(document)
        if cell_text.is_cell_edit(edit):
            page = edit["pages"][0]
            with page_repair._open_pdf(path, document["file_sha256"]) as pdf:
                if len(pdf) != page_count:
                    _reject("physical_page_count_changed")
                render, png = page_repair._render_page(pdf, page["page_no"], document["file_sha256"], dpi=cell_text.RENDER_DPI)
            if render != page["render"]:
                _reject("source_crop_changed")
            return png, cell_text.crop_manifest(edit["pages"])
        verify_source_file(path, document["file_sha256"])
        with fitz.open(path) as pdf:
            if len(pdf) != page_count:
                _reject("physical_page_count_changed")
        return render_pdf_bbox_crop(path, page_no=edit["page_no"], bbox=_box(edit["crop"]),
                                    bbox_space="mineru_normalized_1000")
    except DocumentStructureRepairError:
        raise
    except (OSError, RuntimeError, ValueError, ParsedContentError, page_repair.PageTextRepairError):
        _reject("source_crop_unavailable")


def _resolve_draft_hashes(edit, ir):
    if cell_text.is_cell_edit(edit):
        return
    table_ref = edit if edit["operation"] == "attach_note" else edit["split"]
    if table_ref and table_ref["table_hash"] is None:
        table = next((t for t in ir["tables"] if t["table_id"] == table_ref["table_id"]), None)
        if table is None:
            _reject("target_table_changed")
        table_ref["table_hash"] = table_hash(ir, table)
    blocks = {b["block_id"]: b for b in ir["blocks"]}
    notes = [edit["note"]] if edit["operation"] == "attach_note" else edit["notes"]
    for note in notes:
        ref = note["old_block"]
        if ref and ref["block_hash"] is None:
            if ref["block_id"] not in blocks:
                _reject("unverified_old_block")
            ref["block_hash"] = canonical_hash(blocks[ref["block_id"]])


def preview(conn, file_id, draft, actor):
    edit = normalize(draft.edit.model_dump())
    document = _review_document(conn, file_id, actor)
    base, loaded, _, projection = _baseline(conn, document, cell_text.page_number(edit))
    ir = loaded["document_ir"]
    _resolve_draft_hashes(edit, ir)
    image, crop_hash = _render(document, edit, len(ir["page_coverage"]["pages"]))
    payload = {"schema_version": VERSION, "base": base, "crop_hash": crop_hash, "edit": edit}
    if cell_text.is_cell_edit(edit):
        _check_cell_table_visibility(projection, edit)
        cell_text.validate_targets(ir, edit['pages'])
        cell_text.seal_preview(conn, payload, image)
        if len(dumps_json(payload).encode("utf-8")) > MAX_PAYLOAD_BYTES:
            _reject("payload_too_large", 422)
    confirmation_hash = canonical_hash(payload)
    _, target, consumed = derive(ir, payload, confirmation_hash)
    if pair(_document(conn, doc_id=document["doc_id"])) != pair(document):
        _reject("active_pair_changed")
    if cell_text.is_cell_edit(edit):
        return {**payload, "confirmation_hash": confirmation_hash, "png_base64": b64encode(image).decode("ascii"),
                "table_ids": sorted(target), "bbox_space": "page_image_normalized_1000", "absorbed_blocks": []}
    previous_table = next((t for t in ir["tables"] if t["table_id"] == target), None)
    existing = None
    if previous_table is not None:
        positions = {(c["row_index"], c["column_index"]) for c in edit["note"]["cells"]}
        existing = {"caption": previous_table.get("caption", []), "footnotes": previous_table.get("footnote", []),
                    "cells": [{k: c.get(k) for k in ("row_index", "column_index", "text", "bbox")}
                              for c in structure._cells(ir, target)
                              if (c["row_index"], c["column_index"]) in positions]}
    return {**payload, "confirmation_hash": confirmation_hash, "png_base64": b64encode(image).decode("ascii"),
            "table_id": target, "bbox_space": "mineru_normalized_1000", "existing_table": existing,
            "absorbed_blocks": [{"block_id": b["block_id"], "text": b["text"], "bbox": b["bbox"]}
                                for b in ir["blocks"] if b["block_id"] in consumed]}


def _repair_id(digest):
    return "dsr_" + digest.removeprefix("sha256:")


def _old_pair(base):
    return {"parse_run_id": base["base_parse_run_id"], "projection_id": base["base_projection_id"]}


def _record_bindings(payload):
    base = payload["base"]
    digest = canonical_hash(payload)
    return {"repair_id": _repair_id(digest), "source_document_id": base["doc_id"],
            "source_file_id": base["file_id"], "source_file_sha256": base["source_file_sha256"],
            "base_parse_run_id": base["base_parse_run_id"], "base_document_ir_hash": base["base_document_ir_hash"],
            "raw_artifact_hash": base["raw_artifact_hash"], "repair_hash": digest,
            "source_item_id": _repair_id(digest), "candidate_hash": canonical_hash(payload["edit"]),
            "repair_kind": "table"}


def _receipt(payload, actor, created):
    receipt = {"kind": VERSION, "crop_hash": payload["crop_hash"], "confirmed_by": actor, "confirmed_at": created}
    if cell_text.is_cell_edit(payload["edit"]):
        receipt.update({key: payload["edit"][key] for key in ("evidence_version", "proof_sha256")})
    return [receipt]


def validate_record(repair, payload):
    try:
        if (not is_local_payload(payload) or set(payload) != {"schema_version", "base", "crop_hash", "edit"}
                or normalize(payload["edit"]) != payload["edit"]
                or any(repair[k] != v for k, v in _record_bindings(payload).items())
                or not repair["created_by"] or not repair["created_at"]
                or loads_json(repair["source_blocks_json"], None) != []
                or loads_json(repair["source_span_receipts_json"], None) !=
                _receipt(payload, repair["created_by"], repair["created_at"])):
            _reject("confirmation_receipt_changed")
        base = payload["base"]
        hashes = {"base_document_ir_hash", "raw_artifact_hash", "base_projection_hash",
                  "physical_coverage_hash", "coverage_state_hash"}
        if set(base) != hashes | {"doc_id", "file_id", "source_file_sha256",
                                  "base_parse_run_id", "base_projection_id"}:
            _reject("confirmation_receipt_changed")
        for value in [payload["crop_hash"], *(base[key] for key in hashes)]:
            TypeAdapter(Hash).validate_python(value)
        if not all(isinstance(value, str) and value for value in base.values()):
            _reject("confirmation_receipt_changed")
        if cell_text.is_cell_edit(payload["edit"]):
            if len(dumps_json(payload).encode("utf-8")) > MAX_PAYLOAD_BYTES:
                _reject("payload_too_large", 422)
            cell_text.validate_portable(payload)
    except (KeyError, TypeError, ValidationError):
        _reject("confirmation_receipt_changed")


def _attempt(conn, repair, payload, document):
    from app.services.document_ingest_request_service import load_stage_receipts

    request = page_repair._repair_request(conn, repair["repair_id"])
    if not request:
        return None
    status = request["request_status"]
    if status in ingest.TERMINAL_REQUEST_STATUSES and status != ingest.REQUEST_SUCCESS:
        return None
    base = payload["base"]
    result = {"status": status, "repair_id": repair["repair_id"], "request_id": request["request_id"],
              "old_pair": _old_pair(base)}
    if status == ingest.REQUEST_SUCCESS:
        identity = {**_old_pair(base), "doc_id": base["doc_id"], "file_id": base["file_id"],
                    "source_sha256": base["source_file_sha256"]}
        try:
            result["new_pair"] = page_repair._success_pair(request, {"identity": identity})
        except page_repair.PageTextRepairError as exc:
            _reject(exc.code)
        activation = load_stage_receipts(request)[ingest.STAGE_ACTIVATED]
        replay = activation["outputs"].get("projection_rule_replay")
        if replay:
            result["projection_rule_replay"] = replay
        current = pair(document)
        result["status"] = ("already_active" if current == result["new_pair"] else
                            "already_rolled_back" if current == result["old_pair"] else "replaced")
    return result


def confirm(conn, file_id, body, actor):
    from app.services.document_ingest_request_service import IngestRequestConflict
    from app.services.kb_service import IngestEnqueueError, enqueue_canonical_ingest

    edit = normalize(body.edit.model_dump())
    document = _review_document(conn, file_id, actor, lock=True)
    repair_id = _repair_id(body.confirmation_hash)
    repair = fetch_one(conn, "SELECT * FROM document_structure_repairs WHERE repair_id=%s", (repair_id,))
    if repair:
        payload = loads_json(repair["repair_payload_json"], {})
        validate_record(repair, payload)
        if (payload["base"] != body.base or payload["edit"] != edit or repair["source_document_id"] != document["doc_id"]
                or repair["source_file_id"] != document["source_file_id"]
                or repair["source_file_sha256"] != document["file_sha256"]):
            _reject("confirmation_receipt_changed")
        if attempt := _attempt(conn, repair, payload, document):
            if cell_text.is_cell_edit(edit) and attempt["status"] not in {
                "already_active", "already_rolled_back", "replaced",
            }:
                cell_text.check_current(conn, payload)
            return attempt

    base, loaded, _, projection = _baseline(conn, document, cell_text.page_number(edit))
    if base != body.base:
        _reject("base_changed")
    ir = loaded["document_ir"]
    image, crop_hash = _render(document, edit, len(ir["page_coverage"]["pages"]))
    payload = {"schema_version": VERSION, "base": base, "crop_hash": crop_hash, "edit": edit}
    if cell_text.is_cell_edit(edit):
        _check_cell_table_visibility(projection, edit)
        cell_text.validate_portable(payload, png=image)
        cell_text.check_current(conn, payload)
        if len(dumps_json(payload).encode("utf-8")) > MAX_PAYLOAD_BYTES:
            _reject("payload_too_large", 422)
    if body.confirmation_hash != canonical_hash(payload):
        _reject("confirmation_changed")
    derive(ir, payload, body.confirmation_hash)
    if ingest.unified_ingest_mode() != ingest.MODE_ACTIVE:
        _reject("activation_disabled")
    if not repair:
        bindings = _record_bindings(payload)
        created = utc_now_iso()
        execute(conn, """INSERT INTO document_structure_repairs (
            repair_id,source_document_id,source_file_id,source_file_sha256,base_parse_run_id,
            base_document_ir_hash,raw_artifact_hash,repair_hash,source_item_id,candidate_hash,repair_kind,
            source_blocks_json,repair_payload_json,source_span_receipts_json,created_by,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'[]',%s,%s,%s,%s)""",
            (*bindings.values(), dumps_json(payload), dumps_json(_receipt(payload, actor, created)), actor, created))
    try:
        result = enqueue_canonical_ingest(conn, doc_id=document["doc_id"],
                 operation_kind=ingest.OPERATION_STRUCTURE_REPAIR, structure_repair_id=repair_id,
                 created_by=repair["created_by"] if repair else actor,
                 expected_active_pair=_old_pair(base), job_action="local_table_repair")
    except IngestRequestConflict:
        _reject("ingest_in_progress")
    except ValueError as exc:
        if str(exc) != "structure_repair_active_pair_changed":
            raise
        _reject("active_pair_changed")
    except IngestEnqueueError:
        request = page_repair._repair_request(conn, repair_id)
        result = {"status": "enqueue_failed", "request_id": (request or {}).get("request_id")}
    return {**result, "repair_id": repair_id, "old_pair": _old_pair(base)}


def prepare(conn, doc_id, repair, payload):
    validate_record(repair, payload)
    document = _document(conn, doc_id=doc_id)
    edit = payload["edit"]
    base, loaded, record, projection = _baseline(conn, document, cell_text.page_number(edit))
    if base != payload["base"]:
        _reject("base_changed")
    png, digest = _render(document, edit, len(loaded["document_ir"]["page_coverage"]["pages"]))
    if cell_text.is_cell_edit(edit):
        _check_cell_table_visibility(projection, edit)
        cell_text.validate_portable(payload, png=png)
        cell_text.check_current(conn, payload)
    if digest != payload["crop_hash"]:
        _reject("source_crop_changed")
    return loaded, record, projection


def _ledger(conn, parse_run_id):
    from app.services.document_parse_orchestrator_service import (
        DocumentParseOrchestratorError, load_source_coverage_ledger,
    )

    try:
        return load_source_coverage_ledger(conn, parse_run_id=parse_run_id, lock=True)[1]
    except DocumentParseOrchestratorError:
        _reject("source_coverage_readback_changed")


def _coverage_key(unit, *, cell_edit=False):
    ref = {k: v for k, v in unit["source_ref"].items() if k != "parse_run_id"}
    if cell_edit and unit['unit_type'] in ('table_row', 'table_cell'):
        ref.pop('row_id', None)
    return canonical_hash([unit["unit_type"], ref])


def carry_coverage(conn, base_ir, repaired_ir, ledger, payload):
    from app.services.document_source_coverage_service import MUTABLE_COVERAGE_FIELDS, finalize_coverage_ledger

    actual = _ledger(conn, base_ir["parse_run_id"])
    if actual["coverage_state_hash"] != payload["base"]["coverage_state_hash"]:
        _reject("source_coverage_changed")
    cell_edit = cell_text.is_cell_edit(payload['edit'])
    prior = {_coverage_key(unit, cell_edit=cell_edit): unit for unit in actual["units"]}
    # Retain decisions for unchanged source units, including existing notes
    # and cells outside a marker correction.
    new_text = {c["cell_id"]: c.get("text") for c in repaired_ir["table_cells"]}
    edited_cells = {c["cell_id"] for c in base_ir["table_cells"] if c.get("text") != new_text.get(c["cell_id"])}
    changed_contexts = set()
    affected_tables = set()
    if cell_edit:
        from app.services.document_retrieval_projection_service import build_table_row_context

        old_cells = {c['cell_id']: c for c in base_ir['table_cells']}
        new_cells = {c['cell_id']: c for c in repaired_ir['table_cells']}
        edited_cells.update(cell_id for cell_id, cell in old_cells.items()
                            if cell.get('header_path_json') != new_cells[cell_id].get('header_path_json'))
        affected_tables = {old_cells[cell_id]['table_id'] for cell_id in edited_cells}
        for table_id in affected_tables:
            old_table = next(t for t in base_ir['tables'] if t['table_id'] == table_id)
            new_table = next(t for t in repaired_ir['tables'] if t['table_id'] == table_id)
            old_rows = [r for r in base_ir['table_rows'] if r['table_id'] == table_id]
            new_rows = [r for r in repaired_ir['table_rows'] if r['table_id'] == table_id]
            for old_row, new_row in zip(old_rows, new_rows):
                if (build_table_row_context(old_table, old_row, old_rows, old_cells)['rendered_text'] !=
                        build_table_row_context(new_table, new_row, new_rows, new_cells)['rendered_text']):
                    changed_contexts.add((table_id, old_row['row_index']))
    for unit in ledger["units"]:
        ref = unit['source_ref']
        original = prior.get(_coverage_key(unit, cell_edit=cell_edit))
        changed = (edited_cells.intersection(ref.get('cell_ids') or [])
                   or (unit['unit_type'] == 'table' and ref.get('table_id') in affected_tables)
                   or (unit['unit_type'] == 'table_row' and (ref.get('table_id'), ref.get('row_index')) in changed_contexts))
        if original and not changed:
            unit.update({key: original[key] for key in MUTABLE_COVERAGE_FIELDS})
    return finalize_coverage_ledger(ledger)


def _check_cell_table_visibility(projection, edit):
    targets = {table["table_id"] for table in edit["pages"][0]["tables"]}
    delivered = {chunk["source_ref"].get("table_id") for chunk in projection["chunks"]
                 if chunk["source_ref"].get("unit_kind") == "table_row"}
    if not targets <= delivered:
        _reject("target_table_not_searchable")


def update_safety(safety, repaired_ir, target, page):
    from app.services.document_table_page_safety_service import allow_confirmed_table

    if isinstance(target, set):
        # An in-place edit may refresh existing receipts, but cannot admit a new table.
        existing = {row["table_id"] for row in (safety or {}).get("confirmed_tables", [])}
        if safety and page in safety.get("excluded_page_numbers", []) and not target <= existing:
            _reject("target_table_not_searchable")
        order = [row['table_id'] for row in (safety or {}).get('confirmed_tables', [])]
        for table_id in sorted(target & existing):
            safety = allow_confirmed_table(safety, repaired_ir, table_id)
        if order and target & existing:
            safety['confirmed_tables'].sort(key=lambda row: order.index(row['table_id']))
            safety.pop('receipt_hash')
            safety['receipt_hash'] = canonical_hash(safety)
        return safety
    if safety and page in safety.get("excluded_page_numbers", []):
        return allow_confirmed_table(safety, repaired_ir, target)
    if safety and any(row.get("table_id") == target for row in safety.get("confirmed_tables", [])):
        return allow_confirmed_table(safety, repaired_ir, target)
    return safety


def _table_evidence(ir, projection, target, edit):
    from app.services.document_retrieval_projection_service import (
        _compact, _table_footnotes_for_row, build_table_row_context, rebuild_v3_evidence_text, render_table_row,
    )
    from app.services.document_source_reading_service import MAX_OPEN_BYTES, MAX_OPEN_UNITS, MAX_TURN_BYTES
    from app.services.document_table_result_service import TABLE_GROUP_MAX_ROWS, _table_groups

    table = next(t for t in ir["tables"] if t["table_id"] == target)
    cells = {c["cell_id"]: c for c in structure._cells(ir, target)}
    rows = sorted((row for row in ir["table_rows"] if row["table_id"] == target),
                  key=lambda row: row["row_index"])
    units = defaultdict(list)
    for chunk in projection["chunks"]:
        ref = chunk["source_ref"]
        if ref.get("table_id") == target:
            if chunk["page_no"] != cell_text.page_number(edit) or ref.get("page_no") != cell_text.page_number(edit):
                _reject("table_evidence_wrong_page")
            kind = ref["unit_kind"]
            key = ref.get("row_id") if kind == "table_row" else ref.get(kind.removeprefix("table_") + "_index")
            units[kind, key].append(chunk)

    def complete(kind, key, value):
        windows = sorted(units.pop((kind, key), []), key=lambda chunk: chunk["source_ref"]["char_start"])
        cursor = 0
        for chunk in windows:
            ref = chunk["source_ref"]
            start, end = ref["char_start"], ref["char_end"]
            if (start > cursor or rebuild_v3_evidence_text(ir, chunk) != chunk["evidence_text"]
                    or value[start:end] != chunk["evidence_text"]):
                _reject("table_evidence_window_changed")
            cursor = max(cursor, end)
        if not windows or cursor != len(value):
            _reject("table_evidence_incomplete")
        return windows

    for index, text in enumerate(table.get("caption", []), 1):
        complete("table_caption", index, f"表题：{_compact(text)}")
    for index, text in enumerate(table.get("footnote", []), 1):
        windows = complete("table_footnote", index, f"表注：{_compact(text)}")
        proof = (table.get("reviewed_table_notes") or {}).get(str(index))
        if proof and any(c["source_ref"].get("reviewed_table_note") != proof for c in windows):
            _reject("note_evidence_binding_changed")

    row_windows = []
    row_contexts = []
    for row in rows:
        index = row["row_index"]
        evidence = render_table_row(table, row, cells)
        windows = complete("table_row", row["row_id"], evidence)
        if any(w["source_ref"].get("row_index") != index for w in windows):
            _reject("table_evidence_row_order_changed")
        row_windows.append(windows)
        linked, whole = _table_footnotes_for_row(table, row, cells)
        context = build_table_row_context(table, row, rows, cells)
        row_contexts.append(context)
        if any(_compact(text) not in _compact(context["rendered_text"]) for _, text in whole):
            _reject("table_note_context_missing")
        for note_index, text in linked:
            if str(note_index) in (table.get("reviewed_table_notes") or {}) and text not in evidence:
                _reject("note_not_delivered_with_row")
    if units or not row_windows:
        _reject("table_evidence_members_changed")
    if edit["operation"] != "add_table":
        return
    if [r["row_index"] for r in rows] != list(range(1, edit["row_count"] + 1)):
        _reject("table_evidence_row_order_changed")

    # A full-width printed line and the immediately following data row have
    # their own citable windows. This checks the reader's existing row group,
    # without assigning a semantic relation to preceding headings.
    distinct = set()
    source_ids = set()
    grouped = False
    for i, (row, following) in enumerate(zip(rows, rows[1:])):
        origin = [cells[cid] for cid in row["cell_ids"]]
        if (len(origin) != 1 or origin[0]["is_header"] or origin[0]["colspan"] != edit["column_count"]
                or not origin[0]["text"] or len(following["cell_ids"]) < 2):
            continue
        grouped = True
        if (origin[0]["rowspan"] != 1 or len(row_windows[i]) != 1 or len(row_windows[i + 1]) != 1
                or not all(cells[cid].get("bbox") and _ordered_vertical(origin[0]["bbox"], cells[cid]["bbox"])
                           for cid in following["cell_ids"])):
            _reject("table_group_boundary_unproven")
        if (sum(bool(cells[cid]["text"]) for cid in following["cell_ids"]) >= 4
                and not row_contexts[i + 1]["merged_inherited_cell_ids"]
                and row["row_id"] not in row_contexts[i + 1]["context_row_ids"]):
            _reject("table_group_context_missing")
        for windows in (row_windows[i], row_windows[i + 1]):
            chunk = windows[0]
            ref = chunk["source_ref"]
            if (ref["row_id"] in distinct or ref["window_count"] != 1 or not ref.get("source_unit_id")
                    or ref["source_unit_id"] in source_ids):
                _reject("table_group_evidence_not_distinct")
            distinct.add(ref["row_id"])
            source_ids.add(ref["source_unit_id"])
    if grouped:
        roots, groups = _table_groups(ir)
        if groups.get(roots.get(target)) != [target]:
            _reject("table_group_crosses_table_boundary")
        sizes = [len(w["evidence_text"].encode("utf-8")) for windows in row_windows for w in windows]
        if (len(sizes) > TABLE_GROUP_MAX_ROWS or sum(sizes) > MAX_TURN_BYTES
                or any(sum(sizes[i:i + MAX_OPEN_UNITS]) > MAX_OPEN_BYTES for i in range(len(sizes)))):
            _reject("table_group_exceeds_reader_limit")


def verify_evidence(base_ir, baseline_projection, candidate, projection, payload, repair_hash):
    from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields

    derived, target, consumed = derive(base_ir, payload, repair_hash)
    derived["parse_run_id"] = candidate["parse_run_id"]
    expected = rebuild_document_ir_derived_fields(derived)
    if candidate != expected:
        _reject("repaired_ir_changed")
    page = cell_text.page_number(payload["edit"])
    old_ocr, old_table = page_repair._excluded_pages(baseline_projection)
    new_ocr, new_table = page_repair._excluded_pages(projection)
    if page in new_ocr or old_ocr != new_ocr or old_table - {page} != new_table - {page} or new_table - old_table:
        _reject("projection_page_exclusions_changed")

    targets = target if isinstance(target, set) else {target}
    if cell_text.is_cell_edit(payload["edit"]) and old_table != new_table:
        _reject("projection_page_exclusions_changed")

    def unaffected(chunk):
        ref = chunk["source_ref"]
        return ref.get("table_id") not in targets and ref.get("block_id") not in consumed

    def fingerprint(chunk):
        return (page_repair._unaffected_evidence_fingerprint(chunk), chunk.get("search_text"),
                chunk.get("evidence_segments"))

    if (any(c["source_ref"].get("block_id") in consumed for c in projection["chunks"])
            or [fingerprint(c) for c in baseline_projection["chunks"] if unaffected(c)] !=
               [fingerprint(c) for c in projection["chunks"] if unaffected(c)]):
        _reject("unaffected_evidence_changed")
    for table_id in sorted(targets):
        _table_evidence(candidate, projection, table_id, payload["edit"])
    return target


def _projection_rule_replay(old, current, *, old_ruleset, current_ruleset):
    from app.services.document_ocr_quality import EXCLUDED_PAGES

    def rules(projection, ruleset):
        return {
            "projection_schema_version": projection["schema_version"],
            "structure_ruleset_version": ruleset,
            "lexical_analyzer_version": projection["lexical_analyzer_version"],
            "chunk_policy": {key: value for key, value in projection["chunk_policy"].items()
                             if key != EXCLUDED_PAGES},
        }

    def evidence(projection):
        return Counter((chunk["source_unit_id"], page_repair._evidence_fingerprint(chunk))
                       for chunk in projection["chunks"])

    # Both here are projections of the same IR. Count evidence windows by
    # source and literal so a replacement counts as a removal and an addition.
    old_evidence, current_evidence = evidence(old), evidence(current)
    excluded = old_evidence - current_evidence
    reasons = {unit["source_unit_id"]: unit["reason"] for unit in current["excluded_units"]}
    excluded_by_reason = Counter()
    for (source_unit_id, _), count in excluded.items():
        if source_unit_id in reasons:
            excluded_by_reason[reasons[source_unit_id]] += count
    return {
        "base_rules": rules(old, old_ruleset),
        "current_rules": rules(current, current_ruleset),
        "excluded_evidence_count": sum(excluded.values()),
        "added_evidence_count": sum((current_evidence - old_evidence).values()),
        "excluded_evidence_by_reason": dict(excluded_by_reason),
    }


def guard_activation(conn, document, request, parse_run_id, projection, repair, payload):
    from app.services.document_retrieval_projection_service import build_kb_retrieval_projection_v3
    from app.services.document_source_coverage_service import build_source_coverage_ledger
    from app.services.document_structure_annotation_service import build_document_structure_annotation

    base = payload["base"]
    if (request["source_document_id"] != base["doc_id"] or request["source_file_id"] != base["file_id"]
            or request["source_file_sha256"] != base["source_file_sha256"]
            or request["expected_old_active_parse_run_id"] != base["base_parse_run_id"]
            or request["expected_old_active_retrieval_projection_id"] != base["base_projection_id"]
            or request["target_parse_run_id"] != parse_run_id
            or request["target_projection_id"] != projection["projection_id"]):
        _reject("request_scope_changed")
    loaded, record, old_projection = prepare(conn, base["doc_id"], repair, payload)
    page = cell_text.page_number(payload["edit"])
    try:
        new = page_repair._load_ir(conn, base["doc_id"], parse_run_id)
        page_repair._verify_active_indices(conn, record, old_projection)
    except page_repair.PageTextRepairError as exc:
        _reject(exc.code)
    base_ir = loaded["document_ir"]
    old_annotation = fetch_one(
        conn, "SELECT ruleset_version FROM document_structure_annotations WHERE annotation_id=%s",
        (old_projection["structure_annotation_id"],),
    )
    if not old_annotation:
        _reject("base_annotation_unavailable")
    # Replay current rules on the verified original IR, with its pinned OCR
    # page exclusions and table safety. The historical projection stays intact.
    baseline_annotation = build_document_structure_annotation(
        base_ir, source_document_id=base["doc_id"], parse_run_id=base["base_parse_run_id"],
        annotation_id=old_projection["structure_annotation_id"],
    )
    baseline_projection = build_kb_retrieval_projection_v3(
        document, base_ir, baseline_annotation,
        projection_id=base["base_projection_id"], embedding_identity=projection["embedding_identity"],
        table_page_safety=loaded["table_page_safety"],
        ocr_excluded_pages=sorted(page_repair._excluded_pages(old_projection)[0]),
    )
    candidate = new["document_ir"]
    target = verify_evidence(base_ir, baseline_projection, candidate, projection,
                             payload, repair["repair_hash"])
    if (new["raw_artifact_hash"] != loaded["raw_artifact_hash"]
            or new["table_page_alignment"] != loaded["table_page_alignment"]
            or new["table_page_safety"] != update_safety(loaded["table_page_safety"], candidate, target, page)
            or _physical_coverage(conn, candidate, page)[0] != base["physical_coverage_hash"]):
        _reject("base_artifacts_changed")
    ledger = carry_coverage(conn, base_ir, candidate, build_source_coverage_ledger(candidate), payload)
    if (_ledger(conn, parse_run_id)["coverage_state_hash"] != ledger["coverage_state_hash"]
            or (new.get("coverage_ledger") or {}).get("coverage_state_hash") != ledger["coverage_state_hash"]):
        _reject("source_coverage_readback_changed")
    return _projection_rule_replay(
        old_projection, baseline_projection,
        old_ruleset=old_annotation["ruleset_version"], current_ruleset=baseline_annotation["ruleset_version"],
    )
