"""Derive reviewed page edits while preserving immutable source objects."""
from __future__ import annotations

from collections import defaultdict

from app.services.document_distillation_scope import canonical_hash, sha256_uri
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


def checked_body_correspondence(page, body, coverage, regions, image, source_items):
    from app.services.document_page_repair_checked_text import checked_literal, page_adjudication_id

    decisions = {}
    for row in page.get("replace_old_blocks", []):
        if (not isinstance(row, dict) or not isinstance(row.get("block_id"), str)
                or row["block_id"] in decisions):
            raise ReviewError("page_repair_old_block_review_invalid")
        decisions[row["block_id"]] = row

    evidence = page["checked_text"]
    adjudications = {row["id"]: row for row in evidence["adjudications"]}
    by_block = defaultdict(list)
    for difference in evidence["differences"]:
        decision = adjudications[difference["id"]]
        if checked_literal(decision["text"]) != checked_literal(difference["old_ir"]):
            for identifier in difference["old_unit_ids"]:
                by_block[identifier].append(decision["id"])
    regional = [(row["id"], row) for row in evidence["line_adjudications"] if row["action"] == "insert"]
    regional.extend((page_adjudication_id(row), row) for row in evidence.get("page_adjudications", [])
                    if row["before"] != row["text"])
    ordered = sorted(coverage.values(), key=lambda row: row["order"])
    new_text = "".join(checked_literal(row["text"]) if row["kind"] == "body" else "\x00" for row in ordered)
    old_text = "\x00".join(checked_literal(block.get("text") or "") for block in body)
    used, mapping = set(), []
    for block in body:
        text = checked_literal(block.get("text") or "")
        if not text.strip():
            continue
        block_id = block["block_id"]
        box = structure_box(block, page["page_no"], image, body, source_items)
        local = [row for row in ordered if box and contains(box, regions[row["region_id"]]["bbox"], tolerance=4)]
        identifiers = [row["region_id"] for row in local]
        if not local or used.intersection(identifiers):
            raise ReviewError("page_repair_checked_text_old_body_location_unverified")
        used.update(identifiers)
        decision = decisions.pop(block_id, None)
        printed = "".join(checked_literal(row["text"]) for row in local if row["kind"] == "body")
        decision_ids = []
        if printed == text:
            if decision or new_text.count(text) > old_text.count(text):
                raise ReviewError("page_repair_checked_text_old_body_disposition_required")
        else:
            decision_ids = sorted(set(by_block[block_id]) | {
                identifier for identifier, row in regional
                if checked_literal(row["text"]) in printed
                and any(contains(box, basis["bbox"], tolerance=4) for basis in row["basis"])
            })
            if (not decision or decision.get("block_sha256") != canonical_hash(block)
                    or decision.get("region_ids") != identifiers or not decision_ids
                    or decision.get("disposition") not in ("ocr_error_confirmed", "image_margin_confirmed")
                    or not isinstance(decision.get("reason"), str) or not decision["reason"].strip()
                    or (not printed and decision["disposition"] != "image_margin_confirmed")
                    or (decision["disposition"] == "image_margin_confirmed"
                        and any(row["kind"] not in {"decoration", "header", "footer"} for row in local))):
                raise ReviewError("page_repair_checked_text_old_body_disposition_required")
        mapping.append({"block_id": block_id,
                        "old_order": block.get("page_order_index", block.get("order_index", 0)),
                        "new_order": [row["order"] for row in local], "region_ids": identifiers,
                        "adjudication_ids": decision_ids})
    if decisions:
        raise ReviewError("page_repair_old_block_review_invalid")
    return mapping


def _protected_blocks(blocks, dependencies, *, checked):
    return [block for block in blocks if (
        block["block_id"] in dependencies or (checked and len(set(block.get("page_numbers") or [])) > 1)
        or block.get("role_hint") in MARGIN_ROLES
        or any(seg.get("operation_id") or seg.get("revert_operation_id")
               for seg in block.get("text_supplement_segments") or []))]


def _source_items(raw_ocr, page_no):
    return [item for raw_page in (raw_ocr or {}).get("pages", [])
            if raw_page.get("page_idx") == page_no - 1 for item in raw_page.get("items", [])]


def freeze_checked_body_order(ir, page, raw_ocr=None):
    """Fill the mapping before any page of the document is sealed."""
    from app.services import document_page_text_repair_service as service

    page_no = page["page_no"]
    blocks = service._ordered_blocks(ir, page_no)
    protected = {_object_id(unit) for unit in [*service._protected_units(ir, page_no),
                 *_protected_blocks(blocks, supplement_dependencies(ir), checked=True)]}
    body = [block for block in blocks if block["block_id"] not in protected]
    page["checked_body_order"] = checked_body_correspondence(
        page, body, {row["region_id"]: row for row in page["coverage"]},
        {row["region_id"]: row for row in page["image_layout"]["regions"]},
        service._coordinates(page["render"]), _source_items(raw_ocr, page_no))


def _checked_cell_texts(page, cells, witnesses, decisions, image, table_box):
    from app.services.document_page_repair_checked_text import ADJUDICATION_ERROR, cell_adjudication_text, checked_literal
    from app.services.text_supplement_contract import page_image_bbox

    structure = "page_repair_active_table_requires_structure_repair"
    active = {(cell["row_index"], cell["column_index"]): cell for cell in cells
              if cell.get("page_no", page["page_no"]) == page["page_no"]}
    displayed = defaultdict(list)
    for _, row in sorted(witnesses, key=lambda witness: witness[1]["order"]):
        try:
            parts = table_cell_parts(row)
        except ReviewError as exc:
            raise ReviewError(structure) from exc
        for slot, part in parts.items():
            cell = active.get(slot)
            if (cell is None or any(key in part and part[key] != cell.get(key) for key in
                                    ("table_id", "cell_id", "rowspan", "colspan", "bbox", "is_header"))
                    or any(key in part and type(part[key]) is not int for key in ("rowspan", "colspan"))):
                raise ReviewError(structure)
            displayed[slot].append(part["text"])
    edits = {}
    for slot, fragments in displayed.items():
        cell = active[slot]
        identifier = cell["cell_id"]
        decision = decisions.get(identifier)
        if decision is None:
            continue
        if decision["cell_sha256"] != canonical_hash(cell):
            raise ReviewError(structure)
        text, boxes = cell_adjudication_text(page, decision)
        target, _ = page_image_bbox(cell, image)
        if (not text.strip() or checked_literal(text) == checked_literal(cell.get("text") or "")
                or checked_literal(text) != "".join(checked_literal(fragment) for fragment in fragments)
                or not all(contains(target or table_box, box, tolerance=4) for box in boxes)):
            raise ReviewError(ADJUDICATION_ERROR)
        edits[identifier] = text
    return edits


def _rebuild_checked_table(table, cells, edits, page_no):
    from app.services.document_mineru_ir_service import assign_table_header_paths
    from app.services.document_structure_contract import CELL_SOURCE_BLANK, CELL_SOURCE_VALUE, apply_table_matrix_contract

    corrected = [dict(cell) for cell in cells]
    for cell in corrected:
        if cell["cell_id"] in edits:
            cell["text"] = edits[cell["cell_id"]]
            cell["text_hash"] = sha256_uri(cell["text"])
            if cell.get("cell_value_state") == CELL_SOURCE_BLANK:
                cell["cell_value_state"] = CELL_SOURCE_VALUE
    header_rows = assign_table_header_paths(corrected)
    if any(before != after for before, after in zip(cells, corrected, strict=True)
           if before.get("page_no", page_no) != page_no):
        raise ReviewError("page_repair_active_table_requires_structure_repair")
    table["header_rows_json"] = header_rows
    apply_table_matrix_contract(table, corrected)
    table["table_asset_hash"] = canonical_hash([table["table_id"], table.get("caption"), table.get("footnote"),
                                                table.get("bbox"), table["slot_map_hash"], corrected])
    return {cell["cell_id"]: cell for cell in corrected}


def apply_page(ir, page, identity, repair_hash, raw_ocr=None, pixel_boxes=None):
    from app.services import document_page_text_repair_service as service
    from app.services.document_page_repair_checked_text import METHOD, cell_adjudications, checked_literal, old_units

    checked = page.get("evidence_method") == METHOD
    compare = checked_literal if checked else literal
    coverage, regions = check_page_review(identity, page)
    image = service._coordinates(page["render"])
    page_no = page["page_no"]
    blocks = service._ordered_blocks(ir, page_no)
    dependencies = supplement_dependencies(ir)
    source_items = _source_items(raw_ocr, page_no)
    if checked:
        units = {key: [unit for unit in ir.get(key, []) if service._has_page(unit, page_no)]
                 for key in ("blocks", "tables", "table_cells")}
        if page["checked_text"]["old_units"] != old_units(units, page["render"], source_items):
            raise ReviewError("page_repair_checked_text_old_ir_changed")
    aliases, changes, consumed = apply_structure(ir, page, coverage, regions, image, repair_hash, source_items)
    visual = service._protected_units(ir, page_no)
    protected = {_object_id(item): item for item in visual if _object_id(item) not in consumed}
    for block in _protected_blocks(blocks, dependencies, checked=checked):
        if block["block_id"] in consumed:
            raise ReviewError("page_repair_protected_block_changed")
        protected[block["block_id"]] = block

    body = [b for b in blocks if b["block_id"] not in protected and b["block_id"] not in consumed]
    if any(not service._matches_body(b) for b in body):
        raise ReviewError("page_repair_table_figure_boundary")
    if checked:
        if page.get("checked_body_order") != checked_body_correspondence(
                page, body, coverage, regions, image, source_items):
            raise ReviewError("page_repair_checked_text_body_order_mapping_changed")
    else:
        _check_old_body(page, body, coverage, regions)
    boxes = {}
    cell_decisions = cell_adjudications(page) if checked else {}
    cell_edits = set()
    corrected_tables = {}
    corrected_cells = {}
    for identifier, value in protected.items():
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
        if kind in {"body", "decoration"}:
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
        rows = sorted(destinations[identifier], key=lambda row: row["order"])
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
            table_ir = ir
            if checked:
                cells = [cell for cell in ir.get("table_cells", []) if cell["table_id"] == identifier]
                edits = _checked_cell_texts(page, cells, table_witnesses, cell_decisions, image, boxes[identifier])
                if edits:
                    table = dict(value)
                    corrected = _rebuild_checked_table(table, cells, edits, page_no)
                    corrected_tables[identifier] = table
                    corrected_cells.update(corrected)
                    cell_edits.update(edits)
                    table_ir = {**ir, "table_cells": [corrected.get(cell["cell_id"], cell)
                                                      for cell in ir["table_cells"]]}
                    changes.add(("checked_cell_text", identifier))
            if _table_literals(value, table_ir, page_no, table_witnesses, marker_regions) is None:
                raise ReviewError("page_repair_active_table_requires_structure_repair")
            notes = [row for row in rows if row["kind"] == "table_note"]
            reviewed = value.get("reviewed_table_notes") or {}
            added = any(ref["repair_hash"] == repair_hash and ref["operation"] == "add_table"
                        for ref in value.get("page_repair_regions", []))
            expected_notes = [note for index, note in enumerate(value.get("footnote") or [], 1)
                              if reviewed.get(str(index), {}).get("source", {}).get("repair_hash") != repair_hash]
            if not added and "".join(note_literal(note) for note in expected_notes) != "".join(
                    note_literal(row["text"]) for row in notes):
                raise ReviewError("page_repair_protected_region_conflict")
    if cell_edits != cell_decisions.keys():
        raise ReviewError("page_repair_active_table_requires_structure_repair")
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
    old_text = "".join(compare(b.get("text") or "") for b in body)
    if not changes and old_text == compare(page["confirmed_text"]):
        old_parts = [(compare(b.get("text") or ""), b.get("block_kind")) for b in body]
        new_parts = [(compare(b["text"]), b["block_kind"]) for b in new_blocks]
        if old_parts == new_parts:
            raise ReviewError("page_repair_no_change")
    removed = {b["block_id"] for b in body} | consumed
    ir["blocks"] = sorted([b for b in ir.get("blocks", []) if b["block_id"] not in removed] + new_blocks,
                          key=lambda b: (int(b.get("page_no") or 0), service._block_order(b)))
    if corrected_tables:
        ir["tables"] = [corrected_tables.get(table["table_id"], table) for table in ir["tables"]]
        ir["table_cells"] = [corrected_cells.get(cell["cell_id"], cell) for cell in ir["table_cells"]]
    return changes
