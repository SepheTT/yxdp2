"""Derive reviewed page edits while preserving immutable source objects."""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from app.services.document_distillation_scope import canonical_hash
from app.services.document_page_repair_checked_slots import PageAlignment, compact, literal_offsets
from app.services.document_page_repair_review import (
    ReviewError, check_page_review, contains, literal, overlaps, regions_overlap, union,
)
from app.services.document_page_repair_structure import apply_structure, note_literal, structure_box, table_cell_parts
from app.services.text_supplement_contract import (
    MARGIN_ROLES, effective_operations, page_image_bbox,
)


def supplement_dependencies(ir):
    ids = set()
    for op in effective_operations(ir):
        anchor = op.get("anchor") or {}
        ids.update(anchor.get(key) for key in ("anchor_unit_id", "prev_unit_id", "next_unit_id"))
        ids.update(row.get("unit_id") for row in op.get("ranges", []))
        ids.update(row.get("block_id") for row in op["effective_ranges"])
        inverse = op.get("inverse") or {}
        for key in ("before_blocks", "after_blocks"):
            ids.update(row.get("block_id") for row in inverse.get(key, []))
    return ids - {None}


def _object_id(item):
    return item.get("block_id") or item.get("table_id") or item.get("figure_id")


def _table_literals(table, ir, page_no, rows, marker_regions=()):
    visible, own = defaultdict(str), {}
    caption = []
    for region_id, row in sorted(rows, key=lambda item: item[1]["order"]):
        if region_id in marker_regions and row.get("cell_marker_at") and not row.get("table_cell_parts"):
            # apply_structure already verified the positioned marker and changed
            # only that marker. The crop can contain a fragment of its cell.
            continue
        parts = table_cell_parts(row)
        if not parts:
            caption.append(row["text"])
        for slot, part in parts.items():
            visible[slot] += literal(part["text"])
    printed_caption = literal("".join(caption))
    if printed_caption and printed_caption != literal("".join(table.get("caption") or [])):
        return None
    table_id = table["table_id"]
    own_data, others = set(), set()
    same_page = {t["table_id"] for t in ir.get("tables", [])
                 if page_no in (t.get("page_numbers") or [t.get("page_no")])}
    for cell in ir.get("table_cells", []):
        if cell.get("table_id") in same_page and cell.get("page_no", page_no) == page_no:
            literal_cell = literal(cell.get("text") or "")
            if cell["table_id"] != table_id:
                others.add(literal_cell)
            elif literal_cell:
                slot = (cell.get("row_index"), cell.get("column_index"))
                if slot in own:
                    return None
                own[slot] = literal_cell
                if cell.get("is_header") is False:
                    own_data.add(literal_cell)
    if any(own.get(slot) != text for slot, text in visible.items()):
        return None
    return visible, own, own_data - others


def _ordered_table_box(table, ir, page, coverage, regions):
    """Resolve a coordinate-less table by its active reading slot and its own cell text."""
    table_id, page_no = table["table_id"], page["page_no"]
    by_page = table.get("page_order_index_by_page") or {}
    slot = by_page.get(str(page_no), by_page.get(page_no))
    if slot is None and table.get("page_no") == page_no:
        slot = table.get("page_order_index")
    rows = [(i, row) for i, row in coverage.items() if row["target_id"] == table_id and row["kind"] == "table"]
    if type(slot) is not int or not rows or len({row.get("association") for _, row in rows}) != 1:
        return None
    first, last = min(r["order"] for _, r in rows), max(r["order"] for _, r in rows)
    if any(not ((b["page_order_index"] < slot and coverage[b["region_ids"][-1]]["order"] < first)
                or (b["page_order_index"] > slot and coverage[b["region_ids"][0]]["order"] > last))
           for b in page["body_blocks"]):
        return None
    words = _table_literals(table, ir, page_no, rows)
    if words is None:
        return None
    visible, own, unique = words
    if visible != own or len({value for value in unique if len(value) >= 2}) < 2:
        return None
    return union([regions[i]["bbox"] for i, _ in rows])


def _check_old_body(page, body, coverage, regions):
    by_id = {}
    for decision in page.get("replace_old_blocks", []):
        if not isinstance(decision, dict) or not isinstance(decision.get("block_id"), str):
            raise ReviewError("page_repair_old_block_review_invalid")
        identifier = decision["block_id"]
        if identifier in by_id:
            raise ReviewError("page_repair_old_block_review_invalid")
        by_id[identifier] = decision
    new_text = [literal(block["text"]) for block in page["body_blocks"]]
    used_matches = defaultdict(list)
    for block in body:
        text = literal(block.get("text") or "")
        decision = by_id.pop(block["block_id"], None)
        if not decision:
            if not text:
                continue
            matches = []
            for index, value in enumerate(new_text):
                offset = value.find(text)
                while offset >= 0:
                    end = offset + len(text)
                    if not any(offset < previous_end and start < end for start, previous_end in used_matches[index]):
                        matches.append((index, offset, end))
                    offset = value.find(text, offset + 1)
            if len(matches) == 1:
                index, start, end = matches[0]
                used_matches[index].append((start, end))
                continue
            raise ReviewError("page_repair_old_block_review_required")
        if decision.get("block_sha256") != canonical_hash(block):
            raise ReviewError("page_repair_old_block_changed")
        ids = decision.get("region_ids")
        reason = decision.get("reason")
        change = decision.get("disposition")
        if (not isinstance(ids, list) or not ids
                or any(not isinstance(i, str) or i not in regions for i in ids)
                or len(set(ids)) != len(ids) or not isinstance(reason, str) or not reason.strip()
                or change not in {"preserved", "moved", "ocr_error_confirmed", "image_margin_confirmed"}):
            raise ReviewError("page_repair_old_block_review_invalid")
        represented = "".join(literal(coverage[i]["text"]) for i in ids)
        if ((change in {"preserved", "moved"} and not (text and text in represented))
                or (change == "image_margin_confirmed"
                    and any(coverage[i]["kind"] not in {"decoration", "header", "footer"} for i in ids))):
            raise ReviewError("page_repair_old_block_review_invalid")
    if by_id:
        raise ReviewError("page_repair_old_block_review_invalid")


def _protected_blocks(blocks, dependencies, *, checked):
    return [block for block in blocks if (
        block["block_id"] in dependencies or (checked and len(set(block.get("page_numbers") or [])) > 1)
        # The parser can emit a superscript-led note as ordinary text.
        or (checked and re.match(r"^\s*\^\{[A-Za-z0-9*†‡]+\}", block.get("text") or ""))
        or block.get("role_hint") in MARGIN_ROLES
        or any(seg.get("operation_id") or seg.get("revert_operation_id")
               for seg in block.get("text_supplement_segments") or []))]


def _source_items(raw_ocr, page_no):
    return [item for raw_page in (raw_ocr or {}).get("pages", [])
            if raw_page.get("page_idx") == page_no - 1 for item in raw_page.get("items", [])]


def freeze_checked_slice(ir, page, raw_ocr=None):
    """Resolve and bind every old slot and only the edits this page can apply."""
    coverage = {row["region_id"]: row for row in page["coverage"]}
    regions = {row["region_id"]: row for row in page["image_layout"]["regions"]}
    page["checked_slots_sha256"], page["checked_writes"] = checked_slice(ir, page, coverage, regions, raw_ocr)


def _same_edit_window(opcodes, old_span, new_span):
    """Every edit and every surviving character must stay in this old/new window."""
    old_start, old_end = old_span
    new_start, new_end = new_span
    anchored = False
    for tag, a, b, c, d in opcodes:
        old_hit = max(a, old_start) < min(b, old_end)
        new_hit = max(c, new_start) < min(d, new_end)
        if not (old_hit or new_hit):
            continue
        if tag == "equal":
            if not (old_hit and new_hit and max(a, old_start) - a == max(c, new_start) - c
                    and min(b, old_end) - a == min(d, new_end) - c):
                return False
            anchored = True
        elif not (old_start <= a <= b <= old_end and new_start <= c <= d <= new_end):
            return False
    return anchored


def _checked_baseline(ir, page, raw_ocr):
    from app.services import document_page_text_repair_service as service
    from app.services.document_page_repair_checked_text import old_units

    page_no = page["page_no"]
    image = service._coordinates(page["render"])
    units = {key: [unit for unit in ir.get(key, []) if service._has_page(unit, page_no)]
             for key in ("blocks", "tables", "table_cells", "figures")}
    blocks = units["blocks"]
    raw = _source_items(raw_ocr, page_no)
    if page["checked_text"]["old_units"] != old_units(units, page["render"], raw):
        raise ReviewError("page_repair_checked_text_old_ir_changed")

    dependencies = supplement_dependencies(ir)
    visual = service._protected_units(ir, page_no)
    protected = {_object_id(item): item for item in [*visual, *_protected_blocks(blocks, dependencies, checked=True)]}
    by_id = {block["block_id"]: block for block in blocks}
    # Full objects bind source identities, native frames, multiplicities, both
    # slot fields, and ownership links. Keep the IR list order in the receipt.
    slots = canonical_hash([page_no, units, sorted(protected), sorted(dependencies)])
    id_counts = Counter(block["block_id"] for block in ir["blocks"])
    if any(id_counts[key] != 1 for key in by_id):
        raise ReviewError("page_repair_checked_text_ambiguous_slot")
    boxes = {key: structure_box(block, page_no, image, blocks, raw) for key, block in by_id.items()}
    protected_boxes = [box for item in protected.values()
                       if (box := structure_box(item, page_no, image, blocks, raw))]
    owners = {key: key for key in protected}
    linked_owners = defaultdict(set)
    for item in visual:
        if item.get("table_id") or item.get("figure_id"):
            for field in ("source_block_ids", "caption_block_ids", "footnote_block_ids"):
                for key in item.get(field) or []:
                    linked_owners[key].add(_object_id(item))
            if item.get("source_block_id"):
                linked_owners[item["source_block_id"]].add(_object_id(item))
    owners.update((key, next(iter(values)) if len(values) == 1 else None) for key, values in linked_owners.items())
    owners.update((cell["cell_id"], cell["table_id"]) for cell in units["table_cells"])
    source_boxes = {unit["id"]: unit["bbox"] for unit in page["checked_text"]["old_units"]}
    alignment = PageAlignment(page, page["checked_text"]["old_units"])
    return slots, image, raw, visual, protected, dependencies, by_id, boxes, protected_boxes, owners, source_boxes, alignment


def _writable_slot(block, page_no, protected, boxes, protected_boxes, slot_counts):
    from app.services import document_page_text_repair_service as service

    key = block["block_id"]
    box = boxes[key]
    return (key not in protected and block.get("page_no") == page_no
            and service._matches_body(block) and block.get("source_item_id")
            and block.get("bbox") and box and slot_counts[block.get("page_order_index")] == 1
            and not any(other != key and other_box and contains(other_box, box, tolerance=4)
                        for other, other_box in boxes.items())
            and not any(all(min(target[axis + 2], box[axis + 2]) - max(target[axis], box[axis]) > 4
                            for axis in (0, 1)) for target in protected_boxes))


def _deferred_target(alignment, start, end, source_boxes, protected_slots):
    identifier = alignment.deferred_owner(start, end, source_boxes)
    if identifier is None or (identifier in protected_slots and protected_slots[identifier] is None):
        return {"kind": "unlocated", "target_id": None, "bbox": [0, 0, 1000, 1000]}
    return {"kind": "deferred", "target_id": identifier, "bbox": source_boxes[identifier],
            "protected_slot": protected_slots.get(identifier)}


def partition_checked_page(ir, page, raw_ocr=None):
    """Populate a checked draft from the immutable slots and the verified whole-page text."""
    from app.services import document_page_text_repair_service as service
    from app.services.document_page_repair_checked_text import text_layout

    (_, _, _, _, protected, _, by_id, boxes, protected_boxes, protected_slots,
     source_boxes, alignment) = _checked_baseline(ir, page, raw_ocr)
    counts = Counter(block.get("page_order_index") for block in by_id.values())
    candidates = []
    for key, block in by_id.items():
        if key not in alignment.old_offsets or not _writable_slot(
                block, page["page_no"], protected, boxes, protected_boxes, counts):
            continue
        span = alignment.window(key, boxes[key])
        if not span or span[0] >= span[1] or not alignment.line_boundaries.issuperset(span):
            continue
        before = alignment.old_offsets[key]
        if (alignment.old_text[slice(*before)] != alignment.new_text[slice(*span)]
                and _same_edit_window(alignment.opcodes, before, span)):
            candidates.append((span, block["page_order_index"], key))

    # An overlapping or reversed candidate has no independent, ordered slot.
    candidates.sort()
    selected = [(start, end, key) for index, ((start, end), order, key) in enumerate(candidates)
                if all(other_end <= start and other_order < order if i < index
                       else end <= other_start and order < other_order
                       for i, ((other_start, other_end), other_order, _) in enumerate(candidates) if i != index)]
    coverage, drafts = [], []

    def put(start, end, key=None):
        if start == end:
            return
        region = f"checked-{start}-{end}"
        text = alignment.fragment(start, end)
        row = {"region_id": region, "order": len(coverage) + 1, "column": "checked", "text": text}
        if key is None:
            row.update(_deferred_target(alignment, start, end, source_boxes, protected_slots))
            row["reason"] = "沿用活跃原文" if row["kind"] == "deferred" else "无唯一原槽"
        else:
            row.update(kind="body", target_id=key, bbox=boxes[key])
            drafts.append({"draft_id": key, "region_ids": [region], "kind": "paragraph", "text": text,
                           "bbox": boxes[key], "page_order_index": by_id[key]["page_order_index"]})
        coverage.append(row)

    cursor = 0
    for start, end, key in [*selected, (len(alignment.new_text), len(alignment.new_text), None)]:
        for stop in sorted({position for position in alignment.line_boundaries if cursor < position < start} | {start}):
            put(cursor, stop)
            cursor = stop
        put(start, end, key)
        cursor = end

    text = "\n\n".join(draft["text"] for draft in drafts)
    page.update(coverage=coverage, body_blocks=drafts, confirmed_text=text, confirmed_sha256=service.text_sha256(text),
                structure_operations=[], replace_old_blocks=[])
    page["image_layout"] = text_layout(page)
    return alignment


def checked_slice(ir, page, coverage, regions, raw_ocr=None):
    from app.services import document_page_text_repair_service as service

    if page.get("replace_old_blocks") or "checked_body_order" in page or page.get("structure_operations"):
        raise ReviewError("page_repair_checked_text_write_scope_changed")
    (slots, image, raw, visual, protected, dependencies, by_id, boxes, protected_boxes, protected_slots,
     source_boxes, alignment) = _checked_baseline(ir, page, raw_ocr)
    page_no = page["page_no"]
    blocks = list(by_id.values())
    _, destinations = _check_protected(ir, page, coverage, regions, image, blocks, raw, dependencies,
                                        visual, protected, {}, None, checked=True)
    ordered = sorted(coverage.values(), key=lambda row: row["order"])
    new_text, new_offsets = literal_offsets(ordered, "region_id")
    for row in ordered:
        if row["kind"] in {"deferred", "unlocated"}:
            region = row["region_id"]
            expected = _deferred_target(alignment, *new_offsets[region], source_boxes, protected_slots)
            if (any(row.get(key) != value for key, value in expected.items())
                    or row.get("protected_slot") != expected.get("protected_slot")
                    or regions[region]["bbox"] != expected["bbox"]):
                raise ReviewError("page_repair_checked_text_deferred_destination_changed")
    slot_counts = Counter(block.get("page_order_index") for block in blocks)
    writes = []
    previous_order = -1
    for draft in page["body_blocks"]:
        key = draft["draft_id"]
        original = by_id.get(key)
        order = draft["page_order_index"]
        box = boxes.get(key)
        ids = draft["region_ids"]
        if (original is None or key in protected or original.get("page_no") != page_no
                or not service._matches_body(original) or not original.get("source_item_id")
                or not original.get("bbox") or not box
                or order != original.get("page_order_index") or order <= previous_order
                or any(not contains(box, regions[i]["bbox"], tolerance=4) for i in ids)
                or any(other != key and other_box and any(
                    contains(other_box, regions[i]["bbox"], tolerance=4) for i in ids
                ) for other, other_box in boxes.items())):
            raise ReviewError("page_repair_checked_text_ambiguous_slot")
        if any(any((row["order"] < coverage[ids[0]]["order"])
                   != (service._block_order(protected[target]) < order) for row in rows)
               for target, rows in destinations.items()):
            raise ReviewError("page_repair_protected_region_order_conflict")
        previous_order = order

        text = draft["text"]
        if compact(text) == compact(original.get("text") or ""):
            continue
        span = (new_offsets[ids[0]][0], new_offsets[ids[-1]][1])
        if (key not in alignment.old_offsets
                or not _writable_slot(original, page_no, protected, boxes, protected_boxes, slot_counts)
                or [row["region_id"] for row in ordered
                    if coverage[ids[0]]["order"] <= row["order"] <= coverage[ids[-1]]["order"]] != ids
                or not alignment.line_boundaries.issuperset(span)
                or alignment.window(key, box) != span
                or not _same_edit_window(alignment.opcodes, alignment.old_offsets[key], span)):
            raise ReviewError("page_repair_checked_text_edit_unverified")
        writes.append({"block_id": key, "block_sha256": canonical_hash(original), "page_no": page_no,
                       "bbox": original["bbox"], "source_item_id": original["source_item_id"],
                       "page_order_index": order, "region_ids": ids, "text": text})
    if new_text != alignment.new_text:
        raise ReviewError("page_repair_checked_text_destination_changed")
    return slots, writes


def _check_protected(ir, page, coverage, regions, image, blocks, source_items, dependencies,
                     visual, protected, aliases, repair_hash, *, checked=False):
    from app.services import document_page_text_repair_service as service
    from app.services.document_page_repair_checked_text import checked_literal

    page_no = page["page_no"]
    compare = checked_literal if checked else literal
    assigned = {row["target_id"] for row in coverage.values()
                if row["kind"] not in {"body", "decoration", "deferred", "unlocated"}}
    boxes = {}
    for identifier, value in protected.items():
        if checked and identifier not in assigned:
            continue
        box = structure_box(value, page_no, image, blocks, source_items)
        if box is None and value.get("table_id"):
            box = _ordered_table_box(value, ir, page, coverage, regions)
        if box is None:
            if value.get("table_id"):
                raise ReviewError("page_repair_active_table_boundary_unverified")
            raise ReviewError("page_repair_table_figure_boundary")
        boxes[identifier] = box

    destinations = defaultdict(list)
    inherited_decoration = set()
    table_regions = {aliases.get(row["target_id"], row["target_id"]) for row in coverage.values()
                     if row["kind"] == "table" and literal(row["text"])}
    for region_id, row in coverage.items():
        kind = row["kind"]
        if kind in {"body", "decoration", "deferred", "unlocated"}:
            if kind == "decoration":
                box = regions[region_id]["bbox"]
                for identifier, protected_box in boxes.items():
                    if not overlaps(box, protected_box):
                        continue
                    value = protected[identifier]
                    if (value.get("role_hint") in MARGIN_ROLES
                            and value.get("source_boundary_reason") == "non_retrievable_parser_unit"
                            and not value.get("text_supplement_segments") and identifier not in dependencies
                            and contains(protected_box, box, tolerance=3)):
                        inherited_decoration.add(identifier)
                    elif identifier in table_regions and contains(protected_box, box, tolerance=8):
                        continue
                    else:
                        raise ReviewError("page_repair_protected_region_conflict")
            continue
        name = row["target_id"]
        target = aliases.get(name, name)
        value = protected.get(target)
        if not value:
            raise ReviewError("page_repair_region_destination_unverified")
        box = regions[region_id]["bbox"]
        operation = next((op for op in page.get("structure_operations", []) if op["draft_id"] == name), None)
        if not contains(boxes[target], box, tolerance=8 if value.get("table_id") else 3) and operation is None:
            raise ReviewError("page_repair_region_destination_unverified")
        if operation is None:
            if value.get("block_id"):
                role = value.get("role_hint")
                expected = ("header" if role in {"header", "page_header"} else
                            "footer" if role in MARGIN_ROLES else
                            "table_note" if role == "table_footnote" or value.get("block_kind") == "table_footnote" else
                            "table" if role == "table_caption" else
                            "figure" if value in visual else "protected_body")
                if kind != expected:
                    raise ReviewError("page_repair_region_destination_unverified")
            elif value.get("table_id") and kind not in {"table", "table_note"}:
                raise ReviewError("page_repair_region_destination_unverified")
            elif value.get("figure_id") and kind != "figure":
                raise ReviewError("page_repair_region_destination_unverified")
            destinations[target].append(row)

    for identifier, value in protected.items():
        rows = sorted(destinations.get(identifier, ()), key=lambda row: row["order"])
        if checked and not rows:
            continue
        if identifier in inherited_decoration and not rows:
            continue
        if (not rows and value.get("block_kind") in {"figure", "image"}
                and value.get("source_boundary_reason") == "non_retrievable_parser_unit"
                and identifier not in dependencies and not value.get("text_supplement_segments")
                and any(owner.get("figure_id") and identifier in (
                    set(owner.get("source_block_ids") or []) | {owner.get("source_block_id")}
                ) and boxes[owner["figure_id"]] == boxes[identifier] and destinations[owner["figure_id"]]
                        for owner in protected.values())):
            # The parser's asset pointer shares the image already represented by its owner.
            continue
        if not rows and identifier not in aliases.values():
            if value.get("text") or value.get("table_id") or value.get("figure_id"):
                raise ReviewError("page_repair_protected_region_unaccounted")
        if value.get("text") and compare(value["text"]) != "".join(compare(r["text"]) for r in rows):
            raise ReviewError("page_repair_protected_region_conflict")
        if value.get("table_id"):
            table_witnesses = [(i, row) for i, row in coverage.items() if row["kind"] == "table"
                               and aliases.get(row["target_id"], row["target_id"]) == identifier]
            marker_regions = {i for operation in page.get("structure_operations", [])
                              if operation["operation"] == "table_footnote" and operation.get("table_id") == identifier
                              for i in operation.get("cell_marker_regions", [])}
            if _table_literals(value, ir, page_no, table_witnesses, marker_regions) is None:
                raise ReviewError("page_repair_active_table_requires_structure_repair")
            notes = [row for row in rows if row["kind"] == "table_note"]
            reviewed = value.get("reviewed_table_notes") or {}
            added = not checked and any(ref["repair_hash"] == repair_hash and ref["operation"] == "add_table"
                                        for ref in value.get("page_repair_regions", []))
            expected_notes = [note for index, note in enumerate(value.get("footnote") or [], 1)
                              if checked or reviewed.get(str(index), {}).get("source", {}).get("repair_hash")
                              != repair_hash]
            if not added and (not checked or notes) and "".join(note_literal(note) for note in expected_notes) != "".join(
                    note_literal(row["text"]) for row in notes):
                raise ReviewError("page_repair_protected_region_conflict")
    return boxes, destinations


def apply_page(ir, page, identity, repair_hash, raw_ocr=None, pixel_boxes=None):
    from app.services import document_page_text_repair_service as service
    from app.services.document_page_repair_checked_text import METHOD

    coverage, regions = check_page_review(identity, page)
    if page.get("evidence_method") == METHOD:
        slots, writes = checked_slice(ir, page, coverage, regions, raw_ocr)
        if page.get("checked_slots_sha256") != slots or page.get("checked_writes") != writes:
            raise ReviewError("page_repair_checked_text_write_scope_changed")
        edits = {write["block_id"]: write for write in writes}
        ir["blocks"] = [
            service._new_v2_block(page, edits[block["block_id"]], identity, repair_hash, original=block)
            if block["block_id"] in edits else block
            for block in ir["blocks"]
        ]
        return set()

    image = service._coordinates(page["render"])
    page_no = page["page_no"]
    blocks = service._ordered_blocks(ir, page_no)
    dependencies = supplement_dependencies(ir)
    source_items = _source_items(raw_ocr, page_no)
    aliases, changes, consumed = apply_structure(ir, page, coverage, regions, image, repair_hash, source_items)
    visual = service._protected_units(ir, page_no)
    protected = {_object_id(item): item for item in visual if _object_id(item) not in consumed}
    for block in _protected_blocks(blocks, dependencies, checked=False):
        if block["block_id"] in consumed:
            raise ReviewError("page_repair_protected_block_changed")
        protected[block["block_id"]] = block

    body = [b for b in blocks if b["block_id"] not in protected and b["block_id"] not in consumed]
    if any(not service._matches_body(b) for b in body):
        raise ReviewError("page_repair_table_figure_boundary")
    _check_old_body(page, body, coverage, regions)
    boxes, destinations = _check_protected(ir, page, coverage, regions, image, blocks, source_items,
                                           dependencies, visual, protected, aliases, repair_hash)
    pixel_boxes = pixel_boxes or {}
    reserved_regions = [regions[i] for i, row in coverage.items()
                        if row["kind"] not in {"body", "decoration"}]
    slot_order = {service._block_order(value): identifier for identifier, value in protected.items()}
    new_blocks = []
    previous_order = -1
    for draft in page["body_blocks"]:
        body_regions = [regions[i] for i in draft["region_ids"]]
        order = draft["page_order_index"]
        if (order <= previous_order or order in slot_order
                or any(overlaps(region["bbox"], other) for region in body_regions for other in boxes.values())
                or any(regions_overlap(region, other, pixel_boxes)
                       for region in body_regions for other in reserved_regions)):
            raise ReviewError("page_repair_protected_region_conflict")
        for identifier, rows in destinations.items():
            if rows and any((row["order"] < coverage[draft["region_ids"][0]]["order"])
                            != (service._block_order(protected[identifier]) < order) for row in rows):
                raise ReviewError("page_repair_protected_region_order_conflict")
        previous_order = order
        new_blocks.append(service._new_v2_block(page, draft, identity, repair_hash))
    if not new_blocks and not changes:
        raise ReviewError("page_repair_no_change")
    old_text = "".join(literal(b.get("text") or "") for b in body)
    if not changes and old_text == literal(page["confirmed_text"]):
        old_parts = [(literal(b.get("text") or ""), b.get("block_kind")) for b in body]
        new_parts = [(literal(b["text"]), b["block_kind"]) for b in new_blocks]
        if old_parts == new_parts:
            raise ReviewError("page_repair_no_change")
    removed = {b["block_id"] for b in body} | consumed
    ir["blocks"] = sorted([b for b in ir.get("blocks", []) if b["block_id"] not in removed] + new_blocks,
                          key=lambda b: (int(b.get("page_no") or 0), service._block_order(b)))
    return changes
