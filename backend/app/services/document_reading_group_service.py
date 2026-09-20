"""Exact cross-page reading membership, never a new citation authority.

Only complete, source-verified single-window prose fragments are admitted.
The projection owns membership; neither adjacency nor a model can invent it.
"""
from __future__ import annotations

import copy
import hashlib
from collections import defaultdict
from typing import Any

from app.services.document_distillation_scope import canonical_hash

READING_GROUP_POLICY = "verified-cross-page-reading/v1"
READING_GROUP_MODEL_POLICY = (
    "A Host reading_unit contains continuous source text across verified page fragments. "
    "Its source_spans and each unit's text_location identify the original unit_ref and exact text range. "
    "Read that text continuously, including conditions before a page boundary. Cite the original unit_refs, "
    "never the reading_unit_id; claims spanning fragments need the corresponding original refs. "
    "group_not_fully_read means only the displayed independent fragments were read, not the whole group. "
    "Program verification proves source organization, not human review or clinical correctness."
)


def text_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_reading_groups(projection: dict[str, Any]) -> list[dict[str, Any]]:
    families: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for chunk in projection.get("chunks", []):
        ref = chunk.get("source_ref") or {}
        if ref.get("source_item_id"):
            receipt = ref.get("source_boundary_receipt") or {}
            families[(ref["source_item_id"], str(receipt.get("source_item_parser_text_hash") or ""),
                      str(receipt.get("source_file_sha256") or ""))].append(chunk)
    groups = []
    for (source_item, _, _), chunks in sorted(families.items()):
        first_receipt = (chunks[0].get("source_ref") or {}).get("source_boundary_receipt") or {}
        count = first_receipt.get("fragment_count")
        if type(count) is not int or count < 2 or len(chunks) != count:
            continue
        members, positions, seen = [], [], set()
        valid = True
        for chunk in chunks:
            ref = chunk.get("source_ref") or {}
            receipt = ref.get("source_boundary_receipt") or {}
            index = receipt.get("fragment_index")
            text = chunk.get("evidence_text")
            position = (chunk.get("page_no"), chunk.get("page_order_index"))
            if (
                chunk.get("chunk_kind") != "body" or ref.get("unit_kind") != "block"
                or ref.get("role_hint") not in {"body", "paragraph", "text", "content", None, ""}
                or ref.get("block_kind") not in {"paragraph", "text", "body", "text_segment"}
                or chunk.get("retrieval_tier") != "canonical"
                or chunk.get("window_count") != 1 or chunk.get("window_index") != 1
                or chunk.get("char_start") != 0
                or not isinstance(text, str) or not text or chunk.get("char_end") != len(text)
                or chunk.get("evidence_text_hash") != text_hash(text)
                or receipt.get("parser_text_hash") != text_hash(text)
                or receipt.get("status") != "verified"
                or receipt.get("repair_contract_version") != "source_fragment_repair/v2"
                or receipt.get("repair_kind") not in {"page_continuation", "column_and_page_split"}
                or receipt.get("source_fragment_coverage_status") != "complete"
                or receipt.get("fragment_count") != count
                or type(index) is not int or index in seen or not 1 <= index <= count
                or any(type(value) is not int or value < 0 for value in position)
                or position[0] < 1 or receipt.get("page_no") != position[0]
                or ref.get("page_no") != position[0] or ref.get("page_order_index") != position[1]
                or receipt.get("bbox") != ref.get("bbox")
                or not receipt.get("source_file_sha256") or not receipt.get("source_item_parser_text_hash")
                or any(receipt.get(key) != first_receipt.get(key) for key in (
                    "source_file_sha256", "source_item_parser_text_hash", "repair_kind",
                ))
                or (index != 1 and (receipt.get("source_heading_label") or receipt.get("source_heading_label_kind")))
                or chunk.get("section_path_json") != chunks[0].get("section_path_json")
                or chunk.get("doc_id") != projection.get("source_document_id")
                or chunk.get("parse_run_id") != projection.get("parse_run_id")
                or chunk.get("projection_id") != projection.get("projection_id")
            ):
                valid = False
                break
            seen.add(index)
            positions.append((index, position))
            members.append({
                "chunk_id": chunk["chunk_id"], "source_unit_id": chunk["source_unit_id"],
                "block_id": ref["block_id"], "page_no": position[0],
                "page_order_index": position[1], "locator": chunk["paragraph_id"],
                "chunk_order": chunk["chunk_order"],
                "text_hash": text_hash(text), "text_length": len(text),
                "source_boundary_receipt_hash": canonical_hash(receipt),
            })
        # Input must already follow the canonical physical reading order.
        if (not valid or [i for i, _ in positions] != list(range(1, count + 1))
                or [p for _, p in positions] != sorted(set(p for _, p in positions))
                or len({p[0] for _, p in positions}) < 2
                or len({member["block_id"] for member in members}) != count
                or any(type(c.get("chunk_order")) is not int for c in chunks)
                or [c["chunk_order"] for c in chunks] != list(range(chunks[0]["chunk_order"], chunks[0]["chunk_order"] + count))):
            continue
        offset = 0
        for member in members:
            member["char_start"], member["char_end"] = offset, offset + member.pop("text_length")
            offset = member["char_end"]
        payload = {
            "schema_version": READING_GROUP_POLICY, "citable": False, "complete": True,
            "document_id": projection["source_document_id"], "parse_run_id": projection["parse_run_id"],
            "projection_id": projection["projection_id"], "document_ir_hash": projection["document_ir_hash"],
            "source_file_sha256": first_receipt["source_file_sha256"],
            "source_item_id": source_item, "source_item_parser_text_hash": first_receipt["source_item_parser_text_hash"],
            "recognition_status": "program_verified", "human_review_status": "not_established",
            "members": members, "text_hash": text_hash("".join(chunk["evidence_text"] for chunk in chunks)),
        }
        groups.append({"group_id": canonical_hash(payload), **payload})
    return groups


def validate_reading_groups(projection: dict[str, Any], *, document_ir: dict | None = None) -> None:
    version = (projection.get("chunk_policy") or {}).get("reading_group_policy")
    if version is None:
        if "reading_groups" in projection or any((c.get("source_ref") or {}).get("reading_group_id") for c in projection.get("chunks", [])):
            raise ValueError("reading_group_policy_missing")
        return
    if version != READING_GROUP_POLICY:
        raise ValueError("reading_group_policy_unsupported")
    groups = build_reading_groups(projection)
    if projection.get("reading_groups") != groups:
        raise ValueError("reading_group_membership_mismatch")
    membership = {m["chunk_id"]: g["group_id"] for g in groups for m in g["members"]}
    for chunk in projection.get("chunks", []):
        if (chunk.get("source_ref") or {}).get("reading_group_id") != membership.get(chunk["chunk_id"]):
            raise ValueError("reading_group_member_binding_mismatch")
    if document_ir is not None and groups:
        if (document_ir.get("ir_hash") != projection.get("document_ir_hash")
                or document_ir.get("source_id") != projection.get("source_document_id")
                or document_ir.get("parse_run_id") != projection.get("parse_run_id")):
            raise ValueError("reading_group_ir_identity_mismatch")
        blocks = {b["block_id"]: b for b in document_ir.get("blocks", [])}
        for chunk in projection["chunks"]:
            if chunk["chunk_id"] not in membership:
                continue
            ref = chunk["source_ref"]
            block = blocks.get(ref["block_id"])
            if (not block or block.get("text") != chunk["evidence_text"]
                    or ref["source_boundary_receipt"]["source_file_sha256"] != document_ir.get("source_file_sha256")
                    or any(ref.get(key) != block.get(key) for key in (
                        "source_item_id", "page_no", "page_order_index", "block_kind", "role_hint", "bbox", "source_boundary_receipt",
                    ))):
                raise ValueError("reading_group_ir_replay_mismatch")


def joined_model_units(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Display each group's text once; every original ref retains its exact span.

    ``reading_group`` and ``reading_group_chunk_id`` are Host-owned inputs.
    A partial workset keeps independent text and explicitly reports the gap.
    """
    result = copy.deepcopy(units)
    by_chunk = {}
    for original, visible in zip(units, result):
        chunk_id = visible.pop("reading_group_chunk_id", None)
        visible.pop("reading_group", None)
        if chunk_id:
            if chunk_id in by_chunk:
                raise ValueError("reading_group_duplicate_member")
            by_chunk[chunk_id] = (original, visible)
    emitted = set()
    for original, visible in zip(units, result):
        group = original.get("reading_group")
        if group is None:
            continue
        group_id = group.get("group_id")
        from app.services.document_source_continuation_service import VERSION as CONTINUATION_VERSION
        if (group.get("schema_version") not in {READING_GROUP_POLICY, CONTINUATION_VERSION} or group.get("citable") is not False
                or group.get("complete") is not True
                or group_id != canonical_hash({k: v for k, v in group.items() if k != "group_id"})):
            raise ValueError("reading_group_binding_invalid")
        members = group.get("members") or []
        if not members or original.get("reading_group_chunk_id") not in {m["chunk_id"] for m in members}:
            raise ValueError("reading_group_binding_invalid")
        if any(m["chunk_id"] not in by_chunk for m in members):
            visible["reading_status"] = "group_not_fully_read"
            continue
        if group_id in emitted:
            continue
        emitted.add(group_id)
        text, spans = "", []
        for member in members:
            authority, target = by_chunk[member["chunk_id"]]
            value = authority.get("text")
            if (authority.get("reading_group") != group or not isinstance(value, str)
                    or text_hash(value) != member["text_hash"]
                    or authority.get("page_no") != member["page_no"]
                    or authority.get("locator") != member["locator"]
                    or member["char_start"] != len(text)
                    or member["char_end"] != len(text) + len(value)):
                raise ValueError("reading_group_source_span_invalid")
            text += value
            span = {"unit_ref": authority["unit_ref"], "page_no": member["page_no"], "locator": member["locator"],
                    "char_start": member["char_start"], "char_end": member["char_end"]}
            spans.append(span)
            target.pop("text")
            target.pop("reading_status", None)
            target["text_location"] = {"reading_unit_id": group_id, "char_start": member["char_start"], "char_end": member["char_end"]}
        if text_hash(text) != group["text_hash"]:
            raise ValueError("reading_group_text_invalid")
        by_chunk[members[0]["chunk_id"]][1]["reading_unit"] = {
            "reading_unit_id": group_id, "citable": False, "complete": True, "text": text,
            "recognition_status": group["recognition_status"], "human_review_status": group["human_review_status"],
            "source_spans": spans,
        }
    return result
