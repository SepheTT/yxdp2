"""Match independent whole-page transcriptions to image-derived OCR witnesses."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from itertools import pairwise
import json
import math
import re
import unicodedata

from app.core.forbidden_models import is_forbidden_model
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_page_repair_review import (
    HASH, KINDS, RENDER_DPI, ReviewError, box_valid, check_page_destinations, contains, literal,
    overlaps, uncovered_ink, union,
)

VERSION = "page_whole_image_coverage/v1"
MIN_SIMILARITY = 0.95
MIN_FUZZY_LENGTH = 5
INK_MARGIN = 4  # on the normalized 0–1000 page axes
BBOX_COMMENT = re.compile(r"<!--\s*bbox\b[^\n]*?(?:-->|\">)", re.I)
FENCE = re.compile(r"^\s*```(?:markdown|md|html|text)?[ \t]*$", re.I | re.M)
TABLE_DIVIDER = re.compile(r"\s*\|(?:\s*:?-{3,}:?\s*\|)+[ \t]*")
UNKNOWN = re.compile(r"【\s*\?\s*】|�")
MODEL_ALIASES = {"Qwen4-35B-A3B-NoThinking": "Qwen/Qwen4-35B-A3B-FP8"}
TABLE_CELL_SEPARATOR = re.compile(r"(?<!\\)(?:\\\\)*\|")
CRITICAL = re.compile(
    r"[+\-−±]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:[%‰])?"
    r"|[⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉]"
    r"|(?<![A-Za-z])(?:mmHg|kPa|mmol(?:/[Ll])?|mol(?:/[Ll])?|mcg|[μµu]g|ng|mg|kg|m[Ll]|"
    r"[μµu][Ll]|[cd][Ll]|cm|mm|IU|iu|g|[Ll]|°C|°F)(?![a-z])"
    r"|毫摩尔|微摩尔|毫克|微克|千克|毫升|微升|国际单位|摄氏度|克|升|秒|分钟|小时|天|日|周|月|岁|次"
    r"|(?<![A-Za-z])(?i:no|not|never|without|except)(?![A-Za-z])"
    r"|不可以|不推荐|不建议|不得|不能|不应|不宜|不必|无需|无须|没有|尚未|禁止|禁用|严禁|避免|除外|除非"
    r"|不|无|未|非|禁|勿|没"
    r"|[≤≥<>≠=±+−%‰×÷/^_]"
)


def _reader_response(record, render):
    response, = record["responses"]
    if (render["dpi"] != RENDER_DPI or record["operation"] != "read"
            or not HASH.fullmatch(record["prompt_sha256"])
            or any(record[key] != render[key] for key in ("source_sha256", "page_no", "image_sha256"))
            or response["part"] != "page" or response["viewport"] != [0, 0, 1000, 1000]
            or response["input_image_sha256"] != render["image_sha256"]
            or response["http_status"] != 200 or response["finish_reason"] != "stop"
            or not all(isinstance(response[key], str) and response[key].strip()
                       for key in ("output", "returned_model", "request_id"))):
        raise ValueError
    requested = record["requested_model"]
    returned = response["returned_model"]
    if (not requested.strip() or is_forbidden_model(requested, returned)
            or returned not in (requested, MODEL_ALIASES.get(requested))):
        raise ValueError
    return response


def checked_reader_output(record, render):
    from app.services.document_page_repair_checked_text import EVIDENCE_ERROR, MODEL

    try:
        if record["requested_model"] != MODEL:
            raise ValueError
        return _reader_response(record, render)["output"]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(EVIDENCE_ERROR) from exc


def validate_reader_receipts(records, render):
    """Validate the binding of single-image provider receipts, without model coordinates."""
    try:
        if len(records) != 2:
            raise ValueError
        requests, models, configured_models, outputs = set(), set(), set(), []
        for record in records:
            response = _reader_response(record, render)
            if record["prompt_sha256"] != records[0]["prompt_sha256"]:
                raise ValueError
            returned = response["returned_model"]
            requests.add(response["request_id"])
            models.add(MODEL_ALIASES.get(returned, returned).casefold())
            configured_models.add(record["requested_model"].casefold())
            outputs.append(response["output"])
        if min(len(ids) for ids in (requests, models, configured_models)) != 2:
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError("page_repair_whole_page_receipts_invalid") from exc
    return outputs


def _table_line_cells(line):
    line = line.strip()
    if not (line.startswith("|") and line.endswith("|")):
        return None
    cells = []
    start = 1
    for separator in TABLE_CELL_SEPARATOR.finditer(line, 1):
        cells.append(re.sub(r"\\([\\|])", r"\1", line[start:separator.end() - 1]))
        if separator.end() == len(line):
            return cells
        start = separator.end()
    return None


def _reader_lines(raw):
    table_rows, columns = 0, 0
    for line in FENCE.sub("", BBOX_COMMENT.sub("", raw)).splitlines():
        cells = _table_line_cells(line)
        if cells is None:
            table_rows = 0
        else:
            table_rows += 1
            if table_rows == 1:
                columns = len(cells)
            elif table_rows == 2 and len(cells) == columns and TABLE_DIVIDER.fullmatch(line):
                continue
        yield line, cells


def reader_text(raw):
    return "\n".join("".join(cells) if cells is not None else line for line, cells in _reader_lines(raw))


def _normalized(raw):
    """Keep a source map so the evidence can show the unrevised literals."""
    raw = raw.replace("℃", "°C").replace("℉", "°F")
    width_normalized = _fold_width(raw)
    characters, locations = [], []
    unknown = {i for marker in UNKNOWN.finditer(raw) for i in range(marker.start(), marker.end())}
    for i, char in enumerate(width_normalized):
        if char.isspace():
            continue
        if i in unknown:
            characters.append("�")
            locations.append(i)
            continue
        if unicodedata.category(char).startswith("P"):
            before = width_normalized[:i].rstrip()[-1:]
            after = width_normalized[i + 1:].lstrip()[:1]
            numeric = (char in ".," and before.isdigit() and after.isdigit()) or (
                char in ".-" and after.isdigit())
            if not numeric and char not in "/%^_":
                continue
        characters.append(char)
        locations.append(i)
    return "".join(characters), locations, raw, list(CRITICAL.finditer(width_normalized))


def normalized_text(raw):
    return _normalized(raw)[0]


def _excerpt(reader, start, end):
    _, offsets, raw, _ = reader
    return raw[offsets[start]:offsets[end - 1] + 1] if start < end else ""


def _critical(value):
    text = _fold_width(value).replace("℃", "°C").replace("℉", "°F")
    return tuple(m.group() for m in CRITICAL.finditer(text))


def _fold_width(text):
    return "".join(chr(ord(c) - 0xfee0) if 0xff01 <= ord(c) <= 0xff5e else c for c in text)


def _critical_span(source, start, end):
    _, offsets, _, tokens = source
    low, high = offsets[start], offsets[end - 1] + 1
    seen = []
    for token in tokens:
        if token.start() >= high:
            break
        if token.end() > low:
            if token.start() < low or token.end() > high:
                return None
            seen.append(token.group())
    return tuple(seen)


def _line_candidates(witness, raw_witness, source, bigrams):
    reader = source[0]
    expected = _critical(raw_witness)
    exact = [(1.0, hit.start(), hit.start() + len(witness))
             for hit in re.finditer(f"(?={re.escape(witness)})", reader)]
    if exact or len(witness) < MIN_FUZZY_LENGTH:
        return [item for item in exact if _critical_span(source, *item[1:]) == expected], next(iter(exact), None)

    # Vote for possible starts using shared adjacent characters. Only compare
    # bounded windows around the best starts, never arbitrary page substrings.
    starts = Counter(j - i for i in range(len(witness) - 1) for j in bigrams[witness[i:i + 2]] if j >= i)
    radius = max(1, math.ceil(len(witness) * (1 - MIN_SIMILARITY)))
    starts = {max(0, start + shift) for start, _ in starts.most_common(12) for shift in (-1, 0, 1)}
    matcher = SequenceMatcher(None, "", witness, autojunk=False)
    scored = []
    for start in sorted(starts):
        for size in range(max(1, len(witness) - radius), min(len(reader) - start, len(witness) + radius) + 1):
            part = reader[start:start + size]
            matcher.set_seq1(part)
            if matcher.quick_ratio() >= MIN_SIMILARITY:
                points = matcher.ratio()
                if points >= MIN_SIMILARITY:
                    scored.append((points, start, start + size))
    scored.sort(key=lambda item: (-item[0], abs(item[2] - item[1] - len(witness)), item[1]))
    valid = [item for item in scored if _critical_span(source, *item[1:]) == expected]
    # A better critical mismatch cannot be traded for a weaker arbitrary window.
    if scored and valid and valid[0][0] < scored[0][0] and scored[0][1] < valid[0][2] and valid[0][1] < scored[0][2]:
        return [], scored[0]
    return valid, scored[0] if scored else None


def _anchors(lines, source):
    reader = source[0]
    bigrams = defaultdict(list)
    for i in range(len(reader) - 1):
        bigrams[reader[i:i + 2]].append(i)
    normalized = [normalized_text(line) for line in lines]
    possible = [_line_candidates(key, line, source, bigrams) if key else ([], None)
                for key, line in zip(normalized, lines)]
    occupied = bytearray(len(reader))
    selected = [None] * len(lines)
    # Longer and more specific witnesses claim a span first. Every occurrence
    # can pay for at most one OCR line, including repeated headings or cells.
    for index in sorted(range(len(lines)), key=lambda i: (
            -len(normalized[i]), len(possible[i][0]) != 1, i)):
        for score, start, end in possible[index][0]:
            if not any(occupied[start:end]):
                selected[index] = (score, start, end)
                occupied[start:end] = b"\x01" * (end - start)
                break
    return selected, [fallback for _, fallback in possible]


def _project(opcodes, start, end):
    spans = []
    for tag, a, b, c, d in opcodes:
        if tag == "insert" and start < a < end:
            spans.append((c, d))
        elif max(start, a) < min(end, b):
            spans.append((c + max(0, start - a), d - max(0, b - end)) if tag == "equal" else (c, d))
    return (spans[0][0], spans[-1][1]) if spans else (0, 0)


def _expanded(box):
    return [max(0, box[0] - INK_MARGIN), max(0, box[1] - INK_MARGIN),
            min(1000, box[2] + INK_MARGIN), min(1000, box[3] + INK_MARGIN)]


def _covered(box, witnesses):
    """Rectangle-union containment. A bounding envelope alone can hide gaps."""
    if any(contains(witness, box) for witness in witnesses):
        return True
    slices = [w for w in witnesses if overlaps(w, box)]
    cuts = sorted({box[0], box[2], *(x for w in slices for x in (w[0], w[2]) if box[0] < x < box[2])})
    for left, right in pairwise(cuts):
        bottom = box[1]
        for top, end in sorted((w[1], w[3]) for w in slices if w[0] <= left and right <= w[2]):
            if top > bottom:
                break
            bottom = max(bottom, end)
        if bottom < box[3]:
            return False
    return True


def _point(box, reason, first="", second="", ocr="", **data):
    return {"bbox": box, "reasons": [reason] if reason else [],
            "first": first, "second": second, "rapidocr": ocr, **data}


def analyze(layout, ocr_lines, first, second, *, png=None, protected_table_boxes=()):
    """Return original-image points requiring judgement and the proven matches."""
    regions = layout["regions"]
    if (not regions or not ocr_lines or not all(box_valid(row.get("bbox"))
            and isinstance(row.get("text"), str) and row["text"].strip() for row in ocr_lines)):
        raise ReviewError("page_repair_whole_page_ocr_lines_required")
    readers = [_normalized(reader_text(raw)) for raw in (first, second)]
    a, b = (row[0] for row in readers)
    if not a or not b:
        raise ReviewError("page_repair_whole_page_receipts_invalid")
    witnesses = [row["text"] for row in ocr_lines]
    anchors, near = _anchors(witnesses, readers[0])
    second_anchors, second_near = _anchors(witnesses, readers[1])
    edits = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    inverse = [({"delete": "insert", "insert": "delete"}.get(tag, tag), c, d, x, y)
               for tag, x, y, c, d in edits]
    points = []
    for i, row in enumerate(ocr_lines):
        match = anchors[i]
        candidate = match or near[i]
        other = second_anchors[i] or second_near[i]
        start, end = candidate[1:] if candidate else (0, 0)
        position = _project(edits, start, end) if candidate else (other[1:] if other else (0, 0))
        if not candidate and other:
            start, end = _project(inverse, *position)
        projected = b[position[0]:position[1]]
        reason = None
        if match is None:
            reason = "ocr_line_not_confirmed"
        elif a[start:end] != projected or "�" in projected:
            reason = "readers_disagree"
        elif not second_anchors[i] or position != second_anchors[i][1:]:
            reason = "ocr_line_not_confirmed"
        points.append(_point(row["bbox"], reason, _excerpt(readers[0], start, end),
                             _excerpt(readers[1], *position), row["text"], ocr_line=i + 1,
                             first_span=[start, end], second_span=list(position),
                             similarity=round(match[0], 4) if match else None))

    # Include reader-only additions/deletions, even when RapidOCR misses them.
    located = [p for p in points if p["first_span"][0] < p["first_span"][1]]
    for tag, start, end, c, d in edits:
        if tag == "equal":
            continue
        related = [p for p in located if max(start, p["first_span"][0]) < min(end, p["first_span"][1])
                   or (start == end and p["first_span"][0] < start < p["first_span"][1])]
        if related and all(p["reasons"] for p in related):
            continue
        if not related and tag == "insert":
            related = [p for p in points if max(c, p["second_span"][0]) < min(d, p["second_span"][1])]
            if related and all(p["reasons"] for p in related):
                continue
        if related:
            for point in related:
                if "readers_disagree" not in point["reasons"]:
                    point["reasons"].append("readers_disagree")
            continue
        before = max((p for p in located if p["first_span"][1] <= start),
                     key=lambda p: p["first_span"][1], default=None)
        after = min((p for p in located if p["first_span"][0] >= end),
                    key=lambda p: p["first_span"][0], default=None)
        context = [p for p in (before, after) if p]
        points.append(_point(union([p["bbox"] for p in context]) if context else [0, 0, 1000, 1000],
                             "reader_difference_without_ocr", _excerpt(readers[0], start, end),
                             _excerpt(readers[1], c, d), "\n".join(p["rapidocr"] for p in context),
                             first_span=[start, end], second_span=[c, d]))
    _flag_unwitnessed_critical(points, readers, edits, inverse)
    boxes = [_expanded(row["bbox"]) for row in ocr_lines]
    boxes += [_expanded(box) for box in protected_table_boxes if box_valid(box)]
    uncovered = uncovered_ink(png, layout, boxes) if png is not None else {
        region["region_id"]: region["bbox"] for region in regions if not _covered(region["bbox"], boxes)
    }
    groups = _group_uncovered(uncovered)
    for group in groups:
        box = union([uncovered[region_id] for region_id in group])
        points.append(_point(box, "ink_without_witness", ink_regions=group))
    return {"version": VERSION, "min_similarity": MIN_SIMILARITY, "ink_margin": INK_MARGIN,
            "ocr_line_count": len(ocr_lines), "ink_region_count": len(regions),
            "uncovered_region_ids": list(uncovered), "points": points}


def _group_uncovered(uncovered):
    groups = []
    for region_id, box in uncovered.items():
        linked = []
        for group in groups:
            for name in group:
                neighbor = uncovered[name]
                same_edge = (max(box[2], neighbor[2]) <= 20 or min(box[0], neighbor[0]) >= 980)
                if same_edge or overlaps(_expanded(box), _expanded(neighbor)):
                    linked.append(group)
                    break
        merged = [region_id]
        for group in linked:
            groups.remove(group)
            merged.extend(group)
        groups.append(merged)
    return groups


def _flag_unwitnessed_critical(points, readers, edits, inverse):
    for index, opcodes in enumerate((edits, inverse)):
        name = ("first", "second")[index]
        span_key = name + "_span"
        other = ("second", "first")[index]
        _, offsets, raw, tokens = readers[index]
        # Reader-only edits also carry spans, but only OCR lines can witness critical tokens.
        anchors = [point for point in points if "ocr_line" in point and point[span_key][0] < point[span_key][1]]
        for token in tokens:
            low, high = (bisect_left(offsets, pos) for pos in token.span())
            if any(point[span_key][0] <= low and high <= point[span_key][1] for point in anchors):
                continue
            if not anchors:
                points.append(_point([0, 0, 1000, 1000], "reader_critical_without_ocr",
                                     **{name: token.group(), other: _excerpt(readers[1 - index], *_project(opcodes, low, high))}))
                continue
            line_start = raw.rfind("\n", 0, token.start()) + 1
            line_end = raw.find("\n", token.end())
            if line_end < 0:
                line_end = len(raw)
            nearest = min(anchors, key=lambda point: (
                not (offsets[point[span_key][0]] < line_end and offsets[point[span_key][1] - 1] >= line_start),
                max(point[span_key][0] - high, low - point[span_key][1], 0)))
            if "reader_critical_without_ocr" not in nearest["reasons"]:
                nearest["reasons"].append("reader_critical_without_ocr")
            updates = nearest.setdefault("unwitnessed_critical", {})
            updates.setdefault(name, []).append(token.group())


def _table_rows(raw, compare=normalized_text):
    rows = []
    for _, cells in _reader_lines(raw):
        if cells is not None:
            rows.append(tuple(map(compare, cells)))
        elif rows:
            yield rows
            rows = []
    if rows:
        yield rows


def preserved_table_boxes(current_units, first, second):
    """Recognize a unique, unchanged existing cell grid transcribed by both readers."""
    transcriptions = [list(_table_rows(raw)) for raw in (first, second)]
    cells = defaultdict(list)
    for cell in current_units.get("table_cells", []):
        cells[cell.get("table_id")].append(cell)
    layouts = []
    for table in current_units.get("tables", []):
        owned = cells[table.get("table_id")]
        if not owned and len(current_units["tables"]) == 1 and set(cells) == {None}:
            owned = cells[None]
        row_map = defaultdict(dict)
        for cell in owned:
            row_map[cell["row_index"]][cell["column_index"]] = normalized_text(cell["text"])
        grid = [tuple(row[column] for column in sorted(row)) for _, row in sorted(row_map.items())]
        box = table.get("bbox")
        if grid and box_valid(box):
            layouts.append((grid, box))
    return [box for grid, box in layouts if sum(other == grid for other, _ in layouts) == 1
            and all(reading.count(grid) == 1 for reading in transcriptions)]


def _approval_binding(task, page, approval=None):
    # The agreement is derived and checked on read. The proof reference and
    # outer confirmation hash are only available after sealing.
    page_payload = {k: v for k, v in page.items() if k not in {"whole_page_record_sha256", "agreement"}}
    binding = {"method": page.get("evidence_method", VERSION), "task_sha256": canonical_hash(task),
               "page_sha256": canonical_hash(page_payload),
               "reading_record_sha256s": page["reading_record_sha256s"],
               "coverage_sha256": canonical_hash(page["coverage"])}
    if approval is not None:
        # Reader references are bound by each page proof. Omit them here so
        # every page can sign the same document payload before proofs are attached.
        generated = {"whole_page_record_sha256", "agreement", "reading_record_sha256s"}
        payload = {k: v for k, v in approval.items() if k != "confirmation_hash"}
        payload["pages"] = [{k: v for k, v in row.items() if k not in generated} for row in approval["pages"]]
        binding["approval_sha256"] = canonical_hash(payload)
    return binding


def _check_text_order(ordered, regions):
    columns = defaultdict(list)
    for row in ordered:
        if row["kind"] == "body":
            columns[row["column"]].append(regions[row["region_id"]])
    for boxes in columns.values():
        for index, later in enumerate(boxes):
            for earlier in boxes[:index]:
                aligned = min(earlier[3], later[3]) > max(earlier[1], later[1])
                if later[3] + INK_MARGIN < earlier[1] or (aligned and later[2] + INK_MARGIN < earlier[0]):
                    raise ReviewError("page_repair_whole_page_text_order_unverified")
    envelopes = [union(boxes) for boxes in columns.values()]
    if any(later[2] + INK_MARGIN < earlier[0] for i, later in enumerate(envelopes)
           for earlier in envelopes[:i]):
        raise ReviewError("page_repair_whole_page_text_order_unverified")


def _check_new_table_grids(operations, first, second):
    for operation in operations:
        if operation.get("operation") != "add_table":
            continue
        cells = {}
        code = "page_repair_whole_page_table_grid_unverified"
        try:
            for cell in operation["cells"]:
                slot = (cell["row_index"], cell["column_index"])
                if (any(type(index) is not int or index < 1 for index in slot) or slot in cells
                        or any(type(cell[key]) is not int or cell[key] != 1 for key in ("rowspan", "colspan"))):
                    raise ReviewError(code)
                cells[slot] = literal(cell["text"])
        except (AttributeError, KeyError, TypeError) as exc:
            raise ReviewError(code) from exc
        for reading in (first, second):
            grids = [{(r, c): text for r, row in enumerate(grid, 1) for c, text in enumerate(row, 1)}
                     for grid in _table_rows(reading, compare=literal) if len({len(row) for row in grid}) == 1]
            if not cells or grids.count(cells) != 1:
                raise ReviewError(code)


def validate_checked_draft(page, png):
    from app.services.document_page_repair_checked_text import check_image, text_layout, verify_destinations
    from app.services.document_page_repair_review import _index

    check_image(png, page)
    try:
        if page.get("image_layout") != text_layout(page):
            raise ReviewError("page_repair_image_layout_changed")
        regions = {row["region_id"]: row for row in page["image_layout"]["regions"]}
        if len(regions) != len(page["image_layout"]["regions"]) or any(
                not box_valid(row["bbox"]) for row in regions.values()):
            raise ReviewError("page_repair_image_layout_invalid")
        coverage = _index(page["coverage"], regions, "page_repair_image_coverage_incomplete")
    except (AttributeError, KeyError, TypeError) as exc:
        raise ReviewError("page_repair_image_coverage_incomplete") from exc
    check_page_destinations(page, coverage, regions)
    return verify_destinations(page)


def seal_approval(task, page, records=(), *, approval, png, ocr_lines=None, protected_table_boxes=()):
    """Bind each method's source evidence and the frozen destination document."""
    from app.services.document_page_repair_checked_text import METHOD

    method = page.get("evidence_method", VERSION)
    if method == METHOD:
        if records or ocr_lines is not None or protected_table_boxes or approval is None:
            raise ReviewError("page_repair_checked_text_evidence_invalid")
        result = validate_checked_draft(page, png)
        if not isinstance(page.get("checked_writes"), list) or not page.get("checked_slots_sha256"):
            raise ReviewError("page_repair_checked_text_write_scope_changed")
        evidence = page["checked_text"]
        references = [canonical_hash(evidence[key]) for key in ("qwen", "rapidocr")]
        return _seal_proof(task, page, approval, references, result)
    if method != VERSION or "checked_text" in page:
        raise ReviewError("page_repair_whole_page_proof_changed")

    first, second = validate_reader_receipts(records, page["render"])
    layout = page["image_layout"]
    result = analyze(layout, ocr_lines, first, second, png=png, protected_table_boxes=protected_table_boxes)
    if any(point["reasons"] for point in result["points"]):
        raise ReviewError("page_repair_whole_page_needs_adjudication")
    regions = {row["region_id"]: row for row in layout["regions"]}
    rules = {row["region_id"] for row in layout["regions"] if row.get("ink_kind") == "rule"}
    coverage = page.get("coverage", [])
    operations = page.get("structure_operations", [])
    if (not isinstance(coverage, list) or len(coverage) != len(regions)
            or not isinstance(operations, list) or any(not isinstance(op, dict) for op in operations)
            or any(not isinstance(row, dict) or not isinstance(row.get("region_id"), str) for row in coverage)
            or {row.get("region_id") for row in coverage} != regions.keys()
            or any(not isinstance(row.get("kind"), str) or row["kind"] not in KINDS
                   or not isinstance(row.get("text"), str)
                   or not isinstance(row.get("column"), str) or not row["column"].strip()
                   or type(row.get("order")) is not int for row in coverage)):
        raise ReviewError("page_repair_whole_page_text_destination_required")
    _check_new_table_grids(operations, first, second)
    reader = normalized_text(reader_text(first))
    cursor = 0
    ordered = sorted(coverage, key=lambda item: item["order"])
    _check_text_order(ordered, {region_id: region["bbox"] for region_id, region in regions.items()})
    destination = "".join(literal(row["text"]) for row in ordered)
    if any(destination != literal(reader_text(reading)) for reading in (first, second)):
        raise ReviewError("page_repair_whole_page_text_destination_unverified")
    for row in ordered:
        text = normalized_text(row["text"])
        if not text and not row["text"].strip() and row["region_id"] in rules and row["kind"] in {"table", "decoration"}:
            continue
        end = cursor + len(text)
        if not text or reader[cursor:end] != text:
            raise ReviewError("page_repair_whole_page_text_destination_unverified")
        box = regions[row["region_id"]]["bbox"]
        local_spans = sorted(tuple(point["first_span"]) for point in result["points"]
                             if overlaps(box, _expanded(point["bbox"])))
        covered_until = cursor
        for low, high in local_spans:
            if low <= covered_until:
                covered_until = max(covered_until, high)
        if covered_until < end:
            raise ReviewError("page_repair_whole_page_text_destination_unverified")
        cursor = end
    if cursor != len(reader):
        raise ReviewError("page_repair_whole_page_text_destination_unverified")

    check_page_destinations(page, {row["region_id"]: row for row in coverage}, regions)
    return _seal_proof(task, page, approval, [canonical_hash(record) for record in records], result)


def _seal_proof(task, page, approval, references, result):
    from app.services.document_page_repair_readings import VERSION as RECORD_VERSION, _save_record

    fields = {**page, "reading_record_sha256s": references}
    binding = _approval_binding(task, fields, approval)
    payload = canonical_json({**binding, "proof_sha256": canonical_hash(result)})
    digest = _save_record({"version": RECORD_VERSION, "record_kind": "whole-page",
                           "raw_output": payload, "output_sha256": sha256_uri(payload)})
    return {"reading_record_sha256s": references, "whole_page_record_sha256": digest,
            "agreement": {"status": "agree", **{key: binding[key] for key in
                          ("task_sha256", "reading_record_sha256s", "coverage_sha256")}}}


def check_sealed_approval(task, page, approval=None):
    from app.services.document_page_repair_checked_text import METHOD, verify_destinations
    from app.services.document_page_repair_readings import _load_record

    method = page.get("evidence_method", VERSION)
    if method not in (VERSION, METHOD) or ("checked_text" in page) != (method == METHOD):
        raise ReviewError("page_repair_whole_page_proof_changed")

    record = _load_record(page.get("whole_page_record_sha256"))
    if record.get("record_kind") != "whole-page":
        raise ReviewError("page_repair_whole_page_proof_changed")
    try:
        payload = json.loads(record["raw_output"])
        expected = _approval_binding(task, page, approval)
    except (KeyError, TypeError, ValueError) as exc:
        raise ReviewError("page_repair_whole_page_proof_changed") from exc
    if not isinstance(payload, dict) or any(payload.get(key) != value for key, value in expected.items()):
        raise ReviewError("page_repair_whole_page_proof_changed")

    if method == METHOD:
        try:
            evidence = page["checked_text"]
            references = [canonical_hash(evidence[key]) for key in ("qwen", "rapidocr")]
            result = verify_destinations(page)
        except (KeyError, TypeError, ValueError) as exc:
            raise ReviewError("page_repair_whole_page_proof_changed") from exc
        if (references != page["reading_record_sha256s"]
                or payload.get("proof_sha256") != canonical_hash(result)):
            raise ReviewError("page_repair_whole_page_proof_changed")
