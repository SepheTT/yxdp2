"""Image-derived coverage and sealed image-only readings for page repair."""
from __future__ import annotations

import io
import math
import re
import unicodedata

from app.services.document_distillation_scope import canonical_hash, sha256_uri

VERSION = "page_text_repair/v2"
COVERAGE_VERSION = "page_image_regions/v2"
READ_VERSION = "page_image_read/v2"
RENDER_DPI = 300
KINDS = {"body", "protected_body", "header", "footer", "table", "table_note", "figure", "decoration"}
BLOCK_KINDS = {"heading", "paragraph", "list"}
HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")


class ReviewError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def box_valid(box):
    return (isinstance(box, list) and len(box) == 4
            and all(type(x) in (int, float) and math.isfinite(x) for x in box)
            and 0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000)


def contains(outer, inner, tolerance=0):
    return all(outer[i] - tolerance <= inner[i] and outer[i + 2] + tolerance >= inner[i + 2]
               for i in (0, 1))


def overlaps(a, b):
    return all(max(a[i], b[i]) < min(a[i+2], b[i+2]) for i in (0, 1))


def literal(text):
    # Only spacing and the Unicode fullwidth ASCII presentation differ here.
    return "".join(chr(ord(c) - 0xfee0) if 0xff01 <= ord(c) <= 0xff5e else c
                   for c in text if not c.isspace())


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _png(image):
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _inside_text_band(fragment, band):
    # Absorb detached strokes only when the full ink envelope already lies
    # inside a wider text band. This cannot grow the band across a cell or gutter.
    width, height = fragment[2] - fragment[0], fragment[3] - fragment[1]
    band_width, band_height = band[2] - band[0], band[3] - band[1]
    return (2 * height <= band_height and width <= 2 * band_height
            and band_width >= 3 * max(width, band_height) and contains(band, fragment))


def _image_bounds(image, box):
    return [math.floor(image.width * box[0] / 1000),
            math.floor(image.height * box[1] / 1000),
            math.ceil(image.width * box[2] / 1000),
            math.ceil(image.height * box[3] / 1000)]


def _marked_crop(image, context, box):
    from PIL import Image

    bounds = _image_bounds(image, context)
    target = _image_bounds(image, box)
    crop = image.crop(bounds)
    # Preserve the target pixels and tint only the context. No border crosses
    # the ink, including when successive row envelopes share an edge.
    tint = Image.new("RGB", crop.size, (185, 206, 255))
    marked = Image.blend(crop, tint, 0.5)
    x0, y0 = target[:2]
    origin_x, origin_y = bounds[:2]
    marked.paste(image.crop(target), (x0 - origin_x, y0 - origin_y))
    return _png(marked)


def image_regions(png):
    """Extract foreground bands without consulting OCR, draft, or IR."""
    layout, crops, _ = _image_regions(png)
    return layout, crops


def uncovered_ink(png, layout, boxes):
    """Use the same foreground pixels as the region ledger, including ruled lines."""
    residual = {}
    actual, _, _ = _image_regions(png, witnessed_boxes=boxes, residual=residual)
    if actual != layout:
        raise ReviewError("page_repair_image_layout_changed")
    return residual


def _image_regions(png, *, witnessed_boxes=(), residual=None):
    import cv2
    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(png)) as original:
        image = original.convert("RGB")
    plane = image.convert("L")
    plane.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
    grey = np.asarray(plane)
    height, width = grey.shape
    if min(height, width) < 25:
        raise ReviewError("page_repair_coverage_image_unavailable")
    # Local threshold sees faint ink in shaded scans. A fixed threshold also
    # keeps solid print and rules when their centres have no local contrast.
    local = cv2.adaptiveThreshold(grey, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                  cv2.THRESH_BINARY_INV, 25, 13)
    ink = ((local != 0) | (grey < 135)).astype(np.uint8)
    # Temporarily separate long rules so that joined table cells do not hide
    # the individual text lines or footnotes. Rules remain in the region ledger.
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, max(16, width // 12)), np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((max(16, height // 16), 1), np.uint8))
    rules = horizontal | vertical
    letters = ink & (1 - rules)
    bands = cv2.dilate(letters, np.ones((1, max(3, width // 90)), np.uint8))
    witnessed = None
    if residual is not None:
        witnessed = np.zeros((height, width), dtype=bool)
        for box in witnessed_boxes:
            x0, y0, x1, y1 = _image_bounds(plane, box)
            witnessed[y0:y1, x0:x1] = True
    evidence = []
    for mask, ink_layer, kind in ((bands, letters, "ink"), (rules, rules, "rule")):
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
        for label in range(1, count):
            x, y, w, h, _ = map(int, stats[label])
            component = (labels[y:y+h, x:x+w] == label) & (ink_layer[y:y+h, x:x+w] != 0)
            ys, xs = np.nonzero(component)
            if len(xs) < 2:
                continue
            box = [math.floor((x + xs.min()) * 1000 / width),
                   math.floor((y + ys.min()) * 1000 / height),
                   math.ceil((x + xs.max() + 1) * 1000 / width),
                   math.ceil((y + ys.max() + 1) * 1000 / height)]
            pixels = [x + int(xs.min()), y + int(ys.min()), x + int(xs.max()) + 1, y + int(ys.max()) + 1]
            remainder = None
            if witnessed is not None:
                outside = ~witnessed[y + ys, x + xs]
                rx, ry = x + xs[outside], y + ys[outside]
                if len(rx):
                    remainder = [math.floor(rx.min() * 1000 / width), math.floor(ry.min() * 1000 / height),
                                 math.ceil((rx.max() + 1) * 1000 / width),
                                 math.ceil((ry.max() + 1) * 1000 / height)]
            evidence.append((box, kind, pixels, remainder))
    ink_boxes = [pixels for _, kind, pixels, _ in evidence if kind == "ink"]
    evidence = [item for item in evidence
                if item[1] != "ink" or not any(_inside_text_band(item[2], band) for band in ink_boxes)]
    evidence.sort(key=lambda item: (item[0][1], item[0][0], item[0][3], item[0][2], item[1]))
    regions, crops, pixel_boxes = [], {}, {}
    for index, (box, kind, pixels, remainder) in enumerate(evidence, 1):
        region_id = f"r{index:04d}"
        # The minimum crop is derived from the image, and includes context on
        # both sides. A reader cannot shrink it via an approval.
        context = [max(0, box[0] - 14), max(0, box[1] - 12),
                   min(1000, box[2] + 14), min(1000, box[3] + 12)]
        crop = _marked_crop(image, context, box)
        regions.append({"region_id": region_id, "bbox": box, "crop_bbox": context,
                        "crop_sha256": sha256_uri(crop), "ink_kind": kind})
        crops[region_id] = crop
        pixel_boxes[region_id] = pixels
        if remainder is not None:
            residual[region_id] = remainder
    layout = {"version": COVERAGE_VERSION, "image_sha256": sha256_uri(png), "regions": regions}
    return layout, crops, pixel_boxes


def review_task(identity, page_no, layout):
    """Bind a whole-page proof to this source, page and region layout."""
    from app.services.document_page_repair_checked_text import LOCATION_VERSION

    if layout.get("version") == LOCATION_VERSION:
        return {"version": READ_VERSION, "source_sha256": identity["source_sha256"],
                "page_no": page_no, "layout_sha256": canonical_hash(layout)}
    return {"version": READ_VERSION, "source_sha256": identity["source_sha256"],
            "page_no": page_no, "layout_sha256": canonical_hash(layout),
            "regions": [{"region_id": row["region_id"], "bbox": row["bbox"],
                         "crop_bbox": row["crop_bbox"], "crop_sha256": row["crop_sha256"]}
                        for row in layout["regions"]]}


def _digest(value):
    return isinstance(value, str) and HASH.fullmatch(value) is not None


def _string(value):
    return isinstance(value, str) and bool(value.strip())


def _index(rows, expected, code):
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ReviewError(code)
    names = [row.get("region_id") for row in rows]
    if not all(_string(name) for name in names) or set(names) != set(expected) or len(names) != len(expected):
        raise ReviewError(code)
    return dict(zip(names, rows))


def check_page_review(identity, page, *, approval=None):
    from app.services.document_page_repair_checked_text import LOCATION_VERSION, METHOD

    checked = page.get("evidence_method") == METHOD
    layout = page.get("image_layout")
    if (not isinstance(layout, dict) or layout.get("version") != (LOCATION_VERSION if checked else COVERAGE_VERSION)
            or layout.get("image_sha256") != page["render"].get("image_sha256")
            or not _digest(layout.get("image_sha256")) or not isinstance(layout.get("regions"), list)):
        raise ReviewError("page_repair_image_layout_required")
    regions = {}
    for row in layout["regions"]:
        if (not isinstance(row, dict) or not _string(row.get("region_id"))
                or row["region_id"] in regions or not box_valid(row.get("bbox"))
                or not checked and (not box_valid(row.get("crop_bbox")) or not contains(row["crop_bbox"], row["bbox"])
                                    or not _digest(row.get("crop_sha256")))):
            raise ReviewError("page_repair_image_layout_invalid")
        regions[row["region_id"]] = row
    if not regions and not checked:
        raise ReviewError("page_repair_image_layout_empty")
    coverage = _index(page.get("coverage"), regions, "page_repair_image_coverage_incomplete")
    task = review_task(identity, page["page_no"], layout)
    if "read_receipts" in page:
        raise ReviewError("page_repair_reading_record_required")
    references = page.get("reading_record_sha256s")
    from app.services.document_page_repair_whole_page import check_sealed_approval

    check_sealed_approval(task, page, approval)
    conclusion = {"status": "agree", "task_sha256": canonical_hash(task),
                  "reading_record_sha256s": references,
                  "coverage_sha256": canonical_hash(page["coverage"])}
    if page.get("agreement") != conclusion:
        raise ReviewError("page_repair_agreement_required")
    check_page_destinations(page, coverage, regions)
    return coverage, regions


def check_page_destinations(page, coverage, regions):
    from app.services.document_page_repair_checked_text import METHOD

    checked = page.get("evidence_method") == METHOD
    kinds = KINDS | {"deferred", "unlocated"} if checked else KINDS
    orders = set()
    for row in coverage.values():
        kind, order = row.get("kind"), row.get("order")
        if (not _string(kind) or kind not in kinds or (row.get("target_id") is not None if kind == "unlocated" else not _string(row.get("target_id")))
                or not isinstance(row.get("text"), str) or not _string(row.get("column"))
                or type(order) is not int or order < 1 or order in orders
                or (kind in {"body", "protected_body", "header", "footer", "table_note"} and not _string(row["text"]))
                or (kind in {"table", "table_note", "figure"} and not _string(row.get("association")))):
            raise ReviewError("page_repair_region_destination_unverified")
        if kind in {"deferred", "unlocated"} and not _string(row.get("reason")):
            raise ReviewError("page_repair_region_destination_unverified")
        orders.add(order)
        if row["kind"] == "decoration" and (not _string(row.get("reason")) or literal(row["text"])):
            raise ReviewError("page_repair_region_destination_unverified")
    blocks = page.get("body_blocks")
    if not isinstance(blocks, list) or not all(isinstance(block, dict) for block in blocks):
        raise ReviewError("page_repair_body_blocks_required")
    used, names, prior_order = set(), set(), 0
    slot_orders = set()
    for block in blocks:
        ids, name = block.get("region_ids"), block.get("draft_id")
        if (not _string(name) or name in names or block.get("kind") not in BLOCK_KINDS
                or not isinstance(ids, list) or not ids or not all(_string(i) and i in regions for i in ids)
                or len(set(ids)) != len(ids) or used.intersection(ids)
                or not _string(block.get("text"))):
            raise ReviewError("page_repair_body_block_invalid")
        rows = [coverage[i] for i in ids]
        orders = [row["order"] for row in rows]
        # Each paragraph owns consecutive reading slots and one column.
        if (any(row["kind"] != "body" or row["target_id"] != name for row in rows)
                or len({row["column"] for row in rows}) != 1
                or orders != sorted(orders) or orders[0] <= prior_order
                or literal(block["text"]) != "".join(literal(row["text"]) for row in rows)
                or block.get("bbox") != union([regions[i]["bbox"] for i in ids])
                or type(block.get("page_order_index")) is not int or block["page_order_index"] < 0
                or block["page_order_index"] in slot_orders):
            raise ReviewError("page_repair_body_not_independently_read")
        prior_order = orders[-1]
        names.add(name)
        used.update(ids)
        slot_orders.add(block["page_order_index"])
    if used != {region_id for region_id, row in coverage.items() if row["kind"] == "body"}:
        raise ReviewError("page_repair_image_coverage_incomplete")
    if page.get("confirmed_text") != "\n\n".join(block["text"] for block in blocks):
        raise ReviewError("page_repair_body_not_independently_read")


def check_rendered_layout(png, page):
    expected, _, pixel_boxes = _image_regions(png)
    if page.get("image_layout") != expected:
        raise ReviewError("page_repair_image_layout_changed")
    return pixel_boxes


def regions_overlap(first, second, pixel_boxes):
    # Normalizing both envelopes outwards can introduce an overlap at a shared edge.
    if first["region_id"] in pixel_boxes and second["region_id"] in pixel_boxes:
        return overlaps(pixel_boxes[first["region_id"]], pixel_boxes[second["region_id"]])
    return overlaps(first["bbox"], second["bbox"])


def compare_coverage(layout, machine_rows, current_rows, *, historical_risk=False):
    """Require one fine-grained text witness from each path for every band."""
    reasons = []
    matched = []
    for region in layout["regions"]:
        box = region["bbox"]
        witnesses = []
        for source in (machine_rows, current_rows):
            matching = [(position, row) for position, row in enumerate(source) if box_valid(row.get("bbox"))
                        and contains(row["bbox"], box, tolerance=2)
                        and not any(other["region_id"] != region["region_id"]
                                    and contains(row["bbox"], other["bbox"], tolerance=2)
                                    for other in layout["regions"])]
            witnesses.append(matching)
        if any(len(matches) != 1 for matches in witnesses):
            reasons.append({"region_id": region["region_id"], "reason": "coverage_unverified"})
        else:
            (candidate_pos, candidate), (current_pos, current) = [matches[0] for matches in witnesses]
            if literal(candidate["text"]) != literal(current["text"]):
                reasons.append({"region_id": region["region_id"], "reason": "literal_disagreement"})
            elif candidate.get("column") and current.get("column") and candidate["column"] != current["column"]:
                reasons.append({"region_id": region["region_id"], "reason": "column_disagreement"})
            matched.append((candidate_pos, current_pos))
    if not reasons and len(matched) == len(layout["regions"]):
        in_current_order = [current for _, current in sorted(matched)]
        if in_current_order != sorted(set(in_current_order)):
            reasons.append({"reason": "reading_order_disagreement"})
    if historical_risk:
        reasons.append({"reason": "historical_risk"})
    if not layout["regions"]:
        return {"status": "no_body_candidate", "reasons": reasons}
    return {"status": "needs_image_review" if reasons else "compared_consistent", "reasons": reasons}


def native_lines(pdf, page_no):
    """Get visible line boxes in the rendered frame and infer a clear gutter."""
    import fitz

    page = pdf[page_no - 1]
    bounds = page.rect
    lines = []
    hidden = []
    dir_ambiguous = False
    for span in page.get_texttrace():
        if span.get("type") == 3 or span.get("opacity", 1) <= 0:
            hidden.append(fitz.Rect(span["bbox"]))
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            bbox = fitz.Rect(line["bbox"])
            if any((bbox & other).get_area() > bbox.get_area() / 2 for other in hidden):
                continue
            text = "".join(span["text"] for span in line["spans"]).strip()
            if not text or any(c == "�" or unicodedata.category(c) == "Co" for c in text):
                continue
            bbox = (bbox * page.rotation_matrix) & bounds
            if bbox.is_empty:
                continue
            box = [bbox.x0 * 1000 / bounds.width, bbox.y0 * 1000 / bounds.height,
                   bbox.x1 * 1000 / bounds.width, bbox.y1 * 1000 / bounds.height]
            lines.append({"bbox": [round(v, 3) for v in box], "text": text})
            direction = line.get("dir", (1, 0))
            dir_ambiguous |= page.rotation != 0 or abs(direction[0] - 1) > 0.02
    images = []
    for info in page.get_image_info():
        box = (fitz.Rect(info["bbox"]) * page.rotation_matrix) & bounds
        if not box.is_empty:
            images.append([box.x0 * 1000 / bounds.width, box.y0 * 1000 / bounds.height,
                           box.x1 * 1000 / bounds.width, box.y1 * 1000 / bounds.height])
    table_boxes = [(fitz.Rect(table.bbox) * page.rotation_matrix) & bounds
                   for table in page.find_tables().tables] if not dir_ambiguous else []
    for row in lines:
        box = row["bbox"]
        row["table_candidate"] = any(contains(
            [t.x0 * 1000 / bounds.width, t.y0 * 1000 / bounds.height,
             t.x1 * 1000 / bounds.width, t.y1 * 1000 / bounds.height], box, tolerance=2)
            for t in table_boxes)
    candidates = []
    for split in range(350, 651, 10):
        left = [r for r in lines if r["bbox"][2] <= split - 6 and not r["table_candidate"]]
        right = [r for r in lines if r["bbox"][0] >= split + 6 and not r["table_candidate"]]
        if len(left) >= 2 and len(right) >= 2:
            la, lb = min(r["bbox"][1] for r in left), max(r["bbox"][3] for r in left)
            ra, rb = min(r["bbox"][1] for r in right), max(r["bbox"][3] for r in right)
            if max(la, ra) < min(lb, rb):
                candidates.append((len(left) + len(right), -abs(split-500), split))
    gutter = max(candidates)[2] if candidates else None
    by_position = lambda row: (row["bbox"][1], row["bbox"][0])
    if gutter is None:
        for row in lines:
            row["column"] = "single"
        ordered = sorted(lines, key=by_position)
    else:
        ordered, left, right = [], [], []
        for row in sorted(lines, key=by_position):
            x0, _, x1, _ = row["bbox"]
            if x1 <= gutter:
                row["column"] = "left"
                left.append(row)
            elif x0 >= gutter:
                row["column"] = "right"
                right.append(row)
            else:
                row["column"] = "spanning"
                if any(other["bbox"][1] < row["bbox"][3] and
                       row["bbox"][1] < other["bbox"][3] for other in lines if other is not row):
                    dir_ambiguous = True
                ordered.extend(left + right + [row])
                left, right = [], []
        ordered.extend(left + right)
    total = sum(sum(c.isalnum() for c in row["text"]) for row in lines)
    full_image = any((b[2]-b[0]) * (b[3]-b[1]) >= 600_000 for b in images)
    only_margin = bool(lines) and all(r["bbox"][3] < 115 or r["bbox"][1] > 885 for r in lines)
    mode = ("scan" if not lines or full_image else
            "mixed" if hidden or images or total < 30 or only_margin else "native")
    return {"mode": mode, "lines": ordered if not full_image else [], "gutter": gutter,
            "reading_order_ambiguous": dir_ambiguous, "image_boxes": images}
