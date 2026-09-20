"""Exact read-time membership derived from immutable IR and projection windows.

This is not persisted projection membership and is never a citation authority.
No adjacency, fuzzy text match, model decision or parent context supplies a
member. The caller must load the hash-verified artifacts under the exact ACL.
"""
from collections import defaultdict

from app.services.document_distillation_scope import canonical_hash
from app.services.document_reading_group_service import text_hash

VERSION = "verified-cross-page-reading/v2"


def build_source_continuations(projection: dict, document_ir: dict) -> list[dict]:
    if (document_ir.get("ir_hash") != projection.get("document_ir_hash")
            or document_ir.get("source_id") != projection.get("source_document_id")
            or document_ir.get("parse_run_id") != projection.get("parse_run_id")
            or not projection.get("projection_hash") or not document_ir.get("source_file_sha256")):
        raise ValueError("source_continuation_identity_invalid")
    families, chunks_by_block = defaultdict(list), defaultdict(list)
    for block in document_ir.get("blocks", []):
        receipt = block.get("source_boundary_receipt") or {}
        key = (block.get("source_item_id"), receipt.get("source_item_parser_text_hash"),
               receipt.get("source_file_sha256"))
        if all(key) and receipt.get("repair_kind") in {"page_continuation", "column_and_page_split"}:
            families[key].append(block)
    for chunk in projection.get("chunks", []):
        ref = chunk.get("source_ref") or {}
        if ref.get("unit_kind") == "block":
            chunks_by_block[ref.get("block_id")].append(chunk)
    groups = []
    for key, blocks in families.items():
        try:
            group = _build_family(projection, document_ir, key, blocks, chunks_by_block)
        except (KeyError, TypeError, ValueError):
            # Unsupported or incomplete source organization stays independent.
            # Never manufacture membership to satisfy a requested page range.
            continue
        groups.append(group)
    return groups


def _require(value):
    if not value:
        raise ValueError("source_continuation_unproven")


def _build_family(projection, ir, key, blocks, chunks_by_block):
    first = blocks[0]["source_boundary_receipt"]
    count = first.get("fragment_count")
    _require(type(count) is int and count >= 2 and len(blocks) == count)
    blocks = sorted(blocks, key=lambda b: b["source_boundary_receipt"]["fragment_index"])
    _require([b["source_boundary_receipt"]["fragment_index"] for b in blocks] == list(range(1, count + 1)))
    _require(len({b["block_id"] for b in blocks}) == count)
    positions = [(b.get("page_no"), b.get("page_order_index")) for b in blocks]
    _require(all(type(p) is int and p > 0 and type(o) is int and o >= 0 for p, o in positions))
    _require(positions == sorted(set(positions)) and len({p for p, _ in positions}) > 1)
    members, selected, whole = [], [], ""
    for index, block in enumerate(blocks, 1):
        receipt, text = block["source_boundary_receipt"], block.get("text")
        is_heading = block.get("block_kind") == "section_heading" and block.get("role_hint") == "heading"
        _require((is_heading and index == 1) or (block.get("block_kind") in {"paragraph", "text", "body", "text_segment"}
            and block.get("role_hint") in {"body", "paragraph", "text", "content", None, ""}))
        _require(isinstance(text, str) and bool(text) and receipt.get("parser_text_hash") == text_hash(text))
        _require(receipt.get("status") == "verified" and receipt.get("repair_contract_version") == "source_fragment_repair/v2"
            and receipt.get("source_fragment_coverage_status") == "complete" and receipt.get("fragment_count") == count
            and receipt.get("fragment_index") == index and receipt.get("page_no") == block["page_no"]
            and receipt.get("bbox") == block.get("bbox") and receipt.get("source_file_sha256") == ir["source_file_sha256"]
            and receipt.get("repair_kind") == first.get("repair_kind"))
        _require(index == 1 or not (receipt.get("source_heading_label") or receipt.get("source_heading_label_kind")))
        chunks = sorted(chunks_by_block[block["block_id"]], key=lambda c: c["window_index"])
        _require(bool(chunks) and [c["window_index"] for c in chunks] == list(range(1, len(chunks) + 1)))
        offset = 0
        for chunk in chunks:
            ref = chunk["source_ref"]
            start, end = ref.get("char_start"), ref.get("char_end")
            value = chunk.get("evidence_text")
            _require(type(start) is int and type(end) is int and start == offset and start < end <= len(text))
            _require(value == text[start:end] and chunk.get("evidence_text_hash") == text_hash(value))
            _require(chunk.get("char_start") == start and chunk.get("char_end") == end
                and chunk.get("window_count") == len(chunks) and ref.get("window_count") == len(chunks)
                and ref.get("window_index") == chunk["window_index"]
                and chunk.get("chunk_kind") == ("heading" if is_heading else "body")
                and chunk.get("retrieval_tier") == "canonical"
                and chunk.get("doc_id") == projection["source_document_id"]
                and chunk.get("parse_run_id") == projection["parse_run_id"]
                and chunk.get("projection_id") == projection["projection_id"]
                and chunk.get("page_no") == block["page_no"] and chunk.get("page_order_index") == block["page_order_index"]
                and type(chunk.get("chunk_order")) is int and chunk["chunk_order"] >= 0)
            _require(all(ref.get(k) == block.get(k) for k in (
                "source_item_id", "block_kind", "role_hint", "page_no", "page_order_index", "bbox", "source_boundary_receipt")))
            _require(ref.get("source_unit_id") == chunk.get("source_unit_id") and bool(chunk.get("source_unit_id")))
            _require(chunk["paragraph_id"] == f"block:{block['block_id']}:window:{chunk['window_index']}")
            members.append({"chunk_id": chunk["chunk_id"], "source_unit_id": chunk["source_unit_id"],
                "block_id": block["block_id"], "page_no": block["page_no"], "page_order_index": block["page_order_index"],
                "locator": chunk["paragraph_id"], "chunk_order": chunk["chunk_order"],
                "source_type": "heading" if is_heading else "paragraph",
                "source_ref_hash": canonical_hash(ref), "source_boundary_receipt_hash": canonical_hash(receipt),
                "text_hash": text_hash(value), "char_start": len(whole), "char_end": len(whole) + len(value)})
            whole += value
            offset = end
            selected.append(chunk)
        _require(offset == len(text))
    ids = {c["chunk_id"] for c in selected}
    orders = [c["chunk_order"] for c in selected]
    _require(len(ids) == len(selected) and orders == sorted(set(orders)))
    # An inserted table may interrupt page order, but is not a prose member.
    # Another heading/prose item in the gap remains an unsupported organization.
    _require(all(c["chunk_id"] in ids or c.get("chunk_kind") in {"table_caption", "table_row", "table_footnote"}
        for c in projection["chunks"] if orders[0] <= c["chunk_order"] <= orders[-1]))
    payload = {"schema_version": VERSION, "membership_authority": "immutable_document_ir_and_projection_windows",
        "citable": False, "complete": True, "document_id": projection["source_document_id"],
        "parse_run_id": projection["parse_run_id"], "projection_id": projection["projection_id"],
        "projection_hash": projection["projection_hash"], "document_ir_hash": ir["ir_hash"],
        "source_file_sha256": key[2], "source_item_id": key[0], "source_item_parser_text_hash": key[1],
        "recognition_status": "program_verified", "human_review_status": "not_established",
        "members": members, "text_hash": text_hash(whole)}
    return {"group_id": canonical_hash(payload), **payload}


def complete_continuation_pages(units: list[dict]) -> list[set[int]]:
    """Count only whole, already delivered and source-bound v2 groups."""
    by_id = {u.get("chunk_id"): u for u in units}
    if len(by_id) != len(units):
        return []
    result, seen = [], set()
    for unit in units:
        group = unit.get("reading_group") or {}
        group_id = group.get("group_id")
        if group.get("schema_version") != VERSION or group_id in seen:
            continue
        seen.add(group_id)
        if (not group.get("members") or group.get("complete") is not True or group.get("citable") is not False
                or group_id != canonical_hash({k: v for k, v in group.items() if k != "group_id"})):
            continue
        delivered, text = [], ""
        for member in group["members"]:
            current = by_id.get(member["chunk_id"]) or {}
            value = current.get("text")
            if (current.get("reading_group") != group or not isinstance(value, str)
                    or current.get("doc_id") != group["document_id"] or current.get("parse_run_id") != group["parse_run_id"]
                    or current.get("projection_id") != group["projection_id"]
                    or current.get("source_unit_id") != member["source_unit_id"]
                    or current.get("page_no") != member["page_no"] or current.get("paragraph_id") != member["locator"]
                    or text_hash(value) != member["text_hash"] or member["char_start"] != len(text)
                    or member["char_end"] != len(text) + len(value)):
                break
            delivered.append(member["page_no"])
            text += value
        else:
            if text_hash(text) == group["text_hash"]:
                result.append(set(delivered))
    return result
