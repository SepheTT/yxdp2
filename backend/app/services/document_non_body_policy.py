"""New non-body policy. The historical v1 parser matcher remains untouched."""
from __future__ import annotations

import re
from typing import Any

from app.services.document_parser_self_description import (
    PARSER_SELF_DESCRIPTION_REASON,
    _PLACEHOLDER,
    is_parser_self_description,
)
from app.services.document_distillation_scope import sha256_uri

NON_BODY_POLICY = "parser_self_description_exclusion/v2"
_SCAN_AD = re.compile(r"CS 扫描全能王\^\{TM\}3亿人都在用的扫描App")
_FOOTER_URL = re.compile(r"https?://\S+")


def _box(unit: dict[str, Any]) -> tuple[float, ...] | None:
    box = unit.get("bbox")
    if (unit.get("bbox_space") != "mineru_normalized_1000"
            or not isinstance(box, (list, tuple)) or len(box) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box)):
        return None
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
        return None
    return tuple(box)


def _intersects(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _independent_footer_region(block, document_ir, *, placeholder: bool) -> bool:
    """Require a complete independent source item and a disjoint footer region.

    The ambiguous empty region is additionally anchored to an existing footer
    URL alongside it. Mere margin coordinates, repetition or a matching string
    are insufficient. Unknown geometry on the same page defeats the proof.
    """
    box = _box(block)
    ref = block.get("source_ref") or {}
    receipt = block.get("source_boundary_receipt") or {}
    if (not box or box[0] < 800 or box[1] < 940 or box[3] - box[1] > 45
            or ref.get("source_type") != "mineru_document_block"
            or not block.get("source_item_id")
            or ref.get("fragment_count") != 1
            or ref.get("source_fragment_coverage_status") != "complete"
            or ref.get("source_item_bbox") != block.get("bbox")
            or receipt.get("bbox") != block.get("bbox")
            or receipt.get("parser_text_hash") != sha256_uri(str(block.get("text") or ""))
            or receipt.get("status") != "ocr_accepted"):
        return False
    if placeholder and (box[2] - box[0] > 35 or box[3] - box[1] > 25):
        return False
    companion = False
    for other in document_ir.get("blocks") or []:
        if other is block or other.get("block_id") == block.get("block_id") or other.get("page_no") != block.get("page_no"):
            continue
        other_box = _box(other)
        if not other_box or _intersects(box, other_box):
            return False
        if other.get("role_hint") in {"header", "footer", "page_number"}:
            if (other.get("role_hint") == "footer" and _FOOTER_URL.fullmatch(str(other.get("text") or "").strip())
                    and 0 <= box[0] - other_box[2] <= 10
                    and other_box[1] < box[3] and box[1] < other_box[3]):
                companion = True
        elif other_box[3] > box[1]:
            return False
    for key in ("tables", "figures"):
        for other in document_ir.get(key) or []:
            if block.get("page_no") not in (other.get("page_numbers") or [other.get("page_no")]):
                continue
            other_box = _box(other)
            if not other_box or _intersects(box, other_box):
                return False
    return companion if placeholder else True


def non_body_hits(document_ir: dict[str, Any], *, skip_roles: frozenset[str], skip_kinds: frozenset[str]) -> dict[str, dict]:
    hits = {}
    for block in document_ir.get("blocks") or []:
        ref = block.get("source_ref") or {}
        source = ref.get("source_type")
        role = str(block.get("role_hint") or block.get("source_role") or "").lower()
        kind = str(block.get("block_kind") or "").lower()
        if (source not in {"mineru_document_block", "structured_page_text_fallback"}
                or role in skip_roles or kind in skip_kinds
                or role in {"caption", "table", "table_cell", "figure_caption", "table_caption", "table_footnote", "footnote"}
                or kind in {"caption", "table", "table_cell", "figure_caption", "table_caption", "table_footnote", "footnote"}
                or block.get("retrieval_exclusion_reason")):
            continue
        text = str(block.get("text") or "")
        reason = None
        if _PLACEHOLDER.fullmatch(text.strip()):
            # Never fall through to v1's ambiguous placeholder matcher.
            if (_independent_footer_region(block, document_ir, placeholder=True)
                    and role in {"body", "text", "paragraph"}):
                reason = "independent_parser_placeholder_region"
        elif is_parser_self_description(text):
            reason = "parser_self_description_template"
        elif (_SCAN_AD.fullmatch(text.strip()) and role in {"body", "text", "paragraph"}
                and _independent_footer_region(block, document_ir, placeholder=False)):
            reason = "independent_scan_advertisement"
        if reason and block.get("block_id"):
            hits[block["block_id"]] = {
                "rule_id": NON_BODY_POLICY,
                "rule_version": NON_BODY_POLICY,
                "match_reason": reason,
                "block_id": block["block_id"],
                "source_item_id": block.get("source_item_id"),
                "page_no": block.get("page_no"),
                "bbox": block.get("bbox"),
                "bbox_space": block.get("bbox_space"),
                "source_text_hash": sha256_uri(text),
                "locator": block.get("locator"),
                "reason": PARSER_SELF_DESCRIPTION_REASON,
            }
    return hits
