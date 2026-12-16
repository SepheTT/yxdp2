"""Source-image structure edits staged within an immutable page repair."""
from __future__ import annotations

import re
from collections import defaultdict

from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_page_repair_review import (
    ReviewError, box_valid, contains, literal, overlaps, union,
)
from app.services.text_supplement_contract import page_image_bbox, source_bbox_from_page_image

OPERATIONS = {"add_table", "table_caption", "table_footnote", "table_bbox", "retire_table", "add_figure"}
_RAISED = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾ᵃᵇᶜᵈᵉᶠᵍ", "0123456789()abcdefg")
_MARKER = r"(?:[0-9]{1,3}|[A-Za-z]|\*{1,3}|[†‡①-⑳])"
_CELL_MARKER = re.compile(
    r"\$?\^\{([^{}]+)\}\$?|<sup>\s*([^<>]+?)\s*</sup>"
    r"|([⁰¹²³⁴⁵⁶⁷⁸⁹⁽⁾ᵃᵇᶜᵈᵉᶠᵍ]+|\*{1,3}|[†‡①-⑳])", re.I
)
_BRACKETED_MARKER = re.compile(r"\[(" + _MARKER + r")\]")


def _objects(ir, key, object_id):
    return [value for value in ir.get(key, []) if value.get(key[:-1] + "_id") == object_id]


def _cells(ir, table_id):
    return [cell for cell in ir.get("table_cells", []) if cell.get("table_id") == table_id]


def _belongs(item, page_no):
    return page_no in (item.get("page_numbers") or [item.get("page_no")])


def table_cell_parts(row):
    pieces = row.get("table_cell_parts")
    if pieces is None:
        return {}
    if (row["kind"] != "table" or not isinstance(pieces, list) or not pieces
            or any(not isinstance(part, dict) or not isinstance(part.get("text"), str)
                   or not literal(part["text"]) or type(part.get("row_index")) is not int
                   or type(part.get("column_index")) is not int
                   or type(part.get("is_header", False)) is not bool for part in pieces)
            or literal("".join(part["text"] for part in pieces)) != literal(row["text"])):
        raise ReviewError("page_repair_table_cell_invalid")
    indexed = {(part["row_index"], part["column_index"]): part for part in pieces}
    if len(indexed) != len(pieces) or list(indexed) != sorted(indexed):
        raise ReviewError("page_repair_table_cell_invalid")
    return indexed


def _ordered_before(first, second, axis):
    return (first[axis + 2] <= second[axis] + 2
            and first[axis] + first[axis + 2] < second[axis] + second[axis + 2])


def check_cell_placement(slots, cell_boxes, used, coords, cell_box):
    if slots.intersection(used) or any(overlaps(cell_box, other) for _, other in cell_boxes):
        raise ReviewError("page_repair_table_cells_overlap")
    for other_coords, other_box in cell_boxes:
        for axis, start in ((0, 1), (1, 0)):
            if (coords[start] + coords[start + 2] <= other_coords[start]
                    and not _ordered_before(cell_box, other_box, axis)
                    or other_coords[start] + other_coords[start + 2] <= coords[start]
                    and not _ordered_before(other_box, cell_box, axis)):
                raise ReviewError("page_repair_table_cell_order_changed")


def _check_shared_band_witnesses(parts, bbox):
    witnesses = list(parts.items())
    for (row, column), part in witnesses:
        box = part.get("bbox")
        if not box_valid(box) or not contains(bbox, box, tolerance=2):
            raise ReviewError("page_repair_table_cell_witness_required")
        for (previous_row, previous_column), previous in witnesses:
            other = previous.get("bbox")
            if not box_valid(other):
                raise ReviewError("page_repair_table_cell_witness_required")
            if ((previous_row == row and previous_column < column and not _ordered_before(other, box, 0))
                    or (previous_column == column and previous_row < row and not _ordered_before(other, box, 1))):
                raise ReviewError("page_repair_table_cell_order_changed")


def structure_box(value, page_no, image, blocks, source_items):
    by_page = value.get("bbox_by_page") or {}
    local = by_page.get(str(page_no), by_page.get(page_no))
    if local is None and len(set(value.get("page_numbers") or [page_no])) == 1:
        local = value.get("bbox")
    box, _ = page_image_bbox({**value, "bbox": local}, image)
    if box is not None or not (value.get("table_id") or value.get("figure_id")):
        return box

    linked = set(value.get("source_block_ids") or []) | {value.get("source_block_id")}
    item_ids = set(value.get("source_item_ids") or []) | {value.get("source_item_id")}
    anchors = [block for block in blocks if _belongs(block, page_no) and (
        block["block_id"] in linked or (block.get("source_item_id") and block["source_item_id"] in item_ids)
    ) and block.get("block_kind") in {"table", "figure", "image"}]
    if value.get("parser") == "mineru_structured_content":
        # The normalized MinerU table fragment is copied into the IR without
        # its coordinate-space tag. Recover it through the same-page item ID.
        anchors.extend({**item, "bbox_space": "mineru_normalized_1000"} for item in source_items
                       if item.get("item_id") and item["item_id"] in item_ids and item.get("type") == "table")
    source_boxes = [page_image_bbox(anchor, image)[0] for anchor in anchors]
    if source_boxes and all(box is not None for box in source_boxes):
        return union(source_boxes)
    return None


def _marker(value):
    if not isinstance(value, str):
        return None
    key = literal(value).translate(_RAISED)
    if key.startswith("(") and key.endswith(")"):
        key = key[1:-1]
    return key if re.fullmatch(_MARKER, key) else None


def _cell_markers(text):
    return {marker for match in _CELL_MARKER.finditer(text)
            if (marker := _marker(next(part for part in match.groups() if part is not None)))}


def note_literal(text):
    """Compare printed note markers across explicit parser and Unicode superscript forms."""
    def canonical_marker(match):
        marker = _marker(next(part for part in match.groups() if part is not None))
        return f"^{{{marker}}}" if marker else match[0]

    return literal(_CELL_MARKER.sub(canonical_marker, text))


def _marker_span(original, left, right, marker, *, allow_plain_marker=False):
    matches = list(_CELL_MARKER.finditer(original))
    matches.extend(match for match in _BRACKETED_MARKER.finditer(original)
                   if _marker(match[1]) == marker)
    if allow_plain_marker:
        matches = [match for match in matches
                   if _marker(next(part for part in match.groups() if part is not None)) == marker]
        # Restore a flattened digit only at the end of a purely textual label.
        if (not right and marker.isdecimal() and left.isalpha()
                and not any(char.isnumeric() for char in left)):
            matches.extend(re.finditer(re.escape(marker), original))
        return [match for match in matches
                if literal(original[:match.start()]) == left and literal(original[match.end():]) == right]
    return [match for match in matches
            if literal(original[:match.start()]).endswith(left)
            and literal(original[match.end():]).startswith(right)]


def _note_has_marker(note, marker):
    key = re.escape(marker)
    return (marker in _cell_markers(note.split(":", 1)[0])
            or re.match(rf"^(?:注:?)?(?:\({key}\)|\[{key}\]|{key}(?![0-9A-Za-z]))", note)
            or re.match(rf"^[^:()]+\({key}\):", note))


def _check_whole_table_note(text, cells):
    note = literal(text)
    prefix = re.sub(r"^注(?:释)?:?", "", note, count=1)
    if (_CELL_MARKER.match(prefix) or _BRACKETED_MARKER.match(prefix)
            or any(_note_has_marker(note, marker)
                   for cell in cells for marker in _cell_markers(literal(cell.get("text") or "")))):
        raise ReviewError("page_repair_table_note_scope_changed")


def _table_footnote(table, cells, op, text, reads, proof, witnesses=None, *, allow_plain_marker=False):
    raw_marker = op.get("marker")
    marker = _marker(raw_marker)
    scope = op.get("note_scope")
    coords = op.get("cells")
    if (scope not in {"cells", "table"} or not isinstance(coords, list)
            or any(not isinstance(rc, list) or len(rc) != 2
                   or any(type(n) is not int or n < 1 for n in rc) for rc in coords)
            or any(row.get("note_scope") != scope or row.get("marker") != raw_marker or row.get("cells") != coords
                   for row in reads)):
        raise ReviewError("page_repair_table_note_scope_required")
    notes = table.get("footnote", [])
    if any(note_literal(note) == note_literal(text) for note in notes):
        raise ReviewError("page_repair_structure_already_present")
    if scope == "table":
        if raw_marker is not None or coords or witnesses:
            raise ReviewError("page_repair_table_note_scope_changed")
        _check_whole_table_note(text, cells)
        cell_ids = []
    else:
        if not marker or not _note_has_marker(literal(text), marker):
            raise ReviewError("page_repair_table_note_scope_changed")
        relevant = {(cell["row_index"], cell["column_index"]): cell["cell_id"] for cell in cells
                    if marker in _cell_markers(str(cell.get("text") or ""))}
        requested = set(map(tuple, coords))
        witnesses = witnesses or {}
        if not witnesses.keys() <= requested or not witnesses.keys() <= {
            (cell["row_index"], cell["column_index"]) for cell in cells
        }:
            raise ReviewError("page_repair_table_note_scope_changed")
        corrected = False
        for cell in cells:
            rc = (cell["row_index"], cell["column_index"])
            if rc not in witnesses:
                continue
            observed = witnesses[rc]
            original = cell.get("text") or ""
            visible = list(_CELL_MARKER.finditer(observed))
            if len(visible) != 1 or _cell_markers(observed) != {marker}:
                raise ReviewError("page_repair_table_note_scope_changed")
            left = literal(observed[:visible[0].start()])
            right = literal(observed[visible[0].end():])
            previous = _marker_span(original, left, right, marker, allow_plain_marker=allow_plain_marker)
            if (len(left) < 2 or len(previous) != 1 or
                    sum(len(_marker_span(c.get("text") or "", left, right, marker,
                                         allow_plain_marker=allow_plain_marker)) for c in cells) != 1):
                raise ReviewError("page_repair_table_note_scope_changed")
            if rc not in relevant:
                # Change the proved marker alone, retaining the cell ID and all other text.
                match = previous[0]
                cell["text"] = original[:match.start()] + visible[0][0] + original[match.end():]
                cell["text_hash"] = sha256_uri(cell["text"])
                table.pop("slot_map_hash", None)
                relevant[rc] = cell["cell_id"]
                corrected = True
        if not coords or len(requested) != len(coords) or requested != relevant.keys():
            raise ReviewError("page_repair_table_note_scope_changed")
        if corrected:
            from app.services.document_mineru_ir_service import assign_table_header_paths

            table["header_rows_json"] = assign_table_header_paths(cells)
        cell_ids = [relevant[tuple(rc)] for rc in coords]
    notes = table.setdefault("footnote", [])
    notes.append(text)
    table.setdefault("reviewed_table_notes", {})[str(len(notes))] = {
        "cell_ids": cell_ids, "scope": scope, "marker": marker, "source": proof,
    }


def _check_table_association(table, op):
    if op["operation"] == "table_caption":
        return
    def labels(value):
        return re.findall(r"(?:表|[Tt]able)\s*[0-9０-９]+(?:[-.．][0-9０-９]+)?", value)
    caption = " ".join(table.get("caption") or [])
    association = op.get("association")
    if (not isinstance(association, str) or not association.strip()
            or (labels(caption) and set(map(literal, labels(association))) != set(map(literal, labels(caption))))):
        raise ReviewError("page_repair_structure_wrong_table")


def _note_anchor(table, cells, page_no, op, box, ir, coverage, regions, image, blocks, source_items):
    own_table = table["table_id"]
    matching = []
    for candidate in ir.get("tables", []):
        if not _belongs(candidate, page_no):
            continue
        candidate_box = structure_box(candidate, page_no, image, blocks.values(), source_items)
        if candidate_box is None:
            raise ReviewError("page_repair_structure_wrong_table")
        gap = box[1] - candidate_box[3]
        between = [regions[i]["bbox"] for i, row in coverage.items()
                   if row["kind"] in {"body", "protected_body"}]
        no_intervening_text = gap > 0 and not any(overlaps(b, [box[0], candidate_box[3], box[2], box[1]])
                                                 for b in between)
        if (candidate_box[0] - 8 <= box[0] and box[2] <= candidate_box[2] + 8
                and (contains(candidate_box, box, tolerance=8) or (
                    0 <= gap <= 3 * (box[3] - box[1]) and (gap == 0 or no_intervening_text)))):
            matching.append(candidate["table_id"])
    move_from = op.get("move_note_from")
    if move_from is not None and (
        not isinstance(move_from, dict) or not isinstance(move_from.get("table_id"), str)
        or not move_from["table_id"] or op.get("note_scope") != "cells"
    ):
        raise ReviewError("page_repair_structure_wrong_table")
    from_id = move_from.get("table_id") if isinstance(move_from, dict) else None
    if matching != [from_id or own_table] or (from_id and (from_id == own_table or not op.get("cell_marker_regions"))):
        raise ReviewError("page_repair_structure_wrong_table")
    witnesses = {}
    note_regions = op.get("cell_marker_regions", [])
    if not isinstance(note_regions, list) or any(not isinstance(i, str) or i not in regions for i in note_regions):
        raise ReviewError("page_repair_table_note_scope_changed")
    cells_by_slot = {(cell["row_index"], cell["column_index"]): cell for cell in cells}
    for i in note_regions:
        row = coverage[i]
        rc = row.get("cell_marker_at")
        if (row["kind"] != "table" or row["target_id"] != own_table or row.get("association") != op["association"]
                or not isinstance(rc, list) or len(rc) != 2 or any(type(x) is not int or x < 1 for x in rc)
                or tuple(rc) in witnesses):
            raise ReviewError("page_repair_table_note_scope_changed")
        cell = cells_by_slot.get(tuple(rc))
        witness_box = regions[i]["bbox"]
        own_box = structure_box(table, page_no, image, blocks.values(), source_items)
        if cell is None or not contains(own_box, witness_box, tolerance=8):
            raise ReviewError("page_repair_table_note_scope_changed")
        cell_box, _ = page_image_bbox(cell, image)
        if cell_box is not None:
            # Render and parser coordinates can round in opposite directions.
            # A witness must still lie in the target cell and no other cell.
            other_boxes = [page_image_bbox(other, image)[0] for other in cells if other is not cell]
            if (not contains(cell_box, witness_box, tolerance=2)
                    or not all(cell_box[axis] < (witness_box[axis] + witness_box[axis + 2]) / 2 < cell_box[axis + 2]
                               for axis in (0, 1))
                    or any(other and contains(other, witness_box, tolerance=2) for other in other_boxes)):
                raise ReviewError("page_repair_table_note_scope_changed")
        witnesses[tuple(rc)] = row["text"]
    return witnesses


def _remove_unreviewed_note(ir, move, text, page_no, table_hashes):
    source, index = move.get("table_id"), move.get("footnote_index")
    tables = _objects(ir, "tables", source)
    if (len(tables) != 1 or not _belongs(tables[0], page_no)
            or set(tables[0].get("page_numbers") or [tables[0].get("page_no")]) != {page_no}
            or move.get("old_sha256") != table_hashes.get(source) or type(index) is not int):
        raise ReviewError("page_repair_structure_changed")
    table = tables[0]
    notes = table.get("footnote") or []
    if (not 1 <= index <= len(notes) or table.get("reviewed_table_notes")
            or note_literal(notes[index - 1]) != note_literal(text)):
        raise ReviewError("page_repair_structure_wrong_table")
    del notes[index - 1]
    table["table_asset_hash"] = canonical_hash([table["table_asset_hash"], notes])
    return source


def apply_structure(ir, page, coverage, regions, image, repair_hash, source_items=()):
    from app.services.document_structure_contract import (
        CELL_SOURCE_BLANK, CELL_SOURCE_VALUE,
    )

    page_no = page["page_no"]
    operations = page.get("structure_operations", [])
    if not isinstance(operations, list):
        raise ReviewError("page_repair_structure_operation_invalid")
    by_destination = defaultdict(list)
    for region_id, row in coverage.items():
        by_destination[row["target_id"]].append(region_id)
    aliases, changes, consumed = {}, set(), set()
    base_tables = {table["table_id"]: canonical_hash(table) for table in ir.get("tables", [])}
    base_cells = {table_id: canonical_hash(_cells(ir, table_id)) for table_id in base_tables}
    blocks = {block["block_id"]: block for block in ir.get("blocks", [])}
    for op in operations:
        if not isinstance(op, dict) or op.get("operation") not in OPERATIONS:
            raise ReviewError("page_repair_structure_operation_invalid")
        kind = op["operation"]
        name = op.get("draft_id")
        ids = op.get("region_ids")
        if (not isinstance(name, str) or not name or name in aliases
                or not isinstance(ids, list) or not ids
                or any(not isinstance(i, str) or i not in regions for i in ids)
                or len(set(ids)) != len(ids) or op.get("region_sha256") != canonical_hash([regions[i] for i in ids])
                or op.get("draft_sha256") != canonical_hash({k: v for k, v in op.items() if k != "draft_sha256"})):
            raise ReviewError("page_repair_structure_region_unverified")
        bbox = union([regions[i]["bbox"] for i in ids])
        if op.get("bbox") != bbox:
            raise ReviewError("page_repair_structure_region_unverified")
        target = op.get("table_id")
        if kind not in {"add_table", "add_figure"}:
            tables = _objects(ir, "tables", target)
            if (len(tables) != 1 or not _belongs(tables[0], page_no)
                    or len(tables[0].get("page_numbers") or [page_no]) != 1
                    or op.get("old_sha256") != base_tables.get(target)
                    or op.get("old_cells_sha256") != base_cells.get(target)
                    or (kind, target) in changes and kind != "table_footnote"):
                raise ReviewError("page_repair_structure_changed")
            table = tables[0]
            cells = _cells(ir, target)
            if kind != "retire_table":
                _check_table_association(table, op)
        else:
            target = ("dtable_" if kind == "add_table" else "dfigure_") + canonical_hash(
                [ir.get("source_file_sha256"), page_no, kind, bbox])[7:31]
            key = "tables" if kind == "add_table" else "figures"
            if _objects(ir, key, target):
                raise ReviewError("page_repair_structure_already_present")
        aliases[name] = target
        changes.add((kind, target))
        if kind == "retire_table":
            prior_box, _ = page_image_bbox(table, image)
            if (prior_box is None or not contains(bbox, prior_box, tolerance=8)
                    or any(coverage[i]["kind"] not in {"body", "protected_body", "figure", "decoration"}
                           for i in ids)):
                raise ReviewError("page_repair_retired_table_destination_unverified")
            owned = set(table.get("source_block_ids") or [])
            if not owned.issubset({d.get("block_id") for d in page.get("replace_old_blocks", [])}):
                raise ReviewError("page_repair_retired_table_blocks_unresolved")
            for key in ("tables", "table_cells", "table_rows"):
                ir[key] = [value for value in ir.get(key, []) if value.get("table_id") != target]
            continue
        expected_kinds = ({"figure"} if kind == "add_figure" else
                          {"table_note"} if kind == "table_footnote" else {"table", "table_note"})
        if (set(by_destination[name]) != set(ids)
                or any(coverage[i]["kind"] not in expected_kinds for i in ids)
                or any(coverage[i].get("association") != op.get("association") for i in ids)):
            raise ReviewError("page_repair_structure_region_unverified")
        if [coverage[i]["order"] for i in ids] != sorted(coverage[i]["order"] for i in ids):
            raise ReviewError("page_repair_structure_region_unverified")
        text = "\n".join(coverage[i]["text"] for i in ids if coverage[i]["text"])
        ref = {"repair_hash": repair_hash, "image_sha256": page["render"]["image_sha256"],
               "source_sha256": page["render"]["source_sha256"], "page_no": page_no,
               "bbox": bbox, "crop_regions": [regions[i] for i in ids], "draft_sha256": op["draft_sha256"],
               "operation": kind, "agreement": page["agreement"]}
        source_box = source_bbox_from_page_image(bbox, image)
        geometry = {"bbox": source_box, "bbox_space": "mineru_normalized_1000",
                    "source_page_size": image["render_spec"]["unrotated_page_size"]}
        moves = op.get("consume_blocks", [])
        if not isinstance(moves, list):
            raise ReviewError("page_repair_structure_source_block_changed")
        for move in moves:
            if not isinstance(move, dict) or not isinstance(move.get("block_id"), str):
                raise ReviewError("page_repair_structure_source_block_changed")
            block = blocks.get(move["block_id"])
            if not block:
                raise ReviewError("page_repair_structure_source_block_changed")
            box, _ = page_image_bbox(block, image)
            if (not _belongs(block, page_no) or canonical_hash(block) != move.get("block_sha256")
                    or block["block_id"] in consumed or box is None or not contains(bbox, box, tolerance=3)
                    or not literal(block.get("text") or "") or literal(block["text"]) not in literal(text)):
                raise ReviewError("page_repair_structure_source_block_changed")
            consumed.add(block["block_id"])
        if kind in {"add_table", "add_figure"}:
            order = op.get("page_order_index")
            if type(order) is not int or order < 0:
                raise ReviewError("page_repair_structure_order_required")
            position = {**geometry, "page_no": page_no, "page_numbers": [page_no], "order_index": order,
                        "page_order_index": order, "page_order_index_by_page": {str(page_no): order}}
        if kind == "add_figure":
            caption = op.get("caption", [])
            if (not isinstance(caption, list) or any(not isinstance(t, str) for t in caption)
                    or literal("\n".join(caption)) != literal(text)):
                raise ReviewError("page_repair_structure_text_unverified")
            ir.setdefault("figures", []).append({
                **position, "figure_id": target, "source_item_id": target, "unit_kind": "figure",
                "figure_kind": "image", "caption": caption, "note": [], "source_block_ids": [],
                "graph_extraction_status": "not_applicable", "qa_eligible": False,
                "crop_transform": {"kind": "normalized_1000_to_pdf_page_rect", "source_extent": [1000, 1000]},
                "source_ref": {"source_type": "page_image_region", "page_no": page_no, **ref},
                "page_repair_regions": [ref],
            })
            continue
        if kind == "add_table":
            caption, footnote = op.get("caption", []), op.get("footnote", [])
            if any(not isinstance(items, list) or any(not isinstance(t, str) for t in items)
                   for items in (caption, footnote)):
                raise ReviewError("page_repair_structure_text_unverified")
            cell_rows = op.get("cells")
            if not isinstance(cell_rows, list) or not cell_rows:
                raise ReviewError("page_repair_table_cells_required")
            cells, slots, text_regions = [], set(), set()
            parts = {i: indexed for i in ids if (indexed := table_cell_parts(coverage[i]))}
            shared_bands = {i for i, indexed in parts.items() if len(indexed) > 1}
            for i in shared_bands:
                _check_shared_band_witnesses(parts[i], regions[i]["bbox"])
            remaining_parts = {(i, rc) for i, indexed in parts.items() for rc in indexed}
            cell_boxes = []
            for row in cell_rows:
                if not isinstance(row, dict):
                    raise ReviewError("page_repair_table_cell_invalid")
                coords = [row.get(key) for key in ("row_index", "column_index", "rowspan", "colspan")]
                cell_box, value, cell_regions = row.get("bbox"), row.get("text"), row.get("region_ids")
                rc = tuple(coords[:2])
                if (any(type(n) is not int or not 1 <= n <= 250 for n in coords)
                        or not box_valid(cell_box) or not contains(bbox, cell_box, tolerance=2)
                        or not isinstance(value, str) or type(row.get("is_header")) is not bool
                        or not isinstance(cell_regions, list)
                        or any(not isinstance(i, str) or i not in ids
                               or coverage[i]["kind"] != "table"
                               or (not ((i, rc) in remaining_parts and overlaps(cell_box, regions[i]["bbox"]))
                                   if i in parts else (i in text_regions or not contains(
                                       cell_box, regions[i]["bbox"], tolerance=2))) for i in cell_regions)
                        or len(cell_regions) != len(set(cell_regions))
                        or literal(value) != "".join(literal(parts[i][rc]["text"] if i in parts else coverage[i]["text"])
                                                     for i in cell_regions)):
                    raise ReviewError("page_repair_table_cell_invalid")
                # A printed header needs explicit agreement in the original-image cell readings.
                if (row["is_header"] and not cell_regions or any(
                        row["is_header"] != parts.get(i, {}).get(rc, {}).get("is_header", False)
                        for i in cell_regions)):
                    raise ReviewError("page_repair_table_cell_invalid")
                if any(i in shared_bands and not contains(cell_box, parts[i][rc]["bbox"], tolerance=2)
                       for i in cell_regions):
                    raise ReviewError("page_repair_table_cell_witness_outside_cell")
                r, c, rs, cs = coords
                used = {(y, x) for y in range(r, r+rs) for x in range(c, c+cs)}
                check_cell_placement(slots, cell_boxes, used, coords, cell_box)
                slots.update(used)
                cell_boxes.append((coords, cell_box))
                text_regions.update(cell_regions)
                remaining_parts.difference_update((i, rc) for i in cell_regions)
                cells.append({
                    "cell_id": "dcell_" + canonical_hash([target, r, c])[7:31], "table_id": target,
                    "page_no": page_no, "row_index": r, "column_index": c, "rowspan": rs, "colspan": cs,
                    "text": value, "text_hash": sha256_uri(value), "is_header": row["is_header"],
                    "cell_value_state": CELL_SOURCE_VALUE if value else CELL_SOURCE_BLANK,
                    "bbox": source_bbox_from_page_image(cell_box, image), "bbox_space": geometry["bbox_space"],
                    "source_page_size": geometry["source_page_size"], "source": "manual_structure_repair",
                    "locator": f"table:{target};row:{r};col:{c}", "page_repair_regions": cell_regions,
                })
            nr, nc = max(y for y, _ in slots), max(x for _, x in slots)
            residual = [coverage[i]["text"] for i in ids if i not in text_regions]
            if (remaining_parts or len(slots) != nr * nc or not any(literal(c["text"]) for c in cells)
                    or literal("".join(residual)) != literal("".join(caption + footnote))):
                raise ReviewError("page_repair_table_matrix_unverified")
            for note in footnote:
                _check_whole_table_note(note, cells)
            from app.services.document_mineru_ir_service import assign_table_header_paths
            table = {
                **position, "table_id": target, "source_item_id": target, "source_item_ids": [target],
                "unit_kind": "table", "caption": caption, "footnote": footnote,
                "structure_status": "structured", "parser": "manual_structure_repair",
                "source_block_ids": [], "row_count": nr, "column_count": nc,
                "matrix_source_version": "v3", "header_rows_json": assign_table_header_paths(cells),
                "repair_id": "dsr_" + repair_hash.removeprefix("sha256:"), "repair_hash": repair_hash,
                "source_span_receipts": [ref], "table_asset_hash": canonical_hash(cells),
            }
            for other in ir.get("tables", []):
                if not _belongs(other, page_no):
                    continue
                other_box = structure_box(other, page_no, image, blocks.values(), source_items)
                if other_box is None or overlaps(bbox, other_box):
                    raise ReviewError("page_repair_structure_overlap")
            ir.setdefault("tables", []).append(table)
            ir.setdefault("table_cells", []).extend(cells)
        elif kind == "table_caption":
            if not text.strip():
                raise ReviewError("page_repair_structure_text_unverified")
            table["caption"] = [text]
        elif kind == "table_footnote":
            if not text.strip():
                raise ReviewError("page_repair_structure_text_unverified")
            witnesses = _note_anchor(table, cells, page_no, op, bbox, ir, coverage, regions, image, blocks, source_items)
            if op.get("move_note_from") is not None:
                source = _remove_unreviewed_note(ir, op["move_note_from"], text, page_no, base_tables)
                changes.add((kind, source))
            _table_footnote(table, cells, op, text, [coverage[i] for i in ids], ref, witnesses)
        else:
            old_bbox, _ = page_image_bbox(table, image)
            if old_bbox is None or not contains(old_bbox, bbox, tolerance=3):
                raise ReviewError("page_repair_structure_region_unverified")
            for cell in cells:
                cell_box, _ = page_image_bbox(cell, image)
                if cell_box is not None and not contains(bbox, cell_box, tolerance=3):
                    raise ReviewError("page_repair_structure_region_unverified")
            if not any(page_image_bbox(cell, image)[0] is not None for cell in cells):
                raise ReviewError("page_repair_structure_region_unverified")
            table.update(geometry)
        table.setdefault("page_repair_regions", []).append(ref)
        for key in ("source_block_ids", "footnote_block_ids", "caption_block_ids"):
            if key in table:
                table[key] = [value for value in table[key] if value not in consumed]
        table["table_asset_hash"] = canonical_hash(
            [table["table_id"], table.get("caption"), table.get("footnote"), table.get("bbox"),
             table.get("reviewed_table_notes"), cells])
    return aliases, changes, consumed
