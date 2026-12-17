"""Compare a source-page render with a Qwen read, RapidOCR and the active IR."""
from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher

from app.services.document_distillation_scope import canonical_hash
from app.services.document_page_repair_review import ReviewError, box_valid, contains, overlaps, union
from app.services.document_page_repair_structure import structure_box
from app.services.text_supplement_contract import page_image_bbox

METHOD = "page_checked_text/v1"
MODEL = "Qwen4-35B-A3B-NoThinking"
EVIDENCE_ERROR = "page_repair_checked_text_evidence_invalid"


def checked_literal(text):
    # Permit line wrapping. Keep spaces, width, punctuation and numeric symbols.
    return "".join(text.splitlines())


def old_units(current_units, render, source_items=()):
    from app.services.document_page_text_repair_service import VISUAL_KINDS, _block_order, _coordinates

    image = _coordinates(render)
    rows = []
    for block in sorted(current_units["blocks"], key=_block_order):
        if (block.get("text") or "").strip() and block.get("block_kind") not in VISUAL_KINDS:
            rows.append({"id": block["block_id"], "sha256": canonical_hash(block),
                         "text": block["text"], "bbox": page_image_bbox(block, image)[0]})
    table_boxes = {table["table_id"]: structure_box(table, render["page_no"], image,
                                                   current_units["blocks"], source_items)
                   for table in current_units.get("tables", [])}
    for cell in sorted(current_units["table_cells"], key=lambda item: (
            item.get("table_id") or "", item.get("row_index") or 0, item.get("column_index") or 0)):
        if (cell.get("text") or "").strip():
            cell_box = page_image_bbox(cell, image)[0]
            rows.append({"id": cell["cell_id"], "sha256": canonical_hash(cell), "text": cell["text"],
                         "bbox": cell_box or table_boxes.get(cell["table_id"]),
                         "box_scope": "cell" if cell_box else "table"})
    return rows


def _region_groups(regions, witnesses):
    """Connect image regions only through source boxes; retain even unwitnessed ink."""
    parent = list(range(len(regions)))

    def find(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    placements = []
    witnessed = set()
    for rows in witnesses:
        placed = []
        for row in rows:
            box = row["bbox"]
            hits = [i for i, region in enumerate(regions)
                    if box and overlaps(region["bbox"], box)
                    and contains(box, region["bbox"], tolerance=4)]
            if hits:
                witnessed.update(hits)
                for hit in hits[1:]:
                    parent[find(hit)] = find(hits[0])
                placed.append((hits[0], True))
            else:
                # Keep unlocated text in the comparison. A guessed location
                # must always receive an original-image decision.
                def distance(i):
                    area = regions[i]["bbox"]
                    return sum(abs((box[j] + box[j+2]) - (area[j] + area[j+2])) for j in (0, 1))

                nearest = min(range(len(regions)), key=distance) if box else None
                placed.append((nearest, False))
        placements.append(placed)

    # Keep residual strokes and rules reviewable at page scale. A crop
    # still lists every independently enumerated component it covers.
    tiles = {}
    for index, region in enumerate(regions):
        if index not in witnessed:
            box = region["bbox"]
            tile = (int((box[0] + box[2]) // 160), int((box[1] + box[3]) // 160))
            parent[index] = tiles.setdefault(tile, index)

    groups = {}
    for index, region in enumerate(regions):
        groups.setdefault(find(index), []).append(region)
    sources = []
    for rows, placed in zip(witnesses, placements, strict=True):
        grouped = defaultdict(list)
        for row, (index, located) in zip(rows, placed, strict=True):
            grouped[find(index) if index is not None else None].append((row, located))
        sources.append(grouped)
    return groups, sources


def _qwen_parts(rapid_parts, qwen):
    """Allocate all characters from the original read, including unmatched insertions."""
    rapid = "".join(rapid_parts)
    if not rapid:
        return [qwen, *[""] * (len(rapid_parts) - 1)]
    edits = iter(SequenceMatcher(None, rapid, qwen, autojunk=False).get_opcodes())
    edit = next(edits)
    parts = []
    start = end = boundary = 0
    for i, part in enumerate(rapid_parts):
        boundary += len(part)
        if i == len(rapid_parts) - 1:
            end = len(qwen)
        elif part:
            while boundary > edit[2]:
                edit = next(edits)
            _, low, high, left, right = edit
            end = left + (boundary - low) * (right - left) // (high - low)
        parts.append(qwen[start:end])
        start = end
    return parts


def differences(page):
    from app.services.document_page_repair_whole_page import UNKNOWN, checked_reader_output, reader_text

    try:
        evidence = page["checked_text"]
        render = page["render"]
        regions = page["image_layout"]["regions"]
        qwen = checked_literal(reader_text(checked_reader_output(evidence["qwen"], render)))
        ocr = evidence["rapidocr"]
        rapid = ocr["lines"]
        old = evidence["old_units"]
        if (not qwen or not regions or ocr["status"] != "complete" or ocr["render"] != render
                or not isinstance(ocr["engine_version"], str) or not ocr["engine_version"].strip()
                or not isinstance(rapid, list) or not rapid or not isinstance(old, list)
                or any(not box_valid(row["bbox"]) for row in rapid)
                or any(row["bbox"] is not None and not box_valid(row["bbox"]) for row in old)
                or any(not isinstance(row["text"], str) or not checked_literal(row["text"]).strip()
                       for row in [*rapid, *old])
                or len({row["id"] for row in old}) != len(old)):
            raise ValueError
        groups, (ocr_by_group, old_by_group) = _region_groups(regions, (rapid, old))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(EVIDENCE_ERROR) from exc

    # Use the adapter line order to build the RapidOCR stream within each
    # group. The groups start in independent image order.
    rapid_parts = ["".join(checked_literal(row["text"]) for row, _ in ocr_by_group[key]) for key in groups]
    qwen_parts = _qwen_parts(rapid_parts, qwen)
    result = []
    for (key, band), qwen_text, rapid_text in zip(groups.items(), qwen_parts, rapid_parts, strict=True):
        ocr_rows = ocr_by_group[key]
        old_rows = old_by_group[key]
        old_text = "".join(checked_literal(row["text"]) for row, _ in old_rows)
        reasons = []
        if not (qwen_text == rapid_text == old_text):
            reasons.append("text_differs")
        elif qwen_text and qwen.find(qwen_text) != qwen.rfind(qwen_text):
            # A full-page transcription supplies no independent box for a
            # repeated phrase. Text equality alone cannot select its occurrence.
            reasons.append("qwen_text_location_ambiguous")
        line_regions = [[region["region_id"] for region in band
                         if located and contains(line["bbox"], region["bbox"], tolerance=4)]
                        for line, located in ocr_rows]
        per_region = defaultdict(list)
        for (line, _), names in zip(ocr_rows, line_regions, strict=True):
            if len(names) == 1:
                per_region[names[0]].append(line["text"])
        if any(region.get("ink_kind") != "rule" and not any(
                region["region_id"] in names for names in line_regions) for region in band):
            reasons.append("ink_without_local_ocr")
        if (any(len(names) != 1 for names in line_regions)
                or any(len(values) != 1 for values in per_region.values())
                or any(region.get("ink_kind") != "rule" and region["region_id"] not in per_region
                       for region in band)):
            reasons.append("region_text_unresolved")
        region_texts = {name: values[0] for name, values in per_region.items() if len(values) == 1}
        if any(not located or row.get("box_scope") == "table" for row, located in [*ocr_rows, *old_rows]):
            reasons.append("source_box_unresolved")
        if any(UNKNOWN.search(value) for value in (qwen_text, rapid_text, old_text)):
            reasons.append("uncertain_read")
        result.append({"region_id": band[0]["region_id"], "region_ids": [row["region_id"] for row in band],
                       "bbox": union([row["bbox"] for row in band]), "qwen4": qwen_text,
                       "rapidocr": rapid_text, "old_ir": old_text,
                       "old_unit_ids": [row["id"] for row, _ in old_rows], "region_texts": region_texts,
                       "reasons": reasons})
    if old_by_group[None]:
        result.append({"region_id": "old-ir-unlocated", "region_ids": [], "bbox": [0, 0, 1000, 1000],
                       "qwen4": "", "rapidocr": "", "old_ir": "\n".join(row["text"] for row, _ in old_by_group[None]),
                       "old_unit_ids": [row["id"] for row, _ in old_by_group[None]], "region_texts": {},
                       "reasons": ["source_box_unresolved"]})
    return result


def verify_destinations(page):
    from app.services.document_page_repair_whole_page import UNKNOWN

    if page.get("structure_operations"):
        raise ReviewError("page_repair_checked_text_structure_change_unsupported")
    groups = differences(page)
    evidence = page["checked_text"]
    disputed = {row["region_id"]: row for row in groups if row["reasons"]}
    if evidence.get("differences") != list(disputed.values()):
        raise ReviewError("page_repair_checked_text_differences_changed")
    decisions = {}
    adjudications = evidence.get("adjudications")
    if not isinstance(adjudications, list):
        raise ReviewError("page_repair_checked_text_adjudication_invalid")
    for row in adjudications:
        try:
            key = row["region_id"]
            if (key in decisions or row["bbox"] != disputed[key]["bbox"]
                    or not isinstance(row["text"], str) or UNKNOWN.search(row["text"])
                    or not isinstance(row["reviewer"], str) or not row["reviewer"].strip()):
                raise ValueError
            per_region = row["region_texts"]
            if (not isinstance(per_region, dict) or per_region.keys() != set(disputed[key]["region_ids"])
                    or any(not isinstance(text, str) or UNKNOWN.search(text) for text in per_region.values())):
                raise ValueError
            decisions[key] = row
        except (KeyError, TypeError, ValueError) as exc:
            raise ReviewError("page_repair_checked_text_adjudication_invalid") from exc
    if decisions.keys() != disputed.keys():
        raise ReviewError("page_repair_checked_text_needs_adjudication")
    coverage = {row["region_id"]: row for row in page["coverage"]}
    for group in groups:
        rows = sorted((coverage[i] for i in group["region_ids"]), key=lambda row: row["order"])
        decision = decisions.get(group["region_id"])
        expected = decision["text"] if decision else group["qwen4"]
        by_region = decision["region_texts"] if decision else group["region_texts"]
        if ("".join(checked_literal(row["text"]) for row in rows) != checked_literal(expected)
                or any(checked_literal(row["text"]) != checked_literal(by_region.get(row["region_id"], ""))
                       for row in rows)):
            raise ReviewError("page_repair_checked_text_destination_changed")
    for draft in page["body_blocks"]:
        if checked_literal(draft["text"]) != "".join(
                checked_literal(coverage[i]["text"]) for i in draft["region_ids"]):
            raise ReviewError("page_repair_checked_text_destination_changed")
    return groups
