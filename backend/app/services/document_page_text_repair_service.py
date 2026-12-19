"""Reviewed PDF page text fixes through canonical ingest and exact pair rollback."""
from __future__ import annotations

import copy
import hashlib
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.services import document_ingest_contract as contract
from app.services import document_ingest_request_service as requests
from app.services import document_ir_repository_service as ir_repo
from app.services import document_retrieval_projection_repository_service as projection_repo
from app.services import document_structure_annotation_repository_service as annotation_repo
from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_ocr_quality import EXCLUDED_PAGES
from app.services.text_supplement_contract import (
    MARGIN_ROLES,
    TEXT_KINDS,
    effective_operations,
    page_image_bbox,
    source_bbox_from_page_image,
    units_for_page,
)

from app.services import document_page_repair_review as review_v2

REPAIR_KIND = "page_text"
REPAIR_SOURCE = "reviewed_page_text_repair"
REPAIR_PROVENANCE = "page_text_repair"
IDENTITY_FIELDS = {"doc_id", "file_id", "source_sha256", "parse_run_id", "projection_id", "ir_hash"}
CANDIDATE_SOURCES = {"rapidocr_candidate_verified", "pdf_native_text"}
SOURCES = CANDIDATE_SOURCES | {"manual_transcription"}
DIGEST = re.compile(r"(?:sha256:)?[0-9a-f]{64}\Z")
VISUAL_KINDS = {"table", "table_placeholder", "table_like_text_candidate", "figure", "image", "chart",
                "flowchart", "diagram", "table_caption", "figure_caption"}
STRUCTURAL_KEYS = ("tables", "table_cells", "table_rows", "figures", "figure_nodes", "figure_edges")


class PageTextRepairError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def text_sha256(text: str) -> str:
    return sha256_uri(text)


def confirmation_hash(approval: dict) -> str:
    return canonical_hash({key: value for key, value in approval.items() if key != "confirmation_hash"})


def _is_v2(approval: dict) -> bool:
    return approval.get("approval_version") == review_v2.VERSION


def _review_validation(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except review_v2.ReviewError as exc:
        raise PageTextRepairError(exc.code) from exc


def _check_approval(approval: dict) -> None:
    if not isinstance(approval, dict):
        raise PageTextRepairError("page_repair_invalid_approval")
    v2 = _is_v2(approval)
    if approval.get("approval_version") not in (None, "page_text_repair/v1", review_v2.VERSION):
        raise PageTextRepairError("page_repair_approval_version_unsupported")
    if v2 and (not isinstance(approval.get("base_projection_hash"), str)
               or not DIGEST.fullmatch(approval["base_projection_hash"])):
        raise PageTextRepairError("page_repair_projection_hash_required")
    identity = approval.get("identity")
    if (
        not isinstance(identity, dict)
        or set(identity) != IDENTITY_FIELDS
        or not all(isinstance(value, str) and value.strip() for value in identity.values())
        or not DIGEST.fullmatch(identity["source_sha256"])
    ):
        raise PageTextRepairError("page_repair_invalid_identity")
    pages = approval.get("pages")
    if not isinstance(pages, list) or not pages:
        raise PageTextRepairError("page_repair_pages_required")
    if any(not isinstance(page, dict) for page in pages):
        raise PageTextRepairError("page_repair_invalid_page")
    seen = set()
    for page in pages:
        if not v2 and "whole_page_record_sha256" in page:
            raise PageTextRepairError("page_repair_whole_page_proof_changed")
        number = page.get("page_no")
        if type(number) is not int or number < 1 or number in seen:
            raise PageTextRepairError("page_repair_invalid_page")
        seen.add(number)
        source = page.get("source")
        if not isinstance(source, str) or source not in SOURCES:
            raise PageTextRepairError("page_repair_invalid_source")
        if not _nonempty(page.get("confirmed_by")):
            raise PageTextRepairError("page_repair_reviewer_required")
        if v2 and (source != "manual_transcription" or page.get("mode") != "replace"
                   or page.get("before_anchor") or page.get("after_anchor") or page.get("bbox") is not None):
            raise PageTextRepairError("page_repair_v2_requires_reviewed_blocks")
        for field in ("candidate", "confirmed"):
            text = page.get(field + "_text")
            if (not (_nonempty(text) or ((field == "candidate" or v2) and text == ""))
                    or "\x00" in text or "\r" in text):
                raise PageTextRepairError("page_repair_invalid_text")
            try:
                digest = text_sha256(text)
            except UnicodeError as exc:
                raise PageTextRepairError("page_repair_invalid_text") from exc
            if digest != page.get(field + "_sha256"):
                raise PageTextRepairError("page_repair_text_hash_mismatch")
        if v2:
            if not isinstance(page.get("render"), dict):
                raise PageTextRepairError("page_repair_render_required")
            _review_validation(review_v2.check_page_review, identity, page, approval=approval)
            continue
        _check_candidate_source(page)
        mode = page.get("mode")
        if mode == "insert":
            if not all(_nonempty(page.get(key)) for key in ("before_anchor", "after_anchor")):
                raise PageTextRepairError("page_repair_two_anchors_required")
            if page.get("replace_old_blocks"):
                raise PageTextRepairError("page_repair_old_block_review_invalid")
        elif mode == "replace":
            if page.get("before_anchor") or page.get("after_anchor"):
                raise PageTextRepairError("page_repair_replace_anchor_conflict")
            if page.get("whole_page_reviewed") is not True or page.get("near_total_loss_confirmed") is not True:
                raise PageTextRepairError("page_repair_whole_page_review_required")
            if page.get("bbox") is not None:
                raise PageTextRepairError("page_repair_replace_requires_page_scope")
            _old_block_reviews(page)
        else:
            raise PageTextRepairError("page_repair_invalid_mode")
        if not isinstance(page.get("render"), dict):
            raise PageTextRepairError("page_repair_render_required")
        if page.get("bbox") is not None and not _valid_bbox(page["bbox"]):
            raise PageTextRepairError("page_repair_invalid_bbox")
    try:
        valid_hash = confirmation_hash(approval)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise PageTextRepairError("page_repair_invalid_approval") from exc
    if approval.get("confirmation_hash") != valid_hash:
        raise PageTextRepairError("page_repair_confirmation_hash_mismatch")


def _check_candidate_source(page: dict) -> None:
    source = page["source"]
    # Previously approved machine/native pages already identify their candidate.
    candidate_source = page.get("candidate_source", source)
    manual = source == "manual_transcription"
    if (not isinstance(candidate_source, str) or candidate_source not in CANDIDATE_SOURCES
            or (not manual and source != candidate_source)):
        raise PageTextRepairError("page_repair_candidate_source_mismatch")
    config = page.get("ocr_config")
    if candidate_source == "rapidocr_candidate_verified":
        if not isinstance(config, dict) or type(config.get("red_channel")) is not bool:
            raise PageTextRepairError("page_repair_candidate_config_required")
    elif config is not None:
        raise PageTextRepairError("page_repair_candidate_source_mismatch")
    candidate = page["candidate_text"]
    engine = page.get("engine_version")
    if not candidate:
        if not manual or engine is not None:
            raise PageTextRepairError("page_repair_candidate_incomplete")
    elif not _nonempty(engine):
        raise PageTextRepairError("page_repair_engine_version_required")
    elif manual and _literal_text(candidate) == _literal_text(page["confirmed_text"]):
        raise PageTextRepairError("page_repair_manual_matches_candidate")


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_bbox(box: Any) -> bool:
    return (
        isinstance(box, list) and len(box) == 4
        and all(type(value) in (float, int) and math.isfinite(value) for value in box)
        and 0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000
    )


def _verified_pdf_bytes(path: Path, source_sha256: str) -> bytes:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise PageTextRepairError("page_repair_source_unavailable") from exc
    if hashlib.sha256(data).hexdigest() != source_sha256.removeprefix("sha256:"):
        raise PageTextRepairError("page_repair_source_changed")
    return data


def _open_pdf(path: Path, source_sha256: str):
    import fitz

    try:
        pdf = fitz.open(stream=_verified_pdf_bytes(path, source_sha256), filetype="pdf")
    except (ValueError, RuntimeError) as exc:
        if isinstance(exc, PageTextRepairError):
            raise
        raise PageTextRepairError("page_repair_source_unreadable") from exc
    if pdf.needs_pass or not len(pdf):
        pdf.close()
        raise PageTextRepairError("page_repair_source_unreadable")
    return pdf


def _render_page(pdf, page_no: int, source_sha256: str, *, dpi: int = 200) -> tuple[dict, bytes]:
    import fitz

    if type(page_no) is not int or not 1 <= page_no <= len(pdf):
        raise PageTextRepairError("page_repair_page_unavailable")
    page = pdf[page_no - 1]
    rect = page.rect
    if rect.is_empty or rect.is_infinite:
        raise PageTextRepairError("page_repair_page_unavailable")
    zoom = min(dpi / 72, 4199 / max(rect.width, rect.height),
               math.sqrt(15_990_000 / (rect.width * rect.height)))
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
        png = pix.tobytes("png")
    except (ValueError, RuntimeError) as exc:
        raise PageTextRepairError("page_repair_render_unavailable") from exc
    return {
        "render_version": "pymupdf/" + fitz.VersionBind,
        "source_sha256": source_sha256,
        "image_sha256": "sha256:" + hashlib.sha256(png).hexdigest(),
        "page_no": page_no,
        "dpi": dpi,
        "zoom": zoom,
        "channel": "rgb",
        "rotation": page.rotation,
        "cropbox": list(page.cropbox),
        "page_rect": list(rect),
        "width": pix.width,
        "height": pix.height,
    }, png


def render_page_for_review(source_path: Path, page_no: int, source_sha256: str) -> tuple[dict, bytes]:
    with _open_pdf(Path(source_path), source_sha256) as pdf:
        return _render_page(pdf, page_no, source_sha256)


def _literal_text(value: str) -> str:
    return "".join(value.split())


def _native_text(pdf, page_no: int) -> dict:
    import fitz

    if type(page_no) is not int or not 1 <= page_no <= len(pdf):
        raise PageTextRepairError("page_repair_page_unavailable")
    page = pdf[page_no - 1]
    try:
        if any(span.get("type") == 3 or span.get("opacity", 1) <= 0 for span in page.get_texttrace()):
            raise PageTextRepairError("page_repair_native_layer_not_visible")
        text = page.get_text("text", sort=True).strip()
    except (ValueError, RuntimeError) as exc:
        if isinstance(exc, PageTextRepairError):
            raise
        raise PageTextRepairError("page_repair_native_text_unavailable") from exc
    if not text:
        raise PageTextRepairError("page_repair_native_text_unavailable")
    return {"status": "complete", "text": text, "engine_version": "pymupdf/" + fitz.VersionBind}


def native_text_for_review(source_path: Path, page_no: int, source_sha256: str) -> dict:
    try:
        with _open_pdf(Path(source_path), source_sha256) as pdf:
            return _native_text(pdf, page_no)
    except PageTextRepairError as exc:
        return {"status": "incomplete", "reason": exc.code}


def _check_native_page(pdf, approval_page: dict) -> None:
    if approval_page["source"] != "pdf_native_text":
        return
    extracted = _native_text(pdf, approval_page["page_no"])
    if extracted["engine_version"] != approval_page["engine_version"]:
        raise PageTextRepairError("page_repair_native_engine_changed")
    original = _literal_text(extracted["text"])
    if _literal_text(approval_page["candidate_text"]) != original:
        raise PageTextRepairError("page_repair_native_candidate_changed")
    confirmed = _literal_text(approval_page["confirmed_text"])
    first = original.find(confirmed)
    if first < 0 or original.find(confirmed, first + 1) >= 0:
        raise PageTextRepairError("page_repair_native_text_not_unique")


def _document(conn, doc_id: str, *, lock: bool = False) -> dict:
    if not _nonempty(doc_id):
        raise PageTextRepairError("page_repair_invalid_identity")
    row = fetch_one(
        conn,
        """SELECT d.doc_id,d.source_file_id,d.active_parse_run_id,d.active_retrieval_projection_id,
                  d.current_ingest_request_id,d.retrieval_tier,d.is_searchable,
                  f.storage_backend,f.storage_key,f.stored_path,f.file_sha256,f.lifecycle_status
             FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
            WHERE d.doc_id=%s""" + (" FOR UPDATE OF d" if lock else ""),
        (doc_id,),
    )
    if not row or row["lifecycle_status"] not in (None, "active"):
        raise PageTextRepairError("page_repair_document_unavailable")
    return dict(row)


def _pair(row: dict) -> dict:
    return {"parse_run_id": row.get("active_parse_run_id"),
            "projection_id": row.get("active_retrieval_projection_id")}


def _approval_pair(identity: dict) -> dict:
    return {key: identity[key] for key in ("parse_run_id", "projection_id")}


def _source_path(document: dict) -> Path:
    try:
        path = require_local_path(document)
    except OSError as exc:
        raise PageTextRepairError("page_repair_source_unavailable") from exc
    if path.suffix.lower() != ".pdf":
        raise PageTextRepairError("page_repair_pdf_required")
    return path


def _load_ir(conn, doc_id: str, parse_run_id: str, *, expected_hash: str | None = None) -> dict:
    try:
        bundle = ir_repo.load_document_ir(conn, parse_run_id)
    except (OSError, ValueError) as exc:
        raise PageTextRepairError("page_repair_ir_unavailable") from exc
    ir = bundle["document_ir"]
    if (ir.get("schema_version") != "document_ir/v3"
            or ir.get("page_semantics") != "physical_page"
            or bundle.get("source_document_id") != doc_id
            or ir.get("parse_run_id") != parse_run_id
            or not ir.get("ir_hash")):
        raise PageTextRepairError("page_repair_active_v3_required")
    if expected_hash is not None and ir["ir_hash"] != expected_hash:
        raise PageTextRepairError("page_repair_ir_changed")
    return bundle


def _projection_record(conn, doc_id: str, pair: dict, *, status: str) -> dict:
    row = fetch_one(
        conn,
        """SELECT * FROM document_retrieval_projections
           WHERE source_document_id=%s AND parse_run_id=%s AND projection_id=%s AND status=%s""",
        (doc_id, pair["parse_run_id"], pair["projection_id"], status),
    )
    if not row or int(row.get("chunk_count") or 0) < 1:
        raise PageTextRepairError("page_repair_active_v3_required")
    return dict(row)


def _load_projection(conn, record: dict, ir: dict) -> dict:
    annotation = fetch_one(
        conn,
        """SELECT * FROM document_structure_annotations WHERE annotation_id=%s AND source_document_id=%s
           AND parse_run_id=%s AND status='verified'""",
        (record["structure_annotation_id"], record["source_document_id"], record["parse_run_id"]),
    )
    if not annotation:
        raise PageTextRepairError("page_repair_projection_unavailable")
    try:
        return projection_repo.load_retrieval_projection(
            record, document_ir=ir, structure_annotation=annotation_repo.load_structure_annotation(dict(annotation))
        )
    except (OSError, ValueError) as exc:
        raise PageTextRepairError("page_repair_projection_unavailable") from exc


def _baseline(conn, document: dict, identity: dict | None = None, *, v2: bool = False) -> tuple[dict, dict, dict]:
    pair = _pair(document)
    if not all(pair.values()) or not document["is_searchable"] or document["retrieval_tier"] != "canonical":
        raise PageTextRepairError("page_repair_active_v3_required")
    if identity and (pair != _approval_pair(identity)
                     or document["source_file_id"] != identity["file_id"]
                     or document["file_sha256"] != identity["source_sha256"]):
        raise PageTextRepairError("page_repair_active_pair_changed")
    doc_id = document["doc_id"]
    loaded = _load_ir(conn, doc_id, pair["parse_run_id"], expected_hash=(identity or {}).get("ir_hash"))
    ir = loaded["document_ir"]
    file_hash = document["file_sha256"]
    ir_file_hash = ir.get("source_file_sha256")
    if not _nonempty(file_hash) or not _nonempty(ir_file_hash) or file_hash.removeprefix("sha256:") != ir_file_hash.removeprefix("sha256:"):
        raise PageTextRepairError("page_repair_source_changed")
    if not v2 and effective_operations(ir):
        raise PageTextRepairError("page_repair_active_supplement")
    record = _projection_record(conn, doc_id, pair, status="active")
    identity = {**pair, "doc_id": doc_id, "file_id": document["source_file_id"],
                "source_sha256": file_hash, "ir_hash": ir["ir_hash"]}
    return identity, loaded, record


def scan_document(conn, doc_id: str, *, v2: bool = False) -> dict:
    try:
        document = _document(conn, doc_id)
        identity, loaded, record = _baseline(conn, document, v2=True) if v2 else _baseline(conn, document)
        projection = _load_projection(conn, record, loaded["document_ir"])
        with _open_pdf(_source_path(document), identity["source_sha256"]) as pdf:
            outcome = {"status": "eligible", "identity": identity, "page_count": len(pdf)}
            if v2:
                outcome["base_projection_hash"] = projection["projection_hash"]
            return outcome
    except PageTextRepairError as exc:
        return {"status": "skipped", "reason": exc.code}


def load_review_page(conn, identity: dict, page_no: int, *, v2: bool = False, checked_render=None) -> dict:
    document = _document(conn, identity["doc_id"])
    _, loaded, record = (_baseline(conn, document, identity, v2=True)
                         if v2 else _baseline(conn, document, identity))
    ir = loaded["document_ir"]
    current = units_for_page(ir, page_no)
    result = {
        "source_path": _source_path(document),
        "current_text": "\n\n".join(u["text"] for u in current if u["text"]),
        "old_body_blocks": [
            {"block_id": block["block_id"], "block_sha256": canonical_hash(block), "text": block["text"]}
            for block in _ordered_blocks(ir, page_no) if _matches_body(block) and _nonempty(block.get("text"))
        ],
    }
    if v2:
        from app.services.document_page_repair_v2 import supplement_dependencies

        keys = ("blocks", "tables", "table_cells", "figures")
        result["current_units"] = {key: [unit for unit in ir.get(key, []) if _has_page(unit, page_no)]
                                   for key in keys}
        if checked_render is not None:
            from app.services.document_page_repair_checked_text import old_units

            raw_pages = (loaded.get("raw_ocr_payload") or {}).get("pages", [])
            source_items = [item for raw_page in raw_pages if raw_page.get("page_idx") == page_no - 1
                            for item in raw_page.get("items", [])]
            result["checked_old_units"] = old_units(result["current_units"], checked_render, source_items)
        result["table_cell_hashes"] = {table["table_id"]: canonical_hash([
            cell for cell in ir.get("table_cells", []) if cell.get("table_id") == table["table_id"]
        ]) for table in result["current_units"]["tables"]}
        result["protected_supplement_ids"] = sorted(supplement_dependencies(ir))
        projection = _load_projection(conn, record, ir)
        result["current_evidence"] = [chunk for chunk in projection["chunks"] if chunk["page_no"] == page_no]
        result["base_projection_hash"] = projection["projection_hash"]
    return result


def freeze_checked_slices(conn, approval):
    from app.services.document_page_repair_v2 import freeze_checked_slice, partition_checked_page

    identity = approval["identity"]
    document = _document(conn, identity["doc_id"])
    _, loaded, _ = _baseline(conn, document, identity, v2=True)
    for page in approval["pages"]:
        ir, raw_ocr = loaded["document_ir"], loaded.get("raw_ocr_payload")
        if page.get("coverage") == [] and page.get("body_blocks") == []:
            partition_checked_page(ir, page, raw_ocr)
        freeze_checked_slice(ir, page, raw_ocr)


def checked_write_count(approval):
    """Return a count only for a wholly checked document."""
    from app.services.document_page_repair_checked_text import METHOD

    pages = approval["pages"]
    if pages and all(page.get("evidence_method") == METHOD for page in pages):
        return sum(len(page["checked_writes"]) for page in pages)
    return None


def _has_page(item: dict, page_no: int) -> bool:
    return page_no in (item.get("page_numbers") or [item.get("page_no")])


def _protected_units(ir: dict, page_no: int) -> list[dict]:
    identifiers = set()
    visual = [item for key in ("tables", "figures") for item in ir.get(key, []) if _has_page(item, page_no)]
    for item in visual:
        for key in ("source_block_ids", "caption_block_ids", "footnote_block_ids"):
            identifiers.update(item.get(key) or [])
        identifiers.add(item.get("source_block_id"))
    return visual + [
        block for block in ir.get("blocks", []) if _has_page(block, page_no) and (
            block.get("block_kind") in VISUAL_KINDS or block.get("block_id") in identifiers
            or block.get("role_hint") in {"table_caption", "table_footnote", "figure_caption"}
        )
    ]


def _coordinates(render: dict) -> dict:
    crop = render["cropbox"]
    return {
        "pdf_rotation": render["rotation"], "width_px": render["width"], "height_px": render["height"],
        "render_spec": {"page_rect": render["page_rect"], "scale": render["zoom"],
                        "unrotated_page_size": [crop[2] - crop[0], crop[3] - crop[1]]},
    }


def _block_order(block: dict) -> int:
    return int(block.get("page_order_index") or 0)


def _ordered_blocks(ir: dict, page_no: int) -> list[dict]:
    return sorted((b for b in ir.get("blocks", []) if b.get("page_no") == page_no), key=_block_order)


def _find_anchor(blocks: list[dict], anchor: str) -> tuple[dict, int]:
    found = []
    for block in blocks:
        text = str(block.get("text") or "")
        start = text.find(anchor)
        if start >= 0:
            found.append((block, start))
            if text.find(anchor, start + 1) >= 0:
                raise PageTextRepairError("page_repair_anchor_not_unique")
    if len(found) != 1:
        raise PageTextRepairError("page_repair_anchor_not_unique")
    return found[0]


def _check_visual_boundaries(
    page: dict, protected: list[dict], before: dict, after: dict, raw_ocr: dict | None,
) -> None:
    if not protected:
        return
    box = page.get("bbox")
    if box is None:
        raise PageTextRepairError("page_repair_table_figure_boundary")
    image = _coordinates(page["render"])
    source_boxes = {}
    for raw_page in (raw_ocr or {}).get("pages", []):
        if raw_page.get("page_idx") != page["page_no"] - 1:
            continue
        for source_item in raw_page.get("items", []):
            raw_id = source_item.get("source_item_id") or source_item.get("item_id")
            if raw_id:
                source_boxes.setdefault(raw_id, []).append(source_item.get("bbox"))
    for item in protected:
        if len(item.get("page_numbers") or []) > 1:
            raise PageTextRepairError("page_repair_table_figure_boundary")
        other, _ = page_image_bbox(item, image)
        if other is None:
            source_ids = item.get("source_item_ids") or [item.get("source_item_id")]
            candidates = [raw_box for source_id in source_ids for raw_box in source_boxes.get(source_id, [])]
            if len(candidates) == 1 and _valid_bbox(candidates[0]):
                other, _ = page_image_bbox({**item, "bbox": candidates[0],
                                             "bbox_space": "mineru_normalized_1000"}, image)
        if other is None:
            raise PageTextRepairError("page_repair_table_figure_boundary")
        same_column = max(box[0], other[0]) < min(box[2], other[2])
        if same_column and (max(box[1], other[1]) < min(box[3], other[3])
                            or _block_order(before) <= _block_order(item) <= _block_order(after)):
            raise PageTextRepairError("page_repair_table_figure_boundary")


def _new_block(page: dict, identity: dict, repair_hash: str) -> dict:
    page_no = page["page_no"]
    text = page["confirmed_text"]
    bbox = (source_bbox_from_page_image(page["bbox"], _coordinates(page["render"]))
            if page.get("bbox") else None)
    block_id = "dblock_" + canonical_hash([repair_hash, page_no])[7:31]
    proof = {
        "source": page["source"], "engine_version": page.get("engine_version"),
        "repair_hash": repair_hash, "image_sha256": page["render"]["image_sha256"],
        "source_sha256": identity["source_sha256"], "page_no": page_no,
        "confirmed_sha256": page["confirmed_sha256"], "candidate_sha256": page["candidate_sha256"],
        "location_scope": "region" if bbox else "page",
    }
    if "candidate_source" in page:
        proof["candidate_source"] = page["candidate_source"]
        if page.get("ocr_config") is not None:
            proof["ocr_config"] = page["ocr_config"]
    ref = {"source_type": REPAIR_SOURCE, REPAIR_PROVENANCE: proof, "page_no": page_no}
    locator = f"page:{page_no}"
    if bbox:
        locator += ";bbox:" + ",".join(str(value) for value in bbox)
    return {
        "block_id": block_id, "page_no": page_no, "unit_kind": "block", "block_kind": "text_segment",
        "role_hint": "body", "text": text, "text_hash": page["confirmed_sha256"],
        "block_hash": canonical_hash({"text": text, "source_ref": ref, "bbox": bbox}),
        "bbox": bbox, "bbox_space": "mineru_normalized_1000" if bbox else None,
        "source_page_size": _coordinates(page["render"])["render_spec"]["unrotated_page_size"] if bbox else None,
        "locator": locator, "source_item_id": block_id, "source_ref": ref,
        "page_order_source": REPAIR_SOURCE,
    }


def _new_v2_block(page, draft, identity, repair_hash, *, original=None):
    individual = {**page, "confirmed_text": draft["text"], "confirmed_sha256": text_sha256(draft["text"]),
                  "bbox": draft["bbox"]}
    block = _new_block(individual, identity, repair_hash)
    proof = block["source_ref"][REPAIR_PROVENANCE]
    proof.update({"approval_version": review_v2.VERSION, "agreement": page["agreement"],
                  "region_ids": draft["region_ids"]})
    if original is not None:
        proof["old_block_sha256"] = draft["block_sha256"]
        ref = {**(original.get("source_ref") or {}), **block["source_ref"]}
        block = {**original, "source_ref": ref, "text": block["text"], "text_hash": block["text_hash"]}
    else:
        block_id = "dblock_" + canonical_hash([repair_hash, page["page_no"], draft["draft_id"]])[7:31]
        block.update(block_id=block_id, source_item_id=block_id,
                     block_kind={"heading": "section_heading", "paragraph": "text_segment", "list": "list"}[draft["kind"]],
                     role_hint="heading" if draft["kind"] == "heading" else "body",
                     page_order_index=draft["page_order_index"], order_index=draft["page_order_index"])
    block["block_hash"] = canonical_hash(
        {"text": block["text"], "source_ref": block["source_ref"], "bbox": block["bbox"]})
    return block


def _matches_body(block: dict) -> bool:
    return (block.get("block_kind") in TEXT_KINDS
            and block.get("role_hint") not in MARGIN_ROLES)


def _old_block_reviews(page: dict) -> dict:
    rows = page.get("replace_old_blocks", [])
    if not isinstance(rows, list):
        raise PageTextRepairError("page_repair_old_block_review_invalid")
    decisions = {}
    for row in rows:
        if not isinstance(row, dict) or not _nonempty(row.get("block_id")) or not _nonempty(row.get("block_sha256")):
            raise PageTextRepairError("page_repair_old_block_review_invalid")
        block_id, disposition = row["block_id"], row.get("disposition")
        if (block_id in decisions or disposition not in ("preserved", "ocr_error_confirmed", "image_margin_confirmed")
                or (disposition != "preserved" and not _nonempty(row.get("reason")))):
            raise PageTextRepairError("page_repair_old_block_review_invalid")
        decisions[block_id] = row
    return decisions


def _review_replaced_body(page: dict, body: list[dict]) -> None:
    decisions = _old_block_reviews(page)
    confirmed = _literal_text(page["confirmed_text"])
    position = 0
    for block in body:
        text = _literal_text(str(block.get("text") or ""))
        if not text:
            continue
        decision = decisions.pop(block["block_id"], None)
        if decision and canonical_hash(block) != decision["block_sha256"]:
            raise PageTextRepairError("page_repair_old_block_changed")
        if decision and decision["disposition"] != "preserved":
            continue
        start = confirmed.find(text, position)
        if start < 0:
            raise PageTextRepairError("page_repair_old_block_review_required")
        position = start + len(text)
    if decisions:
        raise PageTextRepairError("page_repair_old_block_review_invalid")


def _apply_page(
    ir: dict, page: dict, identity: dict, repair_hash: str, raw_ocr: dict | None,
) -> None:
    page_no = page["page_no"]
    blocks = _ordered_blocks(ir, page_no)
    protected = _protected_units(ir, page_no)
    new = _new_block(page, identity, repair_hash)
    if page["mode"] == "insert":
        before, end = _find_anchor(blocks, page["before_anchor"])
        after, start = _find_anchor(blocks, page["after_anchor"])
        end += len(page["before_anchor"])
        positions = [blocks.index(before), blocks.index(after)]
        between = blocks[positions[0] + 1:positions[1]]
        # The verified interval has no existing source text and crosses no
        # ambiguous order. A repair between existing blocks keeps their proofs.
        if (not _matches_body(before) or not _matches_body(after)
                or before in protected or after in protected
                or positions[1] <= positions[0] or any(block not in protected for block in between)
                or _block_order(before) >= _block_order(after)
                or before["text"][end:].strip() or after["text"][:start].strip()):
            raise PageTextRepairError("page_repair_anchor_not_adjacent")
        if page["confirmed_text"].strip() in before["text"] or page["confirmed_text"].strip() in after["text"]:
            raise PageTextRepairError("page_repair_insert_already_present")
        _check_visual_boundaries(page, protected, before, after, raw_ocr)
        new_order = _block_order(after)
        # Preserve existing block receipts and table/figure geometry. Move an
        # entire order slot only when needed, retaining relative reading order.
        for item in [*blocks, *[p for p in protected if not p.get("block_id")]]:
            if _block_order(item) >= new_order:
                item["page_order_index"] = _block_order(item) + 1
                if "page_order_index_by_page" in item:
                    item["page_order_index_by_page"] = {
                        **{str(key): value for key, value in item["page_order_index_by_page"].items()},
                        str(page_no): item["page_order_index"],
                    }
        new["page_order_index"] = new_order
        new["order_index"] = new_order
        blocks.insert(positions[1], new)
    else:
        if protected or any(not _matches_body(b) and b.get("role_hint") not in MARGIN_ROLES for b in blocks):
            raise PageTextRepairError("page_repair_table_figure_boundary")
        body = [block for block in blocks if _matches_body(block)]
        before_size = sum(len("".join(str(block.get("text") or "").split())) for block in body)
        repaired_size = len(_literal_text(page["confirmed_text"]))
        if before_size * 100 > repaired_size * 15:
            raise PageTextRepairError("page_repair_not_near_total_loss")
        _review_replaced_body(page, body)
        new["page_order_index"] = min((_block_order(b) for b in body), default=1)
        new["order_index"] = new["page_order_index"]
        blocks = [b for b in blocks if b not in body]
        # Headers and footers keep their provenance and positions.
        blocks.append(new)
        blocks.sort(key=_block_order)
    ir["blocks"] = sorted(
        [block for block in ir.get("blocks", []) if block.get("page_no") != page_no] + blocks,
        key=lambda block: (int(block.get("page_no") or 0), _block_order(block)),
    )


def _derive_ir(ir: dict, approval: dict, raw_ocr: dict | None = None, page_pixels: dict | None = None) -> dict:
    result = copy.deepcopy(ir)
    if _is_v2(approval):
        from app.services.document_page_repair_v2 import apply_page

        manifest = dict(result.get("page_repair_manifest") or {})
        for page in approval["pages"]:
            _review_validation(apply_page, result, page, approval["identity"], approval["confirmation_hash"],
                               raw_ocr, (page_pixels or {}).get(page["page_no"]))
            manifest[str(page["page_no"])] = {
                "approval_version": review_v2.VERSION, "confirmation_hash": approval["confirmation_hash"],
                "source_sha256": approval["identity"]["source_sha256"], "agreement": page["agreement"],
            }
            if "checked_writes" in page:
                manifest[str(page["page_no"])].update(
                    checked_slots_sha256=page["checked_slots_sha256"], checked_writes=page["checked_writes"])
        result["page_repair_manifest"] = manifest
    else:
        for page in approval["pages"]:
            _apply_page(result, page, approval["identity"], approval["confirmation_hash"], raw_ocr)
    return result


def _prepare(conn, document: dict, approval: dict) -> tuple[dict, dict]:
    v2 = _is_v2(approval)
    identity, loaded, record = (_baseline(conn, document, approval["identity"], v2=True)
                                if v2 else _baseline(conn, document, approval["identity"]))
    ir = loaded["document_ir"]
    projection = _load_projection(conn, record, ir)
    _check_projection_hash(approval, projection)
    table_exclusions = _excluded_pages(projection)[1]
    from app.parsing.page_coverage import source_page_state

    page_pixels = {}
    with _open_pdf(_source_path(document), identity["source_sha256"]) as pdf:
        for page in approval["pages"]:
            page_pixels[page["page_no"]] = _check_render(pdf, identity, page, v2)
            if source_page_state(pdf[page["page_no"] - 1]) in {"blank", "source_check_unavailable"}:
                raise PageTextRepairError("page_repair_source_page_unavailable")
            if page["page_no"] in table_exclusions:
                raise PageTextRepairError("page_repair_table_figure_boundary")
    _derive_ir(ir, approval, loaded.get("raw_ocr_payload"), page_pixels)
    return identity, loaded


def _check_projection_hash(approval, projection):
    if _is_v2(approval) and projection.get("projection_hash") != approval["base_projection_hash"]:
        raise PageTextRepairError("page_repair_base_projection_changed")


def _check_render(pdf, identity, page, v2):
    meta, png = _render_page(pdf, page["page_no"], identity["source_sha256"],
                             dpi=review_v2.RENDER_DPI if v2 else 200)
    if meta != page["render"]:
        raise PageTextRepairError("page_repair_render_changed")
    if v2:
        from app.services.document_page_repair_checked_text import METHOD, check_image

        if page.get("evidence_method") == METHOD:
            _review_validation(check_image, png, page)
            return {}
        return _review_validation(review_v2.check_rendered_layout, png, page)
    _check_native_page(pdf, page)


def _verify_source_geometry(document, approval):
    identity = approval["identity"]
    source_path = _source_path(document)
    if not _is_v2(approval):
        _verified_pdf_bytes(source_path, identity["source_sha256"])
        return None
    with _open_pdf(source_path, identity["source_sha256"]) as pdf:
        return {page["page_no"]: _check_render(pdf, identity, page, True) for page in approval["pages"]}


def preflight_document(conn, approval: dict) -> dict:
    _check_approval(approval)
    document = _document(conn, approval["identity"]["doc_id"])
    identity, _ = _prepare(conn, document, approval)
    return {"status": "ready", "identity": identity, "page_numbers": [p["page_no"] for p in approval["pages"]]}


def build_page_text_repair(
    document: dict, base_ir: dict, repair: dict, approval: dict, raw_ocr: dict | None,
) -> dict:
    from app.parsing.page_coverage import coverage_receipt, ir_content_pages, source_page_state

    _check_approval(approval)
    identity = approval["identity"]
    if (repair.get("repair_hash") != approval["confirmation_hash"]
            or _pair(document) != _approval_pair(identity)
            or base_ir.get("schema_version") != "document_ir/v3"
            or base_ir.get("page_semantics") != "physical_page"
            or base_ir.get("ir_hash") != identity["ir_hash"]):
        raise PageTextRepairError("page_repair_active_pair_changed")
    if not _is_v2(approval) and effective_operations(base_ir):
        raise PageTextRepairError("page_repair_active_supplement")
    previous = base_ir.get("page_coverage") or {}
    states = {page["page_no"]: page["source_state"] for page in previous.get("pages", [])}
    with _open_pdf(_source_path(document), identity["source_sha256"]) as pdf:
        if set(states) != set(range(1, len(pdf) + 1)):
            states = {number: source_page_state(pdf[number - 1]) for number in range(1, len(pdf) + 1)}
        page_pixels = {page["page_no"]: _check_render(pdf, identity, page, _is_v2(approval))
                       for page in approval["pages"]}
    rendered = _derive_ir(base_ir, approval, raw_ocr, page_pixels)
    rendered["page_coverage"] = coverage_receipt(states, ir_content_pages(rendered), previous=previous)
    rendered["parser_backend"] = str(base_ir.get("parser_backend") or "unknown") + "," + REPAIR_SOURCE
    return rendered


def _excluded_pages(projection: dict) -> tuple[set[int], set[int]]:
    stats = projection.get("stats") or {}
    safety = stats.get("table_page_safety") or {}
    return (set((projection.get("chunk_policy") or {}).get(EXCLUDED_PAGES, [])),
            set(safety.get("excluded_page_numbers", [])))


def _evidence_fingerprint(chunk: dict) -> tuple:
    ref = chunk.get("source_ref") or {}
    return (
        chunk.get("page_no"), chunk.get("chunk_kind"), ref.get("unit_kind"),
        ref.get("block_id"), ref.get("table_id"), ref.get("row_id"),
        ref.get("figure_id"), ref.get("node_id"), ref.get("edge_id"),
        ref.get("char_start"), ref.get("char_end"), chunk.get("evidence_text"),
    )


def _unaffected_evidence_fingerprint(
    chunk: dict, *, checked: bool = False, baseline_source_ids: dict | None = None,
) -> tuple:
    ref = chunk.get("source_ref") or {}
    source_item_id = ref.get("source_item_id")
    if checked and source_item_id is None and baseline_source_ids is not None:
        # Older frozen projections identify a block by block_id alone. Resolve
        # that missing field against the signed original IR, never the candidate.
        source_item_id = baseline_source_ids.get(ref.get("block_id"))
    return (
        _evidence_fingerprint(chunk),
        chunk.get("page_order_index"),
        source_item_id if checked else None,
        canonical_hash({key: ref.get(key) for key in (
            "bbox", "locator", "page_order_index", "row_index", "cell_ids", "footnote_index",
            "serialized_evidence_kind", "paired_structure_kind", "paired_structure_hash",
        )}),
    )


def _verify_repaired_evidence(
    base_ir: dict, base_projection: dict, candidate_ir: dict, projection: dict, approval: dict, raw_ocr: dict | None,
    page_pixels: dict | None = None,
) -> None:
    from app.services.document_distillation_ir_service import rebuild_document_ir_derived_fields

    derived = _derive_ir(base_ir, approval, raw_ocr, page_pixels)
    derived["parse_run_id"] = candidate_ir["parse_run_id"]
    expected_ir = rebuild_document_ir_derived_fields(derived)
    if any(candidate_ir.get(key) != expected_ir.get(key)
           for key in ("blocks", *STRUCTURAL_KEYS, "page_repair_manifest", "text_supplement_operations", "text_supplement_inverse_markers")):
        raise PageTextRepairError("page_repair_ir_content_changed")
    targets = {page["page_no"] for page in approval["pages"]}
    for old, new in zip(_excluded_pages(base_projection), _excluded_pages(projection)):
        if new & targets or new - old or (new - targets) != (old - targets):
            raise PageTextRepairError("page_repair_projection_pages_changed")

    candidate_blocks = {block["block_id"]: block for block in candidate_ir["blocks"]}
    checked_pages = {page["page_no"] for page in approval["pages"] if "checked_writes" in page}
    checked_ids = {write["block_id"] for page in approval["pages"] for write in page.get("checked_writes", [])}

    if checked_pages:
        baseline_source_ids = {b["block_id"]: b.get("source_item_id") for b in base_ir["blocks"]}

        def retained(projection, source_ids=None):
            evidence = []
            for chunk in projection["chunks"]:
                if chunk.get("page_no") not in checked_pages:
                    continue
                block_id = (chunk.get("source_ref") or {}).get("block_id")
                if block_id in checked_ids:
                    # A longer correction can add windows within its slot.
                    # Collapse consecutive windows but keep the block's place
                    # among neighbouring body and protected evidence.
                    slot = (block_id,)
                    if not evidence or evidence[-1] != slot:
                        evidence.append(slot)
                else:
                    evidence.append(_unaffected_evidence_fingerprint(
                        chunk, checked=True, baseline_source_ids=source_ids))
            return evidence

        if retained(base_projection, baseline_source_ids) != retained(projection):
            raise PageTextRepairError("page_repair_unaffected_evidence_changed")
    # Retain old evidence windows for every source unit that survived the edit.
    # Compare exact evidence and source identity, independent of version IDs
    # and headings that contribute only to search context.
    expected_old = Counter(
        _evidence_fingerprint(chunk) for chunk in base_projection["chunks"]
        if chunk.get("page_no") not in targets
        or not (chunk.get("source_ref") or {}).get("block_id")
        or chunk["source_ref"]["block_id"] in candidate_blocks
    )
    if _is_v2(approval):
        old_tables = {t["table_id"]: t for t in base_ir.get("tables", [])}
        new_tables = {t["table_id"]: t for t in candidate_ir.get("tables", [])}
        edited_tables = {key for key, table in old_tables.items() if new_tables.get(key) != table}
        expected_old = Counter(
            _evidence_fingerprint(chunk) for chunk in base_projection["chunks"]
            if chunk.get("page_no") not in targets or (
                (chunk.get("source_ref") or {}).get("table_id") not in edited_tables
                and (not (chunk.get("source_ref") or {}).get("block_id")
                     or (chunk["source_ref"]["block_id"] in candidate_blocks
                         and chunk["source_ref"]["block_id"] not in checked_ids))))
        new_chunks = [c for c in projection["chunks"] if c.get("page_no") in targets]
        removed_blocks = {b["block_id"] for b in base_ir["blocks"] if b.get("page_no") in targets} - candidate_blocks.keys()
        if any((c.get("source_ref") or {}).get("block_id") in removed_blocks
               or (c.get("source_ref") or {}).get("table_id") in old_tables.keys() - new_tables.keys()
               for c in new_chunks):
            raise PageTextRepairError("page_repair_superseded_evidence_present")
        for table_id, table in new_tables.items():
            if old_tables.get(table_id) == table:
                continue
            table_chunks = [c for c in new_chunks if (c.get("source_ref") or {}).get("table_id") == table_id]
            if not table_chunks or any(not any(str(note) in c.get("evidence_text", "") for c in table_chunks)
                                       for note in table.get("footnote") or []):
                raise PageTextRepairError("page_repair_structure_evidence_incomplete")
    actual = Counter(_evidence_fingerprint(chunk) for chunk in projection["chunks"])
    if expected_old - actual:
        raise PageTextRepairError("page_repair_previous_evidence_lost")
    fingerprint = _unaffected_evidence_fingerprint if _is_v2(approval) else _evidence_fingerprint
    non_target_old = [fingerprint(chunk) for chunk in base_projection["chunks"] if chunk.get("page_no") not in targets]
    non_target_new = [fingerprint(chunk) for chunk in projection["chunks"] if chunk.get("page_no") not in targets]
    if not _is_v2(approval):
        non_target_old, non_target_new = Counter(non_target_old), Counter(non_target_new)
    if non_target_old != non_target_new:
        raise PageTextRepairError("page_repair_unaffected_evidence_changed")

    for page in approval["pages"]:
        if page["page_no"] in checked_pages:
            blocks = [candidate_blocks[write["block_id"]] for write in page["checked_writes"]]
        elif _is_v2(approval):
            blocks = [_new_v2_block(page, draft, approval["identity"], approval["confirmation_hash"])
                      for draft in page["body_blocks"]]
        else:
            blocks = [_new_block(page, approval["identity"], approval["confirmation_hash"])]
        for expected in blocks:
            _verify_block_evidence(page, projection, expected)


def _verify_block_evidence(page, projection, expected):
    proof = expected["source_ref"][REPAIR_PROVENANCE]
    text = expected["text"]
    intervals = []
    for chunk in projection["chunks"]:
        ref = chunk.get("source_ref") or {}
        if ref.get("block_id") != expected["block_id"]:
            continue
        start, end = ref.get("char_start"), ref.get("char_end")
        if (chunk.get("page_no") != page["page_no"] or ref.get("page_no") != page["page_no"]
                or type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                or chunk.get("evidence_text") != text[start:end] or ref.get(REPAIR_PROVENANCE) != proof
                or ref.get("bbox") != expected["bbox"] or ref.get("locator") != expected["locator"]
                or ("old_block_sha256" in proof and (ref.get("source_item_id") != expected["source_item_id"]
                    or chunk.get("page_order_index") != expected["page_order_index"]))):
            raise PageTextRepairError("page_repair_target_evidence_mismatch")
        intervals.append((start, end))
    if "old_block_sha256" in proof and len(set(intervals)) != len(intervals):
        raise PageTextRepairError("page_repair_target_evidence_mismatch")
    position = 0
    for start, end in sorted(intervals):
        if text[position:start].strip():
            raise PageTextRepairError("page_repair_target_evidence_incomplete")
        position = max(position, end)
    if not intervals or text[position:].strip():
        raise PageTextRepairError("page_repair_target_evidence_incomplete")


def _get_repair(conn, repair_id: str) -> dict | None:
    return fetch_one(conn, "SELECT * FROM document_structure_repairs WHERE repair_id=%s", (repair_id,))


def _require_record(row: dict, approval: dict) -> None:
    identity = approval["identity"]
    if (row.get("repair_kind") != REPAIR_KIND
            or row.get("repair_hash") != approval["confirmation_hash"]
            or row.get("source_document_id") != identity["doc_id"]
            or row.get("source_file_id") != identity["file_id"]
            or row.get("source_file_sha256") != identity["source_sha256"]
            or row.get("base_parse_run_id") != identity["parse_run_id"]
            or row.get("base_document_ir_hash") != identity["ir_hash"]
            or loads_json(row.get("repair_payload_json"), {}) != approval):
        raise PageTextRepairError("page_repair_persisted_approval_mismatch")


def guard_page_text_activation(conn, request: dict, parse_run_id: str, projection: dict, repair: dict) -> None:
    """Runs within canonical activation's document lock, before any pointer change."""
    approval = loads_json(repair.get("repair_payload_json"), {})
    _check_approval(approval)
    _require_record(repair, approval)
    identity = approval["identity"]
    source_document_id = request["source_document_id"]
    if (source_document_id != identity["doc_id"]
            or request.get("source_file_id") != identity["file_id"]
            or request.get("source_file_sha256") != identity["source_sha256"]
            or request.get("expected_old_active_parse_run_id") != identity["parse_run_id"]
            or request.get("expected_old_active_retrieval_projection_id") != identity["projection_id"]
            or request.get("target_parse_run_id") != parse_run_id
            or request.get("target_projection_id") != projection.get("projection_id")):
        raise PageTextRepairError("page_repair_active_pair_changed")
    document = _document(conn, source_document_id)
    _, loaded, old_record = (_baseline(conn, document, identity, v2=True)
                             if _is_v2(approval) else _baseline(conn, document, identity))
    base_ir = loaded["document_ir"]
    candidate = _load_ir(conn, source_document_id, parse_run_id)
    if (candidate.get("raw_artifact_hash") != loaded.get("raw_artifact_hash")
            or candidate.get("table_page_safety") != loaded.get("table_page_safety")
            or candidate.get("table_page_alignment") != loaded.get("table_page_alignment")):
        raise PageTextRepairError("page_repair_structural_artifacts_changed")
    page_pixels = _verify_source_geometry(document, approval)
    old_projection = _load_projection(conn, old_record, base_ir)
    _check_projection_hash(approval, old_projection)
    _verify_active_indices(conn, old_record, old_projection)
    _verify_repaired_evidence(base_ir, old_projection, candidate["document_ir"], projection,
                              approval, loaded.get("raw_ocr_payload"), page_pixels)


def _repair_id(approval: dict) -> str:
    return "dsr_" + approval["confirmation_hash"].removeprefix("sha256:")


def _write_repair(conn, repair_id: str, approval: dict, loaded: dict) -> None:
    identity = approval["identity"]
    execute(
        conn,
        """INSERT INTO document_structure_repairs(
             repair_id,source_document_id,source_file_id,source_file_sha256,base_parse_run_id,
             base_document_ir_hash,raw_artifact_hash,source_item_id,source_blocks_json,candidate_hash,
             repair_kind,repair_payload_json,source_span_receipts_json,repair_hash,created_by,created_at)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'[]',%s,%s,%s,%s,%s,%s,%s)""",
        (repair_id, identity["doc_id"], identity["file_id"], identity["source_sha256"],
         identity["parse_run_id"], identity["ir_hash"], loaded.get("raw_artifact_hash") or "",
         repair_id, canonical_hash([page["candidate_sha256"] for page in approval["pages"]]),
         REPAIR_KIND, dumps_json(approval), dumps_json([page["render"] for page in approval["pages"]]),
         approval["confirmation_hash"], approval["pages"][0]["confirmed_by"], utc_now_iso()),
    )


def _repair_request(conn, repair_id: str) -> dict | None:
    return fetch_one(
        conn,
        """SELECT * FROM document_ingest_requests WHERE structure_repair_id=%s AND operation_kind='structure_repair'
            ORDER BY (request_status='success') DESC,created_at DESC,request_id DESC LIMIT 1""",
        (repair_id,),
    )


def _success_pair(request: dict, approval: dict) -> dict:
    expected = _approval_pair(approval["identity"])
    new_pair = {"parse_run_id": request.get("target_parse_run_id"),
                "projection_id": request.get("target_projection_id")}
    if (request.get("source_document_id") != approval["identity"]["doc_id"]
            or request.get("source_file_id") != approval["identity"]["file_id"]
            or request.get("source_file_sha256") != approval["identity"]["source_sha256"]
            or request.get("expected_old_active_parse_run_id") != expected["parse_run_id"]
            or request.get("expected_old_active_retrieval_projection_id") != expected["projection_id"]
            or not all(new_pair.values())):
        raise PageTextRepairError("page_repair_activation_receipt_changed")
    receipt = requests.load_stage_receipts(request).get(contract.STAGE_ACTIVATED) or {}
    try:
        contract.replay_stage_receipt(
            receipt, stage=contract.STAGE_ACTIVATED, request_id=request["request_id"],
            lease_epoch=request["lease_epoch"], lease_owner_token=request["lease_owner_token"],
            inputs={"expected_old_parse_run_id": expected["parse_run_id"],
                    "expected_old_projection_id": expected["projection_id"],
                    "target_parse_run_id": new_pair["parse_run_id"],
                    "target_projection_id": new_pair["projection_id"]},
            outputs=receipt.get("outputs") or {},
        )
    except (ValueError, KeyError) as exc:
        raise PageTextRepairError("page_repair_activation_receipt_changed") from exc
    return new_pair


def _check_current_source(document: dict, identity: dict) -> None:
    if document["source_file_id"] != identity["file_id"] or document["file_sha256"] != identity["source_sha256"]:
        raise PageTextRepairError("page_repair_source_changed")


def _result(approval: dict, status: str, *, request: dict | None = None, **extra: Any) -> dict:
    return {"status": status, "identity": approval["identity"], "repair_id": _repair_id(approval),
            "request_id": (request or {}).get("request_id"),
            "old_pair": _approval_pair(approval["identity"]), **extra}


def _verify_active_indices(conn, record: dict, projection: dict) -> dict:
    from app.services.canonical_ingest_service import CanonicalIngestError, _verify_three_way_v3

    try:
        return _verify_three_way_v3(
            conn, doc_id=record["source_document_id"], parse_run_id=record["parse_run_id"],
            projection=projection, write_token=str(record["write_token"]), require_active_evidence=True,
        )
    except CanonicalIngestError as exc:
        raise PageTextRepairError("page_repair_active_index_mismatch") from exc


def _readback(conn, doc_id: str, pair: dict) -> tuple[dict, dict, dict]:
    record = _projection_record(conn, doc_id, pair, status="active")
    loaded = _load_ir(conn, doc_id, pair["parse_run_id"])
    projection = _load_projection(conn, record, loaded["document_ir"])
    return loaded, projection, _verify_active_indices(conn, record, projection)


def _verify_locked(conn, document: dict, approval: dict, request: dict) -> dict:
    doc_id = document["doc_id"]
    new_pair = _success_pair(request, approval)
    old_pair = _approval_pair(approval["identity"])
    if _pair(document) == old_pair:
        old, projection, verification = _readback(conn, doc_id, old_pair)
        _check_rollback_readback(approval, old, projection)
        return _result(approval, "already_rolled_back", request=request, new_pair=new_pair,
                       verification=verification)
    if _pair(document) != new_pair:
        raise PageTextRepairError("page_repair_active_pair_changed")
    if not document["is_searchable"] or document["retrieval_tier"] != "canonical":
        raise PageTextRepairError("page_repair_active_index_mismatch")
    page_pixels = _verify_source_geometry(document, approval)
    loaded, projection, verification = _readback(conn, doc_id, new_pair)
    old = _load_ir(conn, doc_id, old_pair["parse_run_id"], expected_hash=approval["identity"]["ir_hash"])
    base_ir = old["document_ir"]
    old_record = _projection_record(conn, doc_id, old_pair, status="superseded")
    old_projection = _load_projection(conn, old_record, base_ir)
    _check_projection_hash(approval, old_projection)
    _verify_repaired_evidence(base_ir, old_projection, loaded["document_ir"], projection,
                              approval, old.get("raw_ocr_payload"), page_pixels)
    return _result(approval, "verified", request=request, new_pair=new_pair, verification=verification)


def verify_document(conn, approval: dict) -> dict:
    _check_approval(approval)
    identity = approval["identity"]
    document = _document(conn, identity["doc_id"])
    _check_current_source(document, identity)
    repair = _get_repair(conn, _repair_id(approval))
    if not repair:
        return _result(approval, "pending")
    _require_record(repair, approval)
    request = _repair_request(conn, repair["repair_id"])
    if not request or request["request_status"] != contract.REQUEST_SUCCESS:
        return _result(approval, "pending", request=request)
    result = _verify_locked(conn, document, approval, request)
    if _pair(_document(conn, identity["doc_id"])) != _pair(document):
        raise PageTextRepairError("page_repair_active_pair_changed")
    return result


def _verify_after_activation(conn, approval: dict, *, success_status: str) -> dict:
    try:
        result = verify_document(conn, approval)
        if result["status"] == "verified":
            result["status"] = success_status
        elif result["status"] == "pending":
            raise PageTextRepairError("page_repair_activation_receipt_changed")
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        # Roll back only through the durable success receipt and exact pair CAS,
        # including when the first process crashed after the activation commit.
        result = rollback_document(conn, approval)
        if result["status"] not in {"rolled_back", "already_rolled_back"}:
            raise PageTextRepairError("page_repair_activation_receipt_changed")
        return {**result, "code": "page_repair_post_activation_check_failed"}


def execute_document(conn, approval: dict) -> dict:
    """Durably submit one immutable approval and drive its canonical request."""
    from app.services.canonical_ingest_service import run_canonical_ingest

    _check_approval(approval)
    identity = approval["identity"]
    repair_id = _repair_id(approval)
    try:
        document = _document(conn, identity["doc_id"], lock=True)
        _check_current_source(document, identity)
        repair = _get_repair(conn, repair_id)
        request = None
        if repair:
            _require_record(repair, approval)
            request = _repair_request(conn, repair_id)
        if request and request["request_status"] == contract.REQUEST_SUCCESS:
            conn.commit()
            return _verify_after_activation(conn, approval, success_status="already_activated")

        _, loaded = _prepare(conn, document, approval)
        if checked_write_count(approval) == 0:
            conn.commit()
            return _result(approval, "no_writes", write_count=0)
        if not repair:
            _write_repair(conn, repair_id, approval, loaded)
        if request and request["request_status"] == contract.REQUEST_RUNNING:
            # On a crash, retire an expired attempt under its lease and start
            # a fresh request. Earlier stages may have pinned immutable IDs.
            lease = requests.claim_request(conn, request_id=request["request_id"])
            if not lease:
                raise PageTextRepairError("page_repair_in_progress")
            requests.finish_request_fenced(
                conn, request_id=request["request_id"], lease_owner_token=lease["lease_owner_token"],
                lease_epoch=lease["lease_epoch"], status=contract.REQUEST_FAILED,
                failure_code="page_repair_interrupted_attempt",
            )
        if not request or request["request_status"] != contract.REQUEST_QUEUED:
            try:
                request = requests.create_ingest_request(
                    conn, doc_id=identity["doc_id"], operation_kind=contract.OPERATION_STRUCTURE_REPAIR,
                    created_by=approval["pages"][0]["confirmed_by"], structure_repair_id=repair_id,
                    expected_active_pair=_approval_pair(identity),
                )
            except requests.IngestRequestConflict as exc:
                raise PageTextRepairError("page_repair_in_progress") from exc
        if (request.get("expected_old_active_parse_run_id") != identity["parse_run_id"]
                or request.get("expected_old_active_retrieval_projection_id") != identity["projection_id"]):
            raise PageTextRepairError("page_repair_active_pair_changed")
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    outcome = run_canonical_ingest(conn, request_id=request["request_id"])
    if outcome["status"] in {"not_claimed", "fenced"}:
        latest = _repair_request(conn, repair_id)
        if not latest or latest["request_status"] != contract.REQUEST_SUCCESS:
            raise PageTextRepairError("page_repair_in_progress")
        return _verify_after_activation(conn, approval, success_status="already_activated")
    if outcome["status"] != "success":
        return _result(approval, outcome["status"], request=request,
                       code=outcome.get("code") or outcome.get("blocked_reason"))
    return _verify_after_activation(conn, approval, success_status="activated")


def _check_rollback_readback(approval, old, projection):
    if _is_v2(approval):
        _check_projection_hash(approval, projection)
        if old["document_ir"]["ir_hash"] != approval["identity"]["ir_hash"]:
            raise PageTextRepairError("page_repair_rollback_target_unavailable")


def rollback_document(conn, approval: dict) -> dict:
    from app.services.canonical_ingest_service import CanonicalIngestError, rollback_active_projection_pair

    _check_approval(approval)
    identity = approval["identity"]
    repair_id = _repair_id(approval)
    try:
        document = _document(conn, identity["doc_id"], lock=True)
        _check_current_source(document, identity)
        repair = _get_repair(conn, repair_id)
        if repair:
            _require_record(repair, approval)
        request = _repair_request(conn, repair_id) if repair else None
        if not request or request["request_status"] != contract.REQUEST_SUCCESS:
            if request and request["request_status"] not in contract.TERMINAL_REQUEST_STATUSES:
                raise PageTextRepairError("page_repair_in_progress")
            conn.commit()
            return _result(approval, "not_activated", request=request)
        new_pair = _success_pair(request, approval)
        old_pair = _approval_pair(identity)
        if _pair(document) == old_pair:
            result = _verify_locked(conn, document, approval, request)
            conn.commit()
            return result
        if _pair(document) != new_pair:
            raise PageTextRepairError("page_repair_active_pair_changed")
        if document.get("current_ingest_request_id"):
            raise PageTextRepairError("page_repair_in_progress")
        _verified_pdf_bytes(_source_path(document), identity["source_sha256"])
        _load_ir(conn, identity["doc_id"], old_pair["parse_run_id"], expected_hash=identity["ir_hash"])
        try:
            rollback_active_projection_pair(
                conn, doc_id=identity["doc_id"], target_parse_run_id=old_pair["parse_run_id"],
                target_projection_id=old_pair["projection_id"],
                expected_current_active_parse_run_id=new_pair["parse_run_id"],
                expected_current_active_projection_id=new_pair["projection_id"],
                actor=approval["pages"][0]["confirmed_by"],
            )
        except CanonicalIngestError as exc:
            raise PageTextRepairError("page_repair_rollback_target_unavailable") from exc
        old, projection, verification = _readback(conn, identity["doc_id"], old_pair)
        _check_rollback_readback(approval, old, projection)
        conn.commit()
        return _result(approval, "rolled_back", request=request, new_pair=new_pair,
                       verification=verification)
    except Exception:
        conn.rollback()
        raise
