"""Prepare and verify a page draft against two text readings and its active IR."""
from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher

from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_page_repair_review import ReviewError, box_valid, union
from app.services.document_page_repair_structure import structure_box
from app.services.document_page_repair_text_alignment import SUP, Corpus, Part, alignment_tokens, criticals, normalize, units
from app.services.text_supplement_contract import page_image_bbox

METHOD = "page_checked_text/v2"
LOCATION_VERSION = "checked_text_locations/v1"
MODEL = "Qwen4-35B-A3B-NoThinking"
EVIDENCE_ERROR = "page_repair_checked_text_evidence_invalid"
ADJUDICATION_ERROR = "page_repair_checked_text_adjudication_invalid"
CONTEXT = 20
ADJACENT = 4
OCR_AGENT = "RapidOCR"
PLAIN_FOOTNOTES = "plain_footnotes/v1"
_PLAIN_LETTERS = {char: value for char, value in SUP.items() if chr(value).isalpha()}
_RAISED_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_LATEX_FOOTNOTE = re.compile(r"\$?\^(?:\{([a-h]{1,2})\}|([a-h])(?![a-zA-Z]))\$?")
_FOOTNOTE_DELIMITER = re.compile(r"\$([a-h]{1,2})\$|(?<=[a-h])\$(?![\w$])|\$(?=[a-h]{1,2}(?![a-zA-Z0-9]))")


def checked_literal(text):
    return "".join(text.splitlines())


def old_units(current_units, render, source_items=()):
    from app.services.document_page_text_repair_service import VISUAL_KINDS, _block_order, _coordinates

    image = _coordinates(render)
    page_no = render["page_no"]
    blocks = current_units["blocks"]
    ordered = []
    for block in blocks:
        if (block.get("text") or "").strip() and block.get("block_kind") not in VISUAL_KINDS:
            ordered.append((_block_order(block), [{
                "id": block["block_id"], "sha256": canonical_hash(block),
                "text": block["text"], "bbox": page_image_bbox(block, image)[0],
            }]))
    cells = defaultdict(list)
    for cell in current_units.get("table_cells", []):
        if (cell.get("text") or "").strip():
            cells[cell["table_id"]].append(cell)
    for table in current_units.get("tables", []):
        identifier = table["table_id"]
        table_box = structure_box(table, page_no, image, blocks, source_items)
        page_orders = table.get("page_order_index_by_page") or {}
        order = page_orders.get(str(page_no), page_orders.get(page_no, _block_order(table)))
        rows = []
        for cell in sorted(cells.pop(identifier, []), key=lambda item: (item["row_index"], item["column_index"])):
            box = page_image_bbox(cell, image)[0]
            rows.append({"id": cell["cell_id"], "sha256": canonical_hash(cell), "text": cell["text"],
                         "bbox": box or table_box, "box_scope": "cell" if box else "table"})
        ordered.append((order, rows))
    if cells:
        raise ReviewError(EVIDENCE_ERROR)
    return [row for _, rows in sorted(ordered, key=lambda item: item[0]) for row in rows]


def _page_readings(page):
    from app.services.document_page_repair_whole_page import checked_reader_output

    try:
        evidence = page["checked_text"]
        render = page["render"]
        qwen = checked_reader_output(evidence["qwen"], render)
        ocr = evidence["rapidocr"]
        rapid, old = ocr["lines"], evidence["old_units"]
        if (ocr["status"] != "complete" or ocr["render"] != render
                or not isinstance(ocr["engine_version"], str) or not ocr["engine_version"].strip()
                or not isinstance(rapid, list) or not rapid or not isinstance(old, list)
                or any(not box_valid(row["bbox"]) for row in rapid)
                or any(row["bbox"] is not None and not box_valid(row["bbox"]) for row in old)
                or any(not isinstance(row["text"], str) or not row["text"].strip() for row in [*rapid, *old])
                or len({row["id"] for row in old}) != len(old)):
            raise ValueError
    except ReviewError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(EVIDENCE_ERROR) from exc
    old_stream = Corpus([Part(row["text"], row["id"]) for row in old])
    new_stream = units(qwen)
    if not new_stream.key:
        raise ReviewError(EVIDENCE_ERROR)
    return old_stream, new_stream, rapid


def _edit_spans(old, new):
    old_tokens, old_spans = alignment_tokens(old)
    new_tokens, new_spans = alignment_tokens(new)
    pending = None
    for tag, a, b, c, d in SequenceMatcher(None, old_tokens, new_tokens, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        start = old_spans[a][0] if a < len(old_spans) else len(old)
        end = old_spans[b - 1][1] if b > a else start
        left = new_spans[c][0] if c < len(new_spans) else len(new)
        right = new_spans[d - 1][1] if d > c else left
        if pending and start - pending[1] <= ADJACENT and left - pending[3] <= ADJACENT:
            pending = (pending[0], end, pending[2], right)
        else:
            if pending:
                yield pending
            pending = (start, end, left, right)
    if pending:
        yield pending


def _line_links(lines, corpus, *, coverage=False):
    """Assign occurrences once, using the census thresholds for OCR lookup."""
    candidates = []
    for index, row in enumerate(lines, 1):
        key = normalize(row["text"])[0]
        width = len(key)
        minimum = (.94 if width >= 6 else 1) if coverage else (
            .74 if width >= 9 else .78 if width >= 6 else 1)
        hits = corpus.hits(key, minimum)
        if coverage:
            hits = [hit for hit in hits if criticals(key) == criticals(corpus.key[hit.start:hit.end])]
        if hits:
            candidates.append((index, key, hits))

    links = {}
    used = bytearray(len(corpus.key))
    for index, key, hits in sorted(candidates, key=lambda item: (len(item[2]) > 1, -item[2][0].score, -len(item[1]))):
        available = [hit for hit in hits if sum(used[hit.start:hit.end]) <= .15 * (hit.end - hit.start)]
        if not available:
            continue
        if not coverage and len(hits) > 1:
            box = lines[index - 1]["bbox"]
            neighbors = [hit for other, (hit, _) in links.items()
                         if abs(lines[other - 1]["bbox"][1] - box[1]) < 50
                         and abs(lines[other - 1]["bbox"][0] - box[0]) < 240]
            # Arbitrary duplicate occurrences are usable for line counts, but
            # cannot identify the original line for a vote or crop.
            if not neighbors:
                continue
            available.sort(key=lambda hit: min(abs(other.start - hit.start) for other in neighbors))
            if min(abs(other.start - available[0].start) for other in neighbors) >= 150:
                continue
        hit = available[0]
        used[hit.start:hit.end] = b"\1" * (hit.end - hit.start)
        links[index] = (hit, key)
    return links


def _ocr_support(stream, links, start, end):
    evidence, covered = set(), set()
    for index, (hit, key) in links.items():
        if not (hit.start < end and start < hit.end if start < end else hit.start < start < hit.end):
            continue
        edits = SequenceMatcher(None, stream.key[hit.start:hit.end], key, autojunk=False).get_opcodes()
        local_start, local_end = start - hit.start, end - hit.start
        if start == end:
            if any(tag == "equal" and a < local_start < b for tag, a, b, _, _ in edits):
                covered.add(start)
                evidence.add(index)
        elif not any(tag != "equal" and (max(a, local_start) < min(b, local_end)
                     or (a == b and local_start <= a <= local_end)) for tag, a, b, _, _ in edits):
            covered.update(range(max(start, hit.start), min(end, hit.end)))
            evidence.add(index)
    return evidence if len(covered) == max(1, end - start) else set()


def _ocr_location(links, start, end):
    overlapping = {index for index, (hit, _) in links.items()
                   if hit.start < end and start < hit.end or start == end and hit.start < start < hit.end}
    if overlapping:
        return overlapping, set()
    before = [(hit.end, index) for index, (hit, _) in links.items() if 0 <= start - hit.end <= CONTEXT]
    after = [(hit.start, index) for index, (hit, _) in links.items() if 0 <= hit.start - end <= CONTEXT]
    return set(), ({max(before)[1]} if before else set()) | ({min(after)[1]} if after else set())


def _line_reference(lines, indices):
    return [{"line": index, "bbox": lines[index - 1]["bbox"], "text": lines[index - 1]["text"]}
            for index in sorted(indices)]


def _difference_rows(old, new, lines):
    old_links = _line_links(lines, old)
    new_links = _line_links(lines, new)
    old_raw, old_offsets = old.raw_and_offsets()
    new_raw, new_offsets = new.raw_and_offsets()
    for number, (a, b, c, d) in enumerate(_edit_spans(old.key, new.key), 1):
        support_old = _ocr_support(old, old_links, a, b)
        support_new = _ocr_support(new, new_links, c, d)
        old_local, old_anchors = _ocr_location(old_links, a, b)
        new_local, new_anchors = _ocr_location(new_links, c, d)
        vote = "pending"
        if bool(support_old) != bool(support_new):
            vote = "keep_old" if support_old else "candidate_new"
        if "�" in old.key[a:b] + new.key[c:d]:
            vote = "pending"
        local = support_old | support_new | old_local | new_local
        anchors = old_anchors | new_anchors if not local else set()
        locations = _line_reference(lines, local or anchors)
        yield {
            "id": f"d{number:04d}", "kind": "difference", "vote": vote,
            "old_span": [a, b], "qwen_span": [c, d],
            "old_unit_ids": [part.identity for part in old.details_by_span(
                a if a < b else max(0, a - 1), b if a < b else b + 1)],
            "old_ir": old_raw[old_offsets[a][0]:old_offsets[b - 1][1]] if a < b else "",
            "qwen4": new_raw[new_offsets[c][0]:new_offsets[d - 1][1]] if c < d else "",
            "old_context": [old.excerpt(max(0, a - CONTEXT), a), old.excerpt(b, b + CONTEXT)],
            "qwen_context": [new.excerpt(max(0, c - CONTEXT), c), new.excerpt(d, d + CONTEXT)],
            "rapidocr_lines": locations,
            "location_basis": "ocr_line" if local else "neighboring_ocr_line" if anchors else "page",
            "bbox": union([row["bbox"] for row in locations]) if locations else None,
            "supports_old": sorted(support_old), "supports_new": sorted(support_new),
        }


def _default_decision(row, lines):
    new = row["vote"] == "candidate_new"
    indices = row["supports_new"] if new else row["supports_old"]
    return {"id": row["id"], "reviewer": OCR_AGENT, "text": row["qwen4"] if new else row["old_ir"],
            "basis": _line_reference(lines, indices)}


def _apply_differences(old, differences, decisions):
    raw, offsets = old.raw_and_offsets()
    pieces = []
    cursor = 0
    for row in differences:
        a, b = row["old_span"]
        decision = decisions.get(row["id"])
        if decision is None or checked_literal(decision["text"]) == checked_literal(row["old_ir"]):
            continue
        start = offsets[a][0] if a < len(offsets) else len(raw)
        end = offsets[b - 1][1] if a < b else start
        if start < cursor:
            raise ReviewError(ADJUDICATION_ERROR)
        pieces.extend((raw[cursor:start], decision["text"]))
        cursor = end
    return "".join([*pieces, raw[cursor:]])


def _format_checked_text(text, style):
    if style is None:
        return text
    if style != PLAIN_FOOTNOTES:
        raise ReviewError(ADJUDICATION_ERROR)
    text = _LATEX_FOOTNOTE.sub(lambda match: match[1] or match[2], text)
    text = _FOOTNOTE_DELIMITER.sub(lambda match: match[1] or "", text)
    text = re.sub(r"\\times\b", "×", text)
    text = re.sub(r"\^\{(\d+)\}", lambda match: match[1].translate(_RAISED_DIGITS), text)
    text = re.sub(r"_\{\\mathrm\{([\w/,]+)\}\}", r"\1", text)
    # A replacement of the variable inside \left(...\right. can leave the invisible delimiter behind.
    text = re.sub(r"\\([A-Z][a-zA-Z0-9,]*)\.(?=[\u3400-\u9fff])", r"(\1", text)
    return text.translate(_PLAIN_LETTERS)


def apply_reviewed_adjudications(page, reviews, *, reviewer, verified_ids=(), plain_numeric_footnotes=()):
    """Join external decisions to the frozen pending differences and source boxes."""
    evidence = page["checked_text"]
    _, _, lines = _page_readings(page)
    pending = {row["id"]: row for row in evidence["differences"] if row["vote"] == "pending"}
    verified_ids = set(verified_ids)
    plain_numeric_footnotes = set(plain_numeric_footnotes)
    decisions = []
    seen = set()
    try:
        automated = {row["id"]: row for row in evidence["adjudications"]}
        if (not isinstance(reviewer, str) or not reviewer.strip() or reviewer == OCR_AGENT
                or len(automated) != len(evidence["adjudications"])
                or automated.keys() != {row["id"] for row in evidence["differences"] if row["id"] not in pending}
                or any(row["reviewer"] != OCR_AGENT for row in automated.values())):
            raise ValueError
        for review in reviews:
            identifier = review["id"]
            row = pending[identifier]
            choice = review["choice"]
            if identifier in seen or choice not in ("qwen4", "old", "custom", "unclear"):
                raise ValueError
            seen.add(identifier)
            text = row["old_ir"] if choice in ("old", "unclear") else review["text"]
            if choice == "qwen4" and normalize(text)[0] != normalize(row["qwen4"])[0]:
                raise ValueError
            if identifier in plain_numeric_footnotes and choice in ("qwen4", "custom"):
                text = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]", lambda match: match[0].translate(SUP), text)
            basis = _review_basis(review["basis"], row, lines)
            decision = {"id": identifier, "reviewer": reviewer, "choice": choice, "text": text, "basis": basis,
                        "note": review["note"]}
            if text != review["text"]:
                decision["submitted_text"] = review["text"]
            if identifier in verified_ids:
                decision["verified_by"] = "main-session-verified"
            _check_decision(decision, lines)
            decisions.append(decision)
        if seen != pending.keys() or not (verified_ids | plain_numeric_footnotes) <= seen:
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(ADJUDICATION_ERROR) from exc
    return [*evidence["adjudications"], *decisions]


def _review_basis(basis, row, lines):
    references = []
    if not isinstance(basis, str):
        raise ValueError
    for value in basis.split(","):
        value = value.strip()
        if value == "crop":
            references.append({"bbox": row["bbox"]})
            continue
        start, separator, end = value.partition("-")
        first, last = int(start), int(end if separator else start)
        if not 1 <= first <= last <= len(lines):
            raise ValueError
        references.extend(_line_reference(lines, range(first, last + 1)))
    return references


def _missing_lines(lines, final):
    corpus = Corpus([Part(line) for line in final.splitlines()])
    return set(range(1, len(lines) + 1)) - _line_links(lines, corpus, coverage=True).keys()


def _omission(lines, number):
    line = _line_reference(lines, [number])[0]
    return {"id": f"l{number:04d}", "kind": "missing_line", "vote": "pending",
            "bbox": line["bbox"], "rapidocr_lines": [line], "location_basis": "ocr_line"}


def prepare_evidence(page):
    return _prepare(*_page_readings(page))


def _prepare(old, new, lines):
    differences = list(_difference_rows(old, new, lines))
    defaults = [_default_decision(row, lines) for row in differences if row["vote"] != "pending"]
    provisional = _apply_differences(old, differences, {row["id"]: row for row in defaults})
    omissions = [_omission(lines, number) for number in sorted(_missing_lines(lines, provisional))]
    return differences, omissions, defaults


def _check_decision(row, lines):
    from app.services.document_page_repair_whole_page import UNKNOWN

    if (not isinstance(row["text"], str) or UNKNOWN.search(row["text"])
            or not isinstance(row["reviewer"], str) or not row["reviewer"].strip()
            or not isinstance(row["basis"], list) or not row["basis"]):
        raise ValueError
    for item in row["basis"]:
        if not box_valid(item["bbox"]):
            raise ValueError
        if "line" in item:
            number = item["line"]
            if type(number) is not int or not 1 <= number <= len(lines) or item != _line_reference(lines, [number])[0]:
                raise ValueError


def _verify_line_dispositions(rows, lines, final):
    by_id = {}
    inserts = {}
    covered_ranges = []
    try:
        for row in rows:
            _check_decision(row, lines)
            identifier = row["id"]
            number = int(identifier[1:])
            if (identifier != f"l{number:04d}" or not 1 <= number <= len(lines) or number in by_id
                    or row["reviewer"] == OCR_AGENT
                    or _line_reference(lines, [number])[0] not in row["basis"]
                    or row["action"] not in ("insert", "dismiss", "covered")):
                raise ValueError
            if row["action"] == "insert":
                position = row["offset"]
                if (type(position) is not int or not 0 <= position <= len(final) or position in inserts
                        or not normalize(row["text"])[0]):
                    raise ValueError
                inserts[position] = row["text"]
            elif row["action"] == "dismiss":
                if row["text"] or not isinstance(row["reason"], str) or not row["reason"].strip():
                    raise ValueError
            else:
                position = row["offset"]
                end = position + len(row["text"]) if type(position) is int else 0
                if (not normalize(row["text"])[0] or type(position) is not int or position < 0
                        or final[position:end] != row["text"]
                        or any(max(position, low) < min(end, high) for low, high in covered_ranges)):
                    raise ValueError
                covered_ranges.append((position, end))
            by_id[number] = row
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(ADJUDICATION_ERROR) from exc

    for position, text in sorted(inserts.items(), reverse=True):
        if any(low < position < high for low, high in covered_ranges):
            raise ReviewError(ADJUDICATION_ERROR)
        final = final[:position] + text + final[position:]
    if not _missing_lines(lines, final).issubset(by_id):
        raise ReviewError("page_repair_checked_text_ocr_line_undisposed")
    return final


def text_layout(page):
    return {"version": LOCATION_VERSION, "image_sha256": page["render"]["image_sha256"],
            "regions": [{"region_id": row["region_id"], "bbox": row["bbox"]} for row in page["coverage"]]}


def check_image(png, page):
    if sha256_uri(png) != page["render"]["image_sha256"]:
        raise ReviewError("page_repair_image_layout_changed")


def verify_destinations(page):
    from app.services.document_page_repair_whole_page import UNKNOWN

    if page.get("structure_operations"):
        raise ReviewError("page_repair_checked_text_structure_change_unsupported")
    evidence = page["checked_text"]
    old, new, lines = _page_readings(page)
    differences, omissions, defaults = _prepare(old, new, lines)
    if evidence.get("differences") != differences or evidence.get("omissions") != omissions:
        raise ReviewError("page_repair_checked_text_differences_changed")
    expected = {row["id"] for row in differences}
    automated = {row["id"]: row for row in defaults}
    decisions = {}
    try:
        for row in evidence["adjudications"]:
            _check_decision(row, lines)
            identifier = row["id"]
            if (identifier in decisions or identifier not in expected
                    or row["reviewer"] == OCR_AGENT and row != automated.get(identifier)):
                raise ValueError
            decisions[identifier] = row
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(ADJUDICATION_ERROR) from exc
    if decisions.keys() != expected:
        raise ReviewError("page_repair_checked_text_needs_adjudication")
    if not isinstance(evidence.get("line_adjudications"), list):
        raise ReviewError(ADJUDICATION_ERROR)
    for row in differences:
        decision = decisions[row["id"]]
        if decision.get("choice") == "unclear" and decision["text"] != row["old_ir"]:
            raise ReviewError(ADJUDICATION_ERROR)
    final = _format_checked_text(_apply_differences(old, differences, decisions), evidence.get("text_format"))
    final = _verify_line_dispositions(evidence["line_adjudications"], lines, final)
    actual = "\n".join(row["text"] for row in sorted(page["coverage"], key=lambda row: row["order"]))
    if UNKNOWN.search(actual) or checked_literal(actual) != checked_literal(final):
        raise ReviewError("page_repair_checked_text_destination_changed")
    coverage = {row["region_id"]: row["text"] for row in page["coverage"]}
    for block in page["body_blocks"]:
        if checked_literal(block["text"]) != "".join(checked_literal(coverage[i]) for i in block["region_ids"]):
            raise ReviewError("page_repair_checked_text_destination_changed")
    return {"differences": differences, "omissions": omissions, "final_text": actual}
