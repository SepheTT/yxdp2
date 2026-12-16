"""Exact, versioned text edits. This module never reads storage or a database."""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.document_distillation_scope import canonical_hash, sha256_uri

BBOX_SPACE = "page_image_normalized_1000/v1"
CONFIRMATION_SCHEMA = "text-supplement-confirmation/v1"
MANIFEST_KEY = "text_supplement_operations"
STATES = {
    "pending": "待确认",
    "confirmed": "已确认，未应用",
    "applying": "正在生效",
    "active": "已生效",
    "failed": "没有生效",
    "needs_reanchor": "需要重新选位置",
    "superseded": "已被后来的版本替代",
    "rejected": "已拒绝",
}
LIMITS = {
    "schema_version": "text-supplement-limits/v1",
    "max_operation_codepoints": {"soft": 80, "hard": 256},
    "max_effective_operations_per_document": {"soft": 6, "hard": 20},
    "max_operation_bbox_ratio": {"soft": 0.03, "hard": 0.10},
    "max_page_bbox_union_ratio": {"hard": 0.20},
}
MARGIN_ROLES = {"header", "footer", "page_number", "page_header", "page_footer"}
TEXT_KINDS = {
    "section_heading",
    "title",
    "text_segment",
    "paragraph",
    "heading",
    "text",
    "body",
    "code",
    "list",
    "list_item",
}


class SupplementError(ValueError):
    def __init__(self, code: str, status: int = 422, **detail: Any):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, {"code": code, **detail}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ActivePair(StrictModel):
    parse_run_id: str
    projection_id: str


class BaseIdentity(StrictModel):
    file_id: str
    source_file_sha256: str
    base_parse_run_id: str
    base_projection_id: str
    base_document_ir_hash: str
    raw_artifact_hash: str


class TextRange(StrictModel):
    unit_id: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    expected_text: str
    text_hash: str
    block_hash: str


class Region(StrictModel):
    bbox: list[float | int] = Field(min_length=4, max_length=4)
    range_index: int | None = None


class Anchor(StrictModel):
    relation: str
    anchor_unit_id: str
    anchor_hash: str
    next_unit_id: str | None = None
    next_unit_hash: str | None = None
    prev_unit_id: str | None = None
    prev_unit_hash: str | None = None
    context_hash: str | None = None
    offset: int | None = Field(default=None, ge=0)
    sequence: int = Field(default=0, ge=0)


class DraftInput(StrictModel):
    base: BaseIdentity
    page_no: int = Field(ge=1)
    operation_kind: str
    text: str
    anchor: Anchor | None = None
    ranges: list[TextRange] = Field(default_factory=list, max_length=2)
    comparison_regions: list[Region] = Field(default_factory=list, max_length=2)
    bbox_space: str = BBOX_SPACE
    small_scope_ack: bool = False
    draft_source_note: str = Field(default="", max_length=500)
    supersedes_draft_id: str | None = None
    import_key: str | None = Field(default=None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_bbox(cls, value):
        if isinstance(value, dict) and "bbox" in value:
            value = dict(value)
            bbox = value.pop("bbox")
            if value.get("comparison_regions"):
                raise ValueError("supplement_comparison_region_ambiguous")
            value["comparison_regions"] = [] if bbox is None else [{"bbox": bbox}]
        return value


def empty_counts() -> dict[str, int]:
    return dict.fromkeys(STATES, 0)


def block_hash(block: dict) -> str:
    # Hash the actual frozen block, including its source and exact whitespace.
    return canonical_hash(block)


def page_image_bbox(item: dict, page_image: dict | None) -> tuple[list | None, str | None]:
    box = item.get("bbox")
    if (
        not isinstance(box, list)
        or len(box) != 4
        or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in box)
        or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)
    ):
        return None, None
    if item.get("bbox_space") == BBOX_SPACE or item.get("source_to_page_image_transform") == "identity":
        return box, "identity"
    if item.get("bbox_space") != "mineru_normalized_1000" or not page_image:
        return None, None
    spec = page_image.get("render_spec") or {}
    rect, scale = spec.get("page_rect"), spec.get("scale")
    rotation = page_image.get("pdf_rotation")
    if (
        not rect
        or len(rect) != 4
        or not scale
        or rotation not in (0, 90, 180, 270)
        or abs((rect[2] - rect[0]) * scale - page_image.get("width_px", 0)) > 1
        or abs((rect[3] - rect[1]) * scale - page_image.get("height_px", 0)) > 1
    ):
        return None, None
    # Source-bound MinerU normalized boxes use the original page at rotation 0.
    # Nonzero PDF /Rotate additionally needs an explicit source-frame size.
    if rotation and item.get("source_page_size") != spec.get("unrotated_page_size"):
        return None, None
    if rotation and not item.get("source_page_size"):
        return None, None
    points = [(box[x], box[y]) for x, y in ((0, 1), (2, 1), (0, 3), (2, 3))]
    for _ in range(rotation // 90):
        points = [(1000 - y, x) for x, y in points]
    return [
        min(x for x, y in points),
        min(y for x, y in points),
        max(x for x, y in points),
        max(y for x, y in points),
    ], ("identity" if not rotation else f"rotate_{rotation}")


def _visual_block_owner(block: dict, structures: list[dict]) -> dict | None:
    if block.get("block_kind") not in {"figure", "image", "table"}:
        return None
    return next((s for s in structures if (
        block["block_id"] == s.get("source_block_id")
        or block["block_id"] in (s.get("source_block_ids") or [])
        or (block.get("source_item_id") and block["source_item_id"] == s.get("source_item_id"))
    )), None)


def units_for_page(ir: dict, page_no: int, *, page_image: dict | None = None) -> list[dict]:
    if page_image and (
        not ir.get("source_file_sha256")
        or str(ir["source_file_sha256"]).removeprefix("sha256:")
        != str(page_image.get("source_file_sha256") or "").removeprefix("sha256:")
    ):
        page_image = None
    result = []
    for key, id_key, kind in (
        ("blocks", "block_id", None),
        ("tables", "table_id", "table"),
        ("figures", "figure_id", "figure"),
    ):
        for item in ir.get(key) or []:
            item_pages = item.get("page_numbers") if key != "blocks" else None
            if page_no not in [int(p) for p in (item_pages or [item.get("page_no") or 0])]:
                continue
            k = kind or str(item.get("block_kind") or "paragraph")
            # Figure blocks are represented by first-class figures.
            if key == "blocks" and k in {"figure", "image", "table"}:
                structures = [*(ir.get("tables") or []), *(ir.get("figures") or [])]
                if _visual_block_owner(item, structures) is not None:
                    continue
                k = "table" if k == "table" else "figure"
            table_caption_ids = {str(c) for t in ir.get("tables") or [] for c in t.get("caption_block_ids") or []}
            table_caption = (
                k == "table_caption"
                or item.get("role_hint") == "table_caption"
                or str(item[id_key]) in table_caption_ids
            )
            editable = (
                not table_caption and key == "blocks" and k in TEXT_KINDS and item.get("role_hint") not in MARGIN_ROLES
            )
            anchor_allowed = item.get("role_hint") not in MARGIN_ROLES and (
                key != "blocks" or bool(str(item.get("text") or "").strip()) or k in {"figure", "table"}
            )
            text = str(item.get("text") or "")
            bbox, transform = page_image_bbox(item, page_image)
            known = bbox is not None
            page_orders = item.get("page_order_index_by_page") or {}
            page_order = page_orders.get(page_no, page_orders.get(str(page_no)))
            if page_order is None:
                page_order = item.get("page_order_index")
            if page_order is None:
                page_order = item.get("order_index") or 0
            result.append(
                {
                    "unit_id": str(item[id_key]),
                    "block_id": item[id_key] if key == "blocks" else None,
                    "kind": k,
                    "origin": "ir",
                    "text": text,
                    "text_hash": sha256_uri(text),
                    "block_hash": block_hash(item),
                    "bbox": bbox,
                    "source_bbox": item.get("bbox"),
                    "source_bbox_space": item.get("bbox_space"),
                    "coordinate_status": "verified" if known else "unknown",
                    "edit_rejection_reason": (
                        "表格标题和表格内容请用表格修复" if table_caption or k == "table" else None
                    ),
                    "source_to_page_image_transform": transform,
                    "page_order_index": int(page_order),
                    "body_order_index": None,
                    "editable": editable,
                    "anchor_allowed": anchor_allowed,
                }
            )
    result.sort(key=lambda x: (x["page_order_index"], x["unit_id"]))
    body_index = 0
    for unit in result:
        if unit["anchor_allowed"]:
            unit["body_order_index"] = body_index
            body_index += 1
    return result


def bbox_union_area(boxes: list[list[float]]) -> float:
    """Sweep exact rectangles; overlap is counted once."""
    xs = sorted({b[0] for b in boxes} | {b[2] for b in boxes})
    area = 0.0
    for left, right in zip(xs, xs[1:]):
        intervals = sorted((b[1], b[3]) for b in boxes if b[0] < right and b[2] > left)
        end, height = -1.0, 0.0
        for low, high in intervals:
            height += max(0, high - max(low, end))
            end = max(end, high)
        area += (right - left) * height
    return area / 1_000_000


def validate_regions(payload: dict, *, required: bool) -> None:
    regions = payload.get("comparison_regions") or []
    expected = (
        2
        if len(payload.get("ranges") or []) == 2 or (payload.get("operation_kind") == "revert" and len(regions) == 2)
        else 1
    )
    if len(regions) > expected or (required and len(regions) != expected):
        raise SupplementError("supplement_comparison_region_required")
    if payload.get("bbox_space") != BBOX_SPACE:
        raise SupplementError("supplement_bbox_space_invalid")
    for i, region in enumerate(regions):
        b = region.get("bbox")
        if (
            not isinstance(b, list)
            or len(b) != 4
            or any(
                isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or v < 0 or v > 1000
                for v in b
            )
            or b[0] >= b[2]
            or b[1] >= b[3]
        ):
            raise SupplementError("supplement_bbox_invalid")
        if expected == 2 and region.get("range_index") != i:
            raise SupplementError("supplement_region_range_mismatch")


def normalize_comparison_regions(payload: dict) -> None:
    """Quantize once at ingress to MinerU's whole normalized-coordinate grid."""
    validate_regions(payload, required=False)
    for region in payload.get("comparison_regions") or []:
        x0, y0, x1, y1 = region["bbox"]
        # Outward rounding preserves even a sub-grid selection as a valid box.
        region["bbox"] = [float(math.floor(x0)), float(math.floor(y0)),
                          float(math.ceil(x1)), float(math.ceil(y1))]


def source_bbox_from_page_image(box: list, image: dict) -> list[float]:
    """Inverse of page_image_bbox, using the confirmed PDF render transform."""
    rotation = image.get("pdf_rotation")
    spec = image.get("render_spec") or {}
    if rotation not in (0, 90, 180, 270) or not spec.get("unrotated_page_size"):
        raise SupplementError("supplement_page_transform_unavailable", 409)
    points = [(box[x], box[y]) for x, y in ((0, 1), (2, 1), (0, 3), (2, 3))]
    for _ in range(rotation // 90):
        points = [(y, 1000 - x) for x, y in points]
    return [float(min(x for x, y in points)), float(min(y for x, y in points)),
            float(max(x for x, y in points)), float(max(y for x, y in points))]


def validate_operation(ir: dict, payload: dict, *, confirm: bool = False, inverse: bool = False) -> dict:
    """Validate positions against the full reading sequence, never visual proximity."""
    kind, text = payload.get("operation_kind"), payload.get("text")
    if inverse:
        if kind != "revert" or not payload.get("inverse"):
            raise SupplementError("supplement_inverse_invalid")
        validate_regions(payload, required=confirm)
        return payload
    if kind not in {"insert_missing_lines", "correct_text", "restore_heading"} or not isinstance(text, str) or not text:
        raise SupplementError("supplement_text_required")
    validate_regions(payload, required=confirm)
    units = units_for_page(ir, payload["page_no"])
    body = [u for u in units if u["anchor_allowed"]]
    by_id = {u["unit_id"]: u for u in units}
    if not body:
        raise SupplementError("supplement_page_without_body", next_action="replace_file")
    ranges = payload.get("ranges") or []
    if ranges:
        if payload.get("anchor") or (kind == "correct_text" and len(ranges) != 1):
            raise SupplementError("supplement_range_invalid")
        for r in ranges:
            u = by_id.get(r["unit_id"])
            if u and (u["kind"] in {"table", "table_caption"} or u.get("edit_rejection_reason")):
                raise SupplementError("supplement_table_repair_required", message="表格标题和表格内容请用表格修复")
            if not u or not u["editable"] or u["text_hash"] != r["text_hash"] or u["block_hash"] != r["block_hash"]:
                raise SupplementError("supplement_anchor_changed", 409)
            if (
                not 0 <= r["start"] < r["end"] <= len(u["text"])
                or u["text"][r["start"] : r["end"]] != r["expected_text"]
            ):
                raise SupplementError("supplement_range_invalid")
        if kind == "insert_missing_lines":
            raise SupplementError("supplement_range_invalid")
        if len(ranges) == 2:
            a, b = [by_id[r["unit_id"]] for r in ranges]
            if (
                kind != "restore_heading"
                or abs(b["body_order_index"] - a["body_order_index"]) != 1
                or any(r["start"] != 0 and r["end"] != len(u["text"]) for r, u in zip(ranges, (a, b)))
            ):
                raise SupplementError("supplement_heading_not_adjacent")
    else:
        a = payload.get("anchor") or {}
        u = by_id.get(a.get("anchor_unit_id"))
        if not u or not u["anchor_allowed"] or a.get("anchor_hash") != u["block_hash"]:
            raise SupplementError("supplement_anchor_changed", 409)
        index = body.index(u)
        offset = a.get("offset")
        if offset is not None:
            if (
                kind != "insert_missing_lines"
                or not u["editable"]
                or not 0 <= offset <= len(u["text"])
                or a.get("relation") != "inside"
                or a.get("next_unit_id")
            ):
                raise SupplementError("supplement_anchor_invalid")
            if a.get("context_hash") != inside_context_hash(u["text"], offset):
                raise SupplementError("supplement_inside_context_changed", 409)
        elif a.get("relation") == "before":
            prev = body[index - 1] if index else None
            if (
                a.get("next_unit_id")
                or a.get("next_unit_hash")
                or a.get("prev_unit_id") != (prev["unit_id"] if prev else None)
                or a.get("prev_unit_hash") != (prev["block_hash"] if prev else None)
            ):
                raise SupplementError("supplement_gap_not_canonical")
        elif a.get("relation") == "after":
            nxt = body[index + 1] if index + 1 < len(body) else None
            if a.get("next_unit_id") != (nxt["unit_id"] if nxt else None) or a.get("next_unit_hash") != (
                nxt["block_hash"] if nxt else None
            ):
                raise SupplementError("supplement_gap_not_canonical")
        else:
            raise SupplementError("supplement_anchor_invalid")
        if kind == "correct_text":
            raise SupplementError("supplement_range_required")
    return payload


def validate_batch(ir: dict, operations: list[dict], *, confirm: bool = True) -> list[dict]:
    occupied: dict[str, list[tuple[int, int]]] = {}
    gaps: dict[tuple, list[int]] = {}
    gap_relations = {}
    inserts = []
    for p in operations:
        validate_operation(ir, p, confirm=confirm, inverse=p.get("operation_kind") == "revert")
        for r in p.get("ranges") or []:
            previous = occupied.setdefault(r["unit_id"], [])
            if any(r["start"] < e and r["end"] > s for s, e in previous):
                raise SupplementError("supplement_ranges_overlap")
            previous.append((r["start"], r["end"]))
        a = p.get("anchor")
        if a:
            if a["relation"] == "before":
                key = (p["page_no"], "gap", a.get("prev_unit_id"), a["anchor_unit_id"])
            elif a["relation"] == "after":
                key = (p["page_no"], "gap", a["anchor_unit_id"], a.get("next_unit_id"))
            else:
                key = (p["page_no"], "inside", a["anchor_unit_id"], a.get("offset"))
            if key in gaps and gap_relations[key] != a["relation"]:
                raise SupplementError("supplement_gap_not_canonical")
            gap_relations[key] = a["relation"]
            gaps.setdefault(key, []).append(a.get("sequence", 0))
            if a.get("offset") is not None:
                inserts.append((a["anchor_unit_id"], a["offset"]))
    for inverse in (p for p in operations if p.get("operation_kind") == "revert"):
        frozen = inverse["inverse"]
        touched = {b["block_id"] for b in frozen.get("after_blocks") or []}
        if frozen.get("mode") == "segments":
            touched.update(
                b["block_id"]
                for b in ir.get("blocks") or []
                if any(
                    s.get("operation_id") == inverse["reverts_operation_id"]
                    for s in b.get("text_supplement_segments") or []
                )
            )
        for other in operations:
            if other is inverse or other.get("operation_kind") == "revert":
                continue
            targets = {r["unit_id"] for r in other.get("ranges") or []}
            if other.get("anchor"):
                targets.add(other["anchor"]["anchor_unit_id"])
                if other["anchor"].get("next_unit_id"):
                    targets.add(other["anchor"]["next_unit_id"])
            if touched.intersection(targets):
                raise SupplementError("supplement_inverse_conflict", 409, dependencies=[other.get("operation_id")])
    if any(sorted(v) != list(range(len(v))) for v in gaps.values()):
        raise SupplementError("supplement_sequence_not_contiguous")
    if any(s < offset < e for unit_id, offset in inserts for s, e in occupied.get(unit_id, [])):
        raise SupplementError("supplement_insert_overlaps_replacement")
    return operations


def effective_operations(ir: dict) -> list[dict]:
    """Manifest membership follows actual live ranges, including partial replacements."""
    live = {}
    texts = {}
    for block in ir.get("blocks") or []:
        offset = 0
        for segment in block.get("text_supplement_segments") or []:
            end = offset + len(segment["text"])
            if segment.get("operation_id"):
                live.setdefault(segment["operation_id"], []).append(
                    {"block_id": block["block_id"], "start": offset, "end": end}
                )
                texts.setdefault(segment["operation_id"], []).append(segment["text"])
            offset = end
    return [
        {**op, "effective_ranges": live[op["operation_id"]], "effective_text": "".join(texts[op["operation_id"]])}
        for op in ir.get(MANIFEST_KEY) or []
        if op["operation_id"] in live and op.get("operation_kind") != "revert"
    ]


def effective_inverse_operations(ir: dict) -> list[dict]:
    live = {
        s.get("revert_operation_id") for b in ir.get("blocks") or [] for s in b.get("text_supplement_segments") or []
    }
    markers = ir.get("text_supplement_inverse_markers") or {}
    active_ids = {p["operation_id"] for p in effective_operations(ir)}
    return [
        p
        for p in ir.get(MANIFEST_KEY) or []
        if p.get("operation_kind") == "revert"
        and (
            p["operation_id"] in live
            or (
                (p.get("inverse") or {}).get("mode") == "segments"
                and not p["inverse"]["restore_segments"]
                and markers.get(p["reverts_operation_id"]) == p["operation_id"]
                and p["reverts_operation_id"] not in active_ids
            )
        )
    ]


def changed_codepoints(payload: dict) -> int:
    old = "".join(r["expected_text"] for r in payload.get("ranges") or [])
    new = payload.get("text") or ""
    if payload.get("operation_kind") == "correct_text":
        start = 0
        while start < min(len(old), len(new)) and old[start] == new[start]:
            start += 1
        old, new = old[start:], new[start:]
        end = 0
        while end < min(len(old), len(new)) and old[-end - 1] == new[-end - 1]:
            end += 1
        if end:
            old, new = old[:-end], new[:-end]
        # Bounded Levenshtein: unchanged interior text is not a changed character.
        # Only the exact count through the hard limit matters for admission.
        limit = LIMITS["max_operation_codepoints"]["hard"]
        if abs(len(old) - len(new)) > limit:
            return limit + 1
        previous = {j: j for j in range(min(len(new), limit) + 1)}
        for i, char in enumerate(old, 1):
            current = {0: i} if i <= limit else {}
            for j in range(max(1, i - limit), min(len(new), i + limit) + 1):
                current[j] = min(
                    previous.get(j, limit + 1) + 1,
                    current.get(j - 1, limit + 1) + 1,
                    previous.get(j - 1, limit + 1) + (char != new[j - 1]),
                )
            if min(current.values(), default=limit + 1) > limit:
                return limit + 1
            previous = current
        return min(previous.get(len(new), limit + 1), limit + 1)
    return max(len(old), len(new))


def narrow_correction(payload: dict) -> dict:
    if payload.get("operation_kind") != "correct_text" or len(payload.get("ranges") or []) != 1:
        return payload
    result = copy.deepcopy(payload)
    r = result["ranges"][0]
    old, new = r["expected_text"], result["text"]
    if old == new:
        raise SupplementError("supplement_text_unchanged")
    start, end = 0, 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    while end < min(len(old) - start, len(new) - start) and old[-end - 1] == new[-end - 1]:
        end += 1
    # Keep one adjoining character for a pure insertion/deletion: the existing
    # correction contract requires nonempty old and new text.
    if start + end == len(old) or start + end == len(new):
        if start:
            start -= 1
        elif end:
            end -= 1
    r.update(start=r["start"] + start, end=r["end"] - end, expected_text=old[start : len(old) - end if end else None])
    result["text"] = new[start : len(new) - end if end else None]
    return result


def check_limits(combined: list[dict]) -> list[dict]:
    warnings = []

    def check(dimension: str, actual: float, owner: dict | None = None):
        rule = LIMITS[dimension]
        if actual > rule["hard"]:
            raise SupplementError(
                "text_supplement_limit_exceeded",
                dimension=dimension,
                actual=actual,
                limit=rule["hard"],
                next_action="replace_file",
            )
        if "soft" in rule and actual > rule["soft"]:
            warnings.append({"dimension": dimension, "actual": actual, "limit": rule["soft"]})
            if owner is not None and not owner.get("small_scope_ack"):
                raise SupplementError("text_supplement_small_scope_ack_required", **warnings[-1])

    check("max_effective_operations_per_document", len(combined))
    pages: dict[int, list] = {}
    for p in combined:
        check(
            "max_operation_codepoints",
            changed_codepoints(p),
            p,
        )
        boxes = [r["bbox"] for r in p.get("comparison_regions") or []]
        check("max_operation_bbox_ratio", bbox_union_area(boxes), p)
        pages.setdefault(p["page_no"], []).extend(boxes)
    for boxes in pages.values():
        check("max_page_bbox_union_ratio", bbox_union_area(boxes))
    return warnings


def inside_context_hash(text: str, offset: int) -> str:
    return sha256_uri(text[max(0, offset - 12) : offset] + "\0" + text[offset : offset + 12])


def check_draft_hard_limits(payload: dict) -> None:
    if payload.get("operation_kind") == "revert":
        return
    values = {
        "max_operation_codepoints": changed_codepoints(payload),
        "max_operation_bbox_ratio": bbox_union_area([r["bbox"] for r in payload.get("comparison_regions") or []]),
    }
    for dimension, actual in values.items():
        if actual > LIMITS[dimension]["hard"]:
            raise SupplementError(
                "text_supplement_limit_exceeded",
                dimension=dimension,
                actual=actual,
                limit=LIMITS[dimension]["hard"],
                next_action="replace_file",
            )


def require_segment_inverse(ir: dict, operation_id: str, inverse: dict) -> None:
    found, dependencies = [], set()
    for block in ir.get("blocks") or []:
        segments = block.get("text_supplement_segments") or []
        indices = [i for i, seg in enumerate(segments) if seg.get("operation_id") == operation_id]
        if not indices:
            continue
        found.extend(segments[i]["text"] for i in indices)
        dependencies.update(
            seg.get("operation_id")
            for seg in segments[min(indices) : max(indices) + 1]
            if seg.get("operation_id") != operation_id
        )
    if "".join(found) != inverse["expected_text"] or dependencies:
        raise SupplementError("supplement_inverse_conflict", 409, dependencies=sorted(d for d in dependencies if d))


def inverse_block_hash(block: dict) -> str:
    return canonical_hash({k: v for k, v in block.items() if k not in {"page_order_index", "order_index"}})


def _initial_segments(block: dict) -> list[dict]:
    if "text_supplement_segments" in block:
        return copy.deepcopy(block["text_supplement_segments"])
    return [{"text": str(block.get("text") or ""), "origin": "original", "source_block": copy.deepcopy(block)}]


def _slice_segments(segments: list[dict], start: int, end: int) -> list[dict]:
    result, cursor = [], 0
    for s in segments:
        length = len(s["text"])
        left, right = max(0, start - cursor), min(length, end - cursor)
        if right > left:
            result.append(
                {**copy.deepcopy(s), "text": s["text"][left:right], "source_start": s.get("source_start", 0) + left}
            )
        cursor += length
    return result


def _set_segments(block: dict, segments: list[dict]) -> None:
    block["text_supplement_segments"] = segments
    block["text"] = "".join(s["text"] for s in segments)
    block["text_hash"] = sha256_uri(block["text"])
    block["block_hash"] = canonical_hash({"text": block["text"], "segments": segments})


def apply_operations(base_ir: dict, operations: list[dict], *, pdf_geometry: dict | None = None) -> dict:
    """Apply against one frozen base, right-to-left so codepoint ranges never drift."""
    validate_batch(base_ir, operations)
    ir = copy.deepcopy(base_ir)
    blocks = {b["block_id"]: b for b in ir.get("blocks") or []}
    # Use the document parser's existing prose kind (MinerU emits text_segment).
    # Inventing "paragraph" here would expose an otherwise ordinary body unit.
    body_kind = next((b["block_kind"] for b in blocks.values()
                      if b.get("block_kind") in {"text_segment", "paragraph", "body", "text"}
                      and b.get("role_hint") not in MARGIN_ROLES), "paragraph")
    edits: dict[str, list] = {}
    inserted = []
    manifest = copy.deepcopy(ir.get(MANIFEST_KEY) or [])
    for p in operations:
        op_id = p["operation_id"]
        if p["operation_kind"] == "revert":
            inverse = p["inverse"]
            if inverse.get("mode") == "segments":
                require_segment_inverse(ir, p["reverts_operation_id"], inverse)
                found = []
                for b in blocks.values():
                    for segment in b.get("text_supplement_segments") or []:
                        if segment.get("operation_id") == p["reverts_operation_id"]:
                            found.append(segment["text"])
                if "".join(found) != inverse["expected_text"]:
                    raise SupplementError("supplement_inverse_conflict", 409)
                restored = False
                for b in blocks.values():
                    new_segments = []
                    changed = False
                    for segment in _initial_segments(b):
                        if segment.get("operation_id") == p["reverts_operation_id"]:
                            changed = True
                            if not restored:
                                new_segments.extend(
                                    [
                                        {**copy.deepcopy(s), "revert_operation_id": op_id}
                                        for s in inverse["restore_segments"]
                                    ]
                                )
                                restored = True
                        else:
                            new_segments.append(segment)
                    if changed:
                        _set_segments(b, new_segments)
                manifest.append(copy.deepcopy(p))
                continue
            for expected in inverse["after_blocks"]:
                current = blocks.get(expected["block_id"])
                if not current or inverse_block_hash(current) != inverse_block_hash(expected):
                    raise SupplementError(
                        "supplement_inverse_conflict",
                        409,
                        dependencies=[
                            s.get("operation_id") for s in (current or {}).get("text_supplement_segments") or []
                        ],
                    )
            positions = [float(blocks[b["block_id"]].get("page_order_index") or 0) for b in inverse["after_blocks"]]
            start_position = min(positions, default=0)
            for b in inverse["after_blocks"]:
                del blocks[b["block_id"]]
            for restore_index, b in enumerate(
                sorted(inverse["before_blocks"], key=lambda x: x.get("page_order_index", 0))
            ):
                restored_block = copy.deepcopy(b)
                restored_block["page_order_index"] = start_position + restore_index / (
                    len(inverse["before_blocks"]) + 1
                )
                _set_segments(
                    restored_block, [{**s, "revert_operation_id": op_id} for s in _initial_segments(restored_block)]
                )
                blocks[b["block_id"]] = restored_block
            manifest.append(copy.deepcopy(p))
            continue
        receipt = p.get("confirmation_receipt")
        if not receipt or receipt.get("schema_version") != CONFIRMATION_SCHEMA:
            raise SupplementError("supplement_confirmation_required", 409)
        segment = {
            "text": p["text"],
            "origin": "confirmed_text",
            "operation_id": op_id,
            "receipt_hash": receipt.get("receipt_hash") or canonical_hash(receipt),
        }
        ranges, a = p.get("ranges") or [], p.get("anchor")
        if ranges:
            first = ranges[0]
            b = blocks[first["unit_id"]]
            # Heading replacement is a structural split, preserving A prefix and B suffix.
            if p["operation_kind"] == "restore_heading":
                ordered_ranges = sorted(
                    ranges,
                    key=lambda r: next(
                        u["body_order_index"]
                        for u in units_for_page(base_ir, p["page_no"])
                        if u["unit_id"] == r["unit_id"]
                    ),
                )
                first, last = ordered_ranges[0], ordered_ranges[-1]
                edits.setdefault(first["unit_id"], []).append(
                    (first["start"], first["end"], [{**segment, "_heading": True}], 0)
                )
                if len(ranges) == 2:
                    edits.setdefault(last["unit_id"], []).append((last["start"], last["end"], [], 0))
            else:
                edits.setdefault(first["unit_id"], []).append((first["start"], first["end"], [segment], 0))
        elif a.get("offset") is not None:
            edits.setdefault(a["anchor_unit_id"], []).append(
                (
                    a["offset"],
                    a["offset"],
                    [{**segment, **({"_new_unit": True} if re.match(r"^\s*【[^】]+】", p["text"]) else {})}],
                    a.get("sequence", 0),
                )
            )
        else:
            unit = next(u for u in units_for_page(base_ir, p["page_no"]) if u["unit_id"] == a["anchor_unit_id"])
            b = {
                "block_id": "dblock_" + canonical_hash([p["page_no"], a, p["comparison_regions"], p["text"]])[7:31],
                "page_no": p["page_no"],
                "block_kind": "section_heading" if p["operation_kind"] == "restore_heading" else body_kind,
                "role_hint": "body",
                "bbox": p.get("source_bbox", p["comparison_regions"][0]["bbox"]),
                "bbox_space": "mineru_normalized_1000",
                **({"source_page_size": p["source_page_size"]} if p.get("source_page_size") else {}),
                "source_ref": {"source_type": "confirmed_document_text"},
                "order_index": unit["page_order_index"],
            }
            _set_segments(b, [segment])
            inserted.append(
                (
                    a["anchor_unit_id"],
                    -100000 + a["sequence"] if a["relation"] == "before" else 100000 + a["sequence"],
                    b,
                )
            )
        manifest.append(copy.deepcopy(p))
    for unit_id, replacements in edits.items():
        b = blocks[unit_id]
        segments = _initial_segments(b)
        for start, end, new, sequence in sorted(replacements, key=lambda e: (e[0], e[1], e[3]), reverse=True):
            total = sum(len(s["text"]) for s in segments)
            segments = _slice_segments(segments, 0, start) + new + _slice_segments(segments, end, total)
        if any(s.get("_heading") or s.get("_new_unit") for s in segments):
            groups = []
            for s in segments:
                if s.get("_heading") or s.get("_new_unit"):
                    heading_segment = {k: v for k, v in s.items() if k not in {"_heading", "_new_unit"}}
                    groups.append(
                        ("heading" if s.get("_heading") else "paragraph_start", [heading_segment], s["operation_id"])
                    )
                elif groups and groups[-1][0] == "paragraph":
                    groups[-1][1].append(s)
                else:
                    groups.append(("paragraph", [s], None))
            prefix = groups.pop(0) if groups and groups[0][0] == "paragraph" else ("paragraph", [], None)
            _set_segments(b, prefix[1])
            last_heading = None
            for i, (kind, group, owner) in enumerate(groups):
                if owner:
                    last_heading = owner
                new_block = copy.deepcopy(b)
                new_block.update(
                    block_id="dblock_" + canonical_hash([unit_id, i, "".join(s["text"] for s in group)])[7:31],
                    block_kind="section_heading" if kind == "heading" else body_kind,
                    role_hint="body",
                    text_supplement_created_by_operation=last_heading,
                )
                _set_segments(new_block, group)
                inserted.append((unit_id, i + 1, new_block))
        else:
            _set_segments(b, segments)
    # Order actual objects before assigning integer positions. Restored blocks can
    # replace a title that had consumed both old block IDs; they must not be lost.
    pages = {int(b.get("page_no") or 0) for b in blocks.values()}
    pages.update(
        int(p)
        for key in ("tables", "figures")
        for item in ir.get(key) or []
        for p in item.get("page_numbers") or [item.get("page_no") or 0]
    )
    pages.update(p["page_no"] for p in operations)
    structures = [*(ir.get("tables") or []), *(ir.get("figures") or [])]
    visual_block_owners = {
        bid: owner for bid, block in blocks.items()
        if (owner := _visual_block_owner(block, structures)) is not None
    }
    for page in sorted(pages):
        entries = []
        seen = set()
        for u in units_for_page(base_ir, page):
            if u["unit_id"] in blocks:
                b = blocks[u["unit_id"]]
                if b.get("text") or u["kind"] in {"table", "figure"}:
                    entries.append(((float(b.get("page_order_index") or 0), 0), b))
                    seen.add(u["unit_id"])
            elif u["kind"] in {"table", "figure"} and not u.get("block_id"):
                key, id_key = ("tables", "table_id") if u["kind"] == "table" else ("figures", "figure_id")
                entries.append(((u["page_order_index"], 0), next(b for b in ir[key] if b[id_key] == u["unit_id"])))
            for anchor, order, new_block in inserted:
                if anchor == u["unit_id"] and int(new_block["page_no"]) == page:
                    entries.append(((u["page_order_index"], order), new_block))
                    seen.add(new_block["block_id"])
        for b in blocks.values():
            if (int(b.get("page_no") or 0) == page and b["block_id"] not in seen
                    and b["block_id"] not in visual_block_owners and b.get("text")):
                entries.append(((float(b.get("page_order_index") or 0), 0), b))
        for index, (_, b) in enumerate(sorted(entries, key=lambda item: item[0])):
            b["page_order_index"] = index
            if "page_order_index_by_page" in b:
                b["page_order_index_by_page"] = {
                    **{str(k): v for k, v in b["page_order_index_by_page"].items()},
                    str(page): index,
                }
            if "block_id" in b:
                # Blocks use document reading order; tables have their own
                # ordinal sequence (used to prove continuation adjacency).
                # Only page_order_index is shared by text and visual units.
                b["order_index"] = page * 100000 + index
                blocks[b["block_id"]] = b
    # A visual source block and its first-class object occupy one position.
    # Keep the source block for provenance, without inserting a second gap
    # between the object and its caption during page-order normalization.
    for bid, owner in visual_block_owners.items():
        block = blocks[bid]
        page_orders = owner.get("page_order_index_by_page") or {}
        block["page_order_index"] = page_orders.get(
            str(block["page_no"]), page_orders.get(block["page_no"], owner.get("page_order_index")))
    ir["blocks"] = sorted(
        (b for b in blocks.values() if b.get("text") or b.get("block_kind") in {"figure", "image", "table"}),
        key=lambda b: (int(b.get("page_no") or 0), b.get("page_order_index", 0)),
    )
    ir[MANIFEST_KEY] = manifest
    ir["text_supplement_inverse_markers"] = {
        **(ir.get("text_supplement_inverse_markers") or {}),
        **{p["reverts_operation_id"]: p["operation_id"] for p in operations if p["operation_kind"] == "revert"},
    }

    for b in ir["blocks"]:
        if b.get("text_supplement_segments"):
            from app.services.document_mineru_ir_service import source_bound_quality_issues

            b["body_quality_issues"] = source_bound_quality_issues(
                parser_text=b["text"], page_no=b["page_no"], bbox=b.get("bbox"),
                source_file_sha256=ir.get("source_file_sha256") or "",
                page_geometry=(pdf_geometry or {}).get(b["page_no"], {"words": []}),
            )
        bind_segmented_source(b, ir.get("source_file_sha256") or "")
    # Inverse snapshots are exact frozen blocks; no inferred OCR reconstruction.
    base_blocks = {b["block_id"]: b for b in base_ir.get("blocks") or []}
    for op in manifest[-len(operations) :]:
        if op["operation_kind"] == "revert":
            continue
        touched_ids = {
            b["block_id"]
            for b in ir["blocks"]
            if any(s.get("operation_id") == op["operation_id"] for s in b.get("text_supplement_segments") or [])
        }
        touched_ids.update(r["unit_id"] for r in op.get("ranges") or [])
        touched_ids.update(
            b["block_id"] for b in ir["blocks"] if b.get("text_supplement_created_by_operation") == op["operation_id"]
        )
        structural_split = any(
            b.get("text_supplement_created_by_operation") == op["operation_id"] for b in ir["blocks"]
        )
        if structural_split and (op.get("anchor") or {}).get("anchor_unit_id") in base_blocks:
            touched_ids.add(op["anchor"]["anchor_unit_id"])
        if op["operation_kind"] != "restore_heading" and not structural_split:
            first_range = (op.get("ranges") or [None])[0]
            restore = []
            if first_range:
                restore = _slice_segments(
                    _initial_segments(base_blocks[first_range["unit_id"]]), first_range["start"], first_range["end"]
                )
            op["inverse"] = {"mode": "segments", "expected_text": op["text"], "restore_segments": restore}
            continue
        op["inverse"] = {
            "before_blocks": [copy.deepcopy(base_blocks[k]) for k in touched_ids if k in base_blocks],
            "after_blocks": [copy.deepcopy(b) for b in ir["blocks"] if b["block_id"] in touched_ids],
        }
    live_operations = effective_operations(ir)
    check_limits(live_operations)
    if len(live_operations) > LIMITS["max_effective_operations_per_document"]["soft"] and any(
        p.get("operation_kind") != "revert" and not p.get("small_scope_ack") for p in operations
    ):
        raise SupplementError(
            "text_supplement_small_scope_ack_required",
            dimension="max_effective_operations_per_document",
            actual=len(live_operations),
            limit=LIMITS["max_effective_operations_per_document"]["soft"],
        )
    return ir


def evidence_segment(segment: dict) -> dict:
    """Internal IR proof only. Never attach this to retrieval or runtime evidence."""
    result = {k: copy.deepcopy(segment[k]) for k in ("text", "origin", "source_start") if k in segment}
    if segment.get("origin") == "confirmed_text":
        receipt = segment.get("confirmation_receipt") or {}
        result["receipt_hash"] = segment.get("receipt_hash") or receipt.get("receipt_hash") or canonical_hash(receipt)
        result["repair_ref"] = canonical_hash(segment.get("operation_id"))
    else:
        source = segment.get("source_block") or {}
        boundary = source.get("source_boundary_receipt") or {}
        result["source_block"] = {
            "block_id": source.get("block_id"),
            "text_hash": source.get("text_hash") or sha256_uri(str(source.get("text") or "")),
            "source_boundary_status": source.get("source_boundary_status"),
            "source_boundary_receipt": {"quality_issues": copy.deepcopy(boundary.get("quality_issues") or [])},
        }
    return result


def evidence_boundary(receipt: dict) -> dict:
    """Normalize the internal IR receipt for comparison with its segment proof."""
    if receipt.get("contract_version") != "text-supplement-source/v1":
        return copy.deepcopy(receipt)
    result = {
        k: copy.deepcopy(receipt[k])
        for k in ("contract_version", "source_file_sha256", "page_no", "bbox", "text_hash", "quality_issues")
        if k in receipt
    }
    result["segments"] = [
        (
            evidence_segment(s)
            if "confirmation_receipt" in s or "operation_id" in s
            else {
                k: copy.deepcopy(s[k])
                for k in ("text", "origin", "source_start", "receipt_hash", "repair_ref", "source_block")
                if k in s
            }
        )
        for s in receipt.get("segments") or []
    ]
    # Always re-allowlist original blocks, including legacy nested snapshots.
    for public, private in zip(result["segments"], receipt.get("segments") or []):
        if private.get("origin") == "original":
            public.update(evidence_segment(private))
    return result


def bind_segmented_source(block: dict, source_file_sha256: str) -> None:
    """Host provenance of mixed text; never masquerades as a new OCR receipt."""
    segments = block.get("text_supplement_segments")
    if segments is None:
        return
    block["source_ref"] = {"source_type": "confirmed_document_text"}
    block["source_boundary_status"] = "confirmed_text"
    block["source_boundary_reason"] = ""
    block["source_boundary_receipt"] = {
        "contract_version": "text-supplement-source/v1",
        "source_file_sha256": source_file_sha256,
        "page_no": block["page_no"],
        "bbox": block.get("bbox"),
        "text_hash": sha256_uri(block["text"]),
        "quality_issues": copy.deepcopy(block.get("body_quality_issues") or []),
        "segments": [evidence_segment(s) for s in segments],
    }


def validate_segmented_source(block: dict, ir: dict) -> None:
    segments = block.get("text_supplement_segments")
    proof = block.get("source_boundary_receipt") or {}
    if not segments or proof.get("contract_version") != "text-supplement-source/v1":
        raise SupplementError("supplement_source_boundary_missing", 409)
    expected = copy.deepcopy(block)
    bind_segmented_source(expected, ir.get("source_file_sha256") or "")
    if (
        expected["source_boundary_receipt"] != evidence_boundary(proof)
        or "".join(s["text"] for s in segments) != block["text"]
    ):
        raise SupplementError("supplement_source_boundary_invalid", 409)
    operations = {p["operation_id"]: p for p in ir.get(MANIFEST_KEY) or []}
    for s in segments:
        start = s.get("source_start", 0)
        if s["origin"] == "original":
            source = s.get("source_block") or {}
            if not source.get("source_ref") or source.get("text", "")[start : start + len(s["text"])] != s["text"]:
                raise SupplementError("supplement_original_source_invalid", 409)
        elif s["origin"] == "confirmed_text":
            op = operations.get(s.get("operation_id"))
            receipt = (op or {}).get("confirmation_receipt") or {}
            if (
                not op
                or op["text"][start : start + len(s["text"])] != s["text"]
                or (
                    s.get("confirmation_receipt") != receipt
                    if "confirmation_receipt" in s
                    else s.get("receipt_hash") != receipt.get("receipt_hash")
                )
                or receipt.get("schema_version") != CONFIRMATION_SCHEMA
                or receipt.get("receipt_hash")
                != canonical_hash({k: v for k, v in receipt.items() if k != "receipt_hash"})
            ):
                raise SupplementError("supplement_confirmation_source_invalid", 409)
        else:
            raise SupplementError("supplement_source_origin_invalid", 409)


def confirmed_text_on_excluded_pages(ir: dict, excluded: set[int]) -> list[dict]:
    """Derive source blocks containing only independently confirmed text."""
    from app.services.document_mineru_ir_service import _valid_normalized_bbox

    operations = {op["operation_id"]: op for op in ir.get(MANIFEST_KEY) or []}
    confirmed = []
    for block in ir.get("blocks") or []:
        segments = block.get("text_supplement_segments") or []
        if block.get("page_no") not in excluded or not segments:
            continue
        if not any(segment.get("origin") == "confirmed_text" for segment in segments):
            continue
        validate_segmented_source(block, ir)
        for index, segment in enumerate(segments):
            if segment.get("origin") != "confirmed_text":
                continue
            operation = operations[segment["operation_id"]]
            bbox = _valid_normalized_bbox(operation.get("source_bbox"))
            if not bbox or not segment["text"].strip() or operation.get("page_no") != block["page_no"]:
                continue
            source = {
                "block_id": "dblock_" + canonical_hash([block["block_id"], index, "ocr_confirmed_text"])[7:31],
                "block_kind": "text_segment",
                "role_hint": "body",
                "page_no": block["page_no"],
                "page_order_index": block["page_order_index"],
                "order_index": block["order_index"],
                "bbox": bbox,
                "bbox_space": "mineru_normalized_1000",
                "ocr_confirmed_text": True,
            }
            _set_segments(source, [copy.deepcopy(segment)])
            bind_segmented_source(source, ir.get("source_file_sha256") or "")
            confirmed.append(source)
    return confirmed


def retrieval_source_boundary(block: dict) -> dict | None:
    """The same position/text receipt for every source-bound body block.

    Parser item identity and confirmation authority are internal IR concerns.
    Retrieval carries the ordinary source-bound admission shape; the server
    replays its position against the immutable IR before delivering evidence.
    This does not claim a fresh OCR run or replace the internal source proof.
    """
    proof = block.get("source_boundary_receipt")
    if not isinstance(proof, dict):
        return None
    # Projection construction and replay pass live IR receipts here, including segmented IR proofs.
    if proof.get("contract_version") not in {"mineru_source_bound/v1", "text-supplement-source/v1"}:
        return copy.deepcopy(proof)
    from app.services.document_mineru_ir_service import _valid_normalized_bbox

    issues = set(proof.get("quality_issues") or [])
    for segment in block.get("text_supplement_segments") or []:
        if segment.get("origin") == "original":
            source = segment.get("source_block") or {}
            issues.update((retrieval_source_boundary(source) or {}).get("quality_issues") or [])
            if source.get("source_boundary_status") == "unresolved":
                # Keep the native OCR limitation in the ordinary issue list;
                # no segment/provenance marker crosses the delivery boundary.
                issues.add(source.get("source_boundary_reason")
                           or (source.get("source_boundary_receipt") or {}).get("reason")
                           or "source_boundary_unresolved")
    return {
        "contract_version": "mineru_source_bound/v1",
        "status": "ocr_accepted",
        "reason": "mineru_source_bound",
        "page_no": block.get("page_no"),
        "bbox": _valid_normalized_bbox(block.get("bbox")),
        "bbox_space": "mineru_normalized_1000",
        "source_file_sha256": proof.get("source_file_sha256"),
        "parser_text_hash": sha256_uri(str(block.get("text") or "")),
        "verifier_engine": None,
        "source_fragment_coverage_status": "complete",
        "quality_issues": sorted(issues),
    }
