"""Prepare and verify a page draft against two text readings and its active IR."""
from __future__ import annotations

import json
import re
import unicodedata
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
SPLICE_ERROR = "page_repair_checked_text_splice_invalid"
CONTEXT = 20
ADJACENT = 4
SPLICE_CONTEXT = 10
OCR_AGENT = "RapidOCR"
PLAIN_FOOTNOTES = "plain_footnotes/v1"
_PLAIN_LETTERS = {char: value for char, value in SUP.items() if chr(value).isalpha()}
_RAISED_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_LATEX_FOOTNOTE = re.compile(r"\$?\^(?:\{([a-h]{1,2})\}|([a-h])(?![a-zA-Z]))\$?")
_FOOTNOTE_DELIMITER = re.compile(r"\$([a-h]{1,2})\$|(?<=[a-h])\$(?![\w$])|\$(?=[a-h]{1,2}(?![a-zA-Z0-9]))")
_SPLICE_ARTIFACT = re.compile(
    r"□|�|【\s*[?？]\s*】|\\[A-Za-z]+|[\^_]\{|\$[^\s$]*\$|\$(?!\d)"
    r"|`|[，。、；：,.!?！？;]{2,}|(?m:^[ \t]*[，。、；：,;]+[ \t]*$)")
_DELIMITERS = {"(": ")", "（": "）", "[": "]", "［": "］", "【": "】", "{": "}"}


class SpliceReviewError(ReviewError):
    def __init__(self, findings):
        super().__init__(SPLICE_ERROR)
        self.findings = findings


def checked_literal(text):
    return "".join(text.splitlines())


def page_adjudication_id(row):
    return f"proof:{row['proof_entry']}"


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


def _gap(raw, offsets, position):
    left = offsets[position - 1][1] if position else 0
    right = offsets[position][0] if position < len(offsets) else len(raw)
    return left, right, raw[left:right]


def _edge_text(old, new, text, *, leading, preserve_break):
    # Preserve a visual row break when the reader flattened the table to spaces.
    gap = old if old.strip() == new.strip() and (preserve_break or "\n" not in new or "\n" in old) else new
    edge = text.lstrip()[:1] if leading else text.rstrip()[-1:]
    if edge and unicodedata.category(edge).startswith(("P", "S")):
        # A reviewed literal may already include the delimiter that normalized
        # alignment treated as context. Give that occurrence one owner.
        edge_gap = gap.rstrip() if leading else gap.lstrip()
        marker = edge_gap[-1:] if leading else edge_gap[:1]
        if marker and unicodedata.normalize("NFKC", edge) == unicodedata.normalize("NFKC", marker):
            gap = gap[:len(edge_gap) - 1] + gap[len(edge_gap):] if leading else (
                gap[:len(gap) - len(edge_gap)] + edge_gap[1:])
    return gap


def _paired_suffix(old, new, old_left, new_right, b, d):
    # An insertion may move the opening delimiter to the other side of the
    # inserted token. Keep both halves of the literal from the same reading.
    old_close = _DELIMITERS.get(old_left.strip())
    new_close = _DELIMITERS.get(new_right.strip())
    if not old_close or not new_close or old_close == new_close:
        return None
    raw, offsets = old
    new_raw, new_offsets = new
    old_start = offsets[b][0] if b < len(offsets) else len(raw)
    new_start = new_offsets[d][0] if d < len(new_offsets) else len(new_raw)
    old_end = raw.find(old_close, old_start, old_start + SPLICE_CONTEXT)
    new_end = new_raw.find(new_close, new_start, new_start + SPLICE_CONTEXT)
    if min(old_end, new_end) < 0 or raw[old_start:old_end] != new_raw[new_start:new_end]:
        return None
    return old_end + 1, new_raw[new_start:new_end + 1]


def _custom_overlap(text, raw, new_raw, row, start, end, new_start, new_end):
    for size in range(SPLICE_CONTEXT, 0, -1):
        prefix = raw[max(0, start - size):start]
        if (len(prefix) == size and prefix.strip() and prefix == new_raw[max(0, new_start - size):new_start]
                and text.startswith(prefix) and not row["qwen4"].startswith(prefix)):
            start -= size
            break
    for size in range(SPLICE_CONTEXT, 0, -1):
        suffix = raw[end:end + size]
        if (len(suffix) == size and suffix.strip() and suffix == new_raw[new_end:new_end + size]
                and text.endswith(suffix) and not row["qwen4"].endswith(suffix)):
            end += size
            break
    return start, end


def _apply_differences(old, new, differences, decisions):
    raw, offsets = old.raw_and_offsets()
    new_raw, new_offsets = new.raw_and_offsets()
    pieces = []
    cursor = 0
    for row in differences:
        a, b = row["old_span"]
        c, d = row["qwen_span"]
        decision = decisions.get(row["id"])
        if decision is None or checked_literal(decision["text"]) == checked_literal(row["old_ir"]):
            continue
        start, old_start, old_left = _gap(raw, offsets, a)
        _, end, old_right = _gap(raw, offsets, b)
        new_start, _, new_left = _gap(new_raw, new_offsets, c)
        _, new_end, new_right = _gap(new_raw, new_offsets, d)
        if a == b:
            old_right = ""
        if c == d:
            new_right = ""
        text = decision["text"]
        custom = decision.get("choice", "custom") == "custom" and decision["reviewer"] != OCR_AGENT
        if custom:
            start, end = _custom_overlap(text, raw, new_raw, row, start, end, new_start, new_end)
            # These are reader presentation delimiters adjacent to the replaced
            # token. The adjudicated literal supplies its own presentation.
            new_left = new_left.replace("`", "")
            if re.search(r"[\^_]\{", row["qwen4"]):
                new_left = new_left.replace("$", "")
                new_right = new_right.replace("$", "")
        if start < cursor <= old_start:
            # The edit on the other side of this gap already supplied it.
            start, old_left, new_left = cursor, "", ""
        if start < cursor:
            raise ReviewError(ADJUDICATION_ERROR)
        left = _edge_text(old_left, new_left, text, leading=True, preserve_break=a != b)
        right = _edge_text(old_right, new_right, text, leading=False, preserve_break=a != b)
        existing_left = raw[max(cursor, start - SPLICE_CONTEXT):start] + left
        close = _DELIMITERS.get(existing_left.rstrip()[-1:])
        if close and old_right.strip() == close and not right.strip() and close not in text:
            # A reader can stop partway into a field. Its voted interior does
            # not own a closing delimiter that pairs with retained context.
            right = old_right
        if a == b and (suffix := _paired_suffix((raw, offsets), (new_raw, new_offsets), old_left, new_right, b, d)):
            end, literal = suffix
            right += literal
        pieces.extend(piece for piece in (raw[cursor:start], left, text, right) if piece)
        cursor = end
    pieces.append(raw[cursor:])
    boundaries, position = [], 0
    for piece in pieces[:-1]:
        position += len(piece)
        boundaries.append(position)
    return "".join(pieces), boundaries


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
    return text.translate(_PLAIN_LETTERS)


def splice_findings(text, boundaries):
    findings = {}
    artifacts = list(_SPLICE_ARTIFACT.finditer(text))
    for boundary in sorted(set(boundaries)):
        start, end = max(0, boundary - SPLICE_CONTEXT), min(len(text), boundary + SPLICE_CONTEXT)
        window = text[start:end]
        matches = [(match.start(), match[0], "artifact") for match in artifacts
                   if match.start() < end and start < match.end()]
        left, right = text[start:boundary], text[boundary:end]
        for size in range(min(len(left), len(right)), 0, -1):
            repeated = right[:size]
            if (left.endswith(repeated) and repeated.isalpha()
                    and (size > 1 or "\u3400" <= repeated <= "\u9fff")):
                matches.append((boundary - size, repeated * 2, "repeat"))
                break
        for offset, literal, kind in matches:
            findings.setdefault((offset, literal, kind), {
                "offset": offset, "kind": kind, "text": literal, "boundary": boundary, "context": window})
    return list(findings.values())


def assemble_checked_text(old, new, differences, decisions, style):
    raw, boundaries = _apply_differences(old, new, differences, decisions)
    final = _format_checked_text(raw, style)
    if final != raw:
        # Transfer joins through the declared display convention. The draft is
        # still built solely from source ranges and explicit decisions.
        offsets = []
        for _, a, b, c, d in SequenceMatcher(None, raw, final, autojunk=False).get_opcodes():
            offsets.extend(c + min(offset - a, d - c) for offset in boundaries if a <= offset < b)
        if len(raw) in boundaries:
            offsets.append(len(final))
        boundaries = offsets
    return final, splice_findings(final, boundaries)


def _require_clean_splices(findings):
    if findings:
        raise SpliceReviewError(findings)


def _proof_entries(page, evidence):
    proof = evidence.get("page_proof")
    if proof is None:
        return []
    # Keep the raw proof with the approval so replay can verify the exact bytes
    # even after the authoring directory is moved.
    path = proof["path"]
    content = proof["content"]
    if (not isinstance(path, str) or not path.strip() or "\x00" in path
            or not isinstance(content, str) or sha256_uri(content) != proof["sha256"]
            or proof["image_sha256"] != page["render"]["image_sha256"]):
        raise ValueError
    entries = json.loads(content)
    if (not isinstance(entries, list) or not entries or any(
            entry["type"] not in {"wrong", "missing", "unclear"}
            or not isinstance(entry["where"], str) or not entry["where"].strip() for entry in entries)):
        raise ValueError
    return entries


def _proof_entry(entries, row):
    index = row["proof_entry"]
    if type(index) is not int or not 0 <= index < len(entries) or row["reviewer"] == OCR_AGENT:
        raise ValueError
    return entries[index]


def apply_page_proof(page, draft, lines):
    """Replay image-backed character ranges against the assembled page draft."""
    evidence = page["checked_text"]
    try:
        entries = _proof_entries(page, evidence)
        rows = evidence.get("page_adjudications", [])
        if not isinstance(rows, list):
            raise ValueError
        used = set()
        for row in evidence["adjudications"]:
            if "proof_entry" in row:
                entry = _proof_entry(entries, row)
                if (entry["type"] == "unclear") != (row.get("choice") == "unclear"):
                    raise ValueError
                used.add(row["proof_entry"])
        for row in evidence["line_adjudications"]:
            if "proof_entry" in row:
                _proof_entry(entries, row)
        pieces, joins = [], []
        cursor = length = 0
        for row in rows:
            _check_decision(row, lines)
            entry = _proof_entry(entries, row)
            start, end = row["span"]
            before, after = row["before"], row["text"]
            if (type(start) is not int or type(end) is not int or not cursor <= start < end <= len(draft)
                    or draft[start:end] != before
                    or (entry["type"] == "unclear") != (before == after)):
                raise ValueError
            used.add(row["proof_entry"])
            unchanged = draft[cursor:start]
            pieces.extend((unchanged, after))
            length += len(unchanged)
            if before != after:
                joins.extend((length, length + len(after)))
            length += len(after)
            cursor = end
        if len(used) != len(entries):
            raise ValueError
        pieces.append(draft[cursor:])
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise ReviewError(ADJUDICATION_ERROR) from exc
    final = "".join(pieces)
    return final, splice_findings(final, joins)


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
    provisional, _ = _apply_differences(old, new, differences, {row["id"]: row for row in defaults})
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
        _require_clean_splices(splice_findings(final, [position, position + len(text)]))
    if not _missing_lines(lines, final).issubset(by_id):
        raise ReviewError("page_repair_checked_text_ocr_line_undisposed")
    return final


def text_layout(page):
    return {"version": LOCATION_VERSION, "image_sha256": page["render"]["image_sha256"],
            "regions": [{"region_id": row["region_id"], "bbox": row["bbox"]} for row in page["coverage"]]}


def check_image(png, page):
    if sha256_uri(png) != page["render"]["image_sha256"]:
        raise ReviewError("page_repair_image_layout_changed")
    from io import BytesIO

    from PIL import Image

    from app.services.document_page_repair_review import _png

    for row in cell_adjudications(page).values():
        if "crop" not in row:
            continue
        crop = row["crop"]
        with Image.open(BytesIO(png)) as image:
            x0, y0, x1, y1 = crop["bbox"]
            if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height
                    and sha256_uri(_png(image.crop((x0, y0, x1, y1)))) == crop["sha256"]):
                raise ReviewError(ADJUDICATION_ERROR)


def cell_adjudications(page):
    rows = page["checked_text"].get("cell_adjudications", [])
    basic = {"cell_id", "cell_sha256"}
    result = {}
    proof_entries = set()
    structure = "page_repair_active_table_requires_structure_repair"
    if not isinstance(rows, list):
        raise ReviewError(ADJUDICATION_ERROR)
    for row in rows:
        if not isinstance(row, dict):
            raise ReviewError(ADJUDICATION_ERROR)
        if set(row) - basic - {"proof_entry", "crop", "text", "reviewer"}:
            raise ReviewError(structure)
        identifier = row.get("cell_id")
        if not isinstance(identifier, str) or not identifier or identifier in result:
            raise ReviewError(ADJUDICATION_ERROR)
        if set(row) == basic | {"proof_entry"}:
            entry = row["proof_entry"]
            if type(entry) is not int or entry < 0 or entry in proof_entries:
                raise ReviewError(ADJUDICATION_ERROR)
            proof_entries.add(entry)
        elif set(row) == basic | {"crop", "text", "reviewer"}:
            crop = row["crop"]
            if (not isinstance(crop, dict) or set(crop) != {"bbox", "sha256", "image_sha256"}
                    or not isinstance(crop["bbox"], list) or len(crop["bbox"]) != 4
                    or any(type(value) is not int for value in crop["bbox"])
                    or crop["image_sha256"] != page["render"]["image_sha256"]
                    or not isinstance(row["reviewer"], str) or not row["reviewer"].strip()
                    or row["reviewer"] == OCR_AGENT or not isinstance(row["text"], str)):
                raise ReviewError(ADJUDICATION_ERROR)
        else:
            raise ReviewError(ADJUDICATION_ERROR)
        result[identifier] = row
    return result


def cell_adjudication_text(page, decision):
    """Resolve the exact reviewed cell literal and its parent-image location."""
    if "crop" in decision:
        crop = decision["crop"]
        width, height = page["render"]["width"], page["render"]["height"]
        x0, y0, x1, y1 = crop["bbox"]
        return decision["text"], [[1000 * x0 / width, 1000 * y0 / height,
                                   1000 * x1 / width, 1000 * y1 / height]]
    evidence = page["checked_text"]
    number = decision["proof_entry"]
    entries = _proof_entries(page, evidence)
    matches = [row for row in evidence.get("page_adjudications", []) if row["proof_entry"] == number]
    if (number >= len(entries) or len(matches) != 1 or entries[number]["type"] != "wrong"
            or entries[number].get("image_text") != matches[0]["text"]):
        raise ReviewError(ADJUDICATION_ERROR)
    adjudication = matches[0]
    return adjudication["text"], [basis["bbox"] for basis in adjudication["basis"]]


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
    final, findings = assemble_checked_text(old, new, differences, decisions, evidence.get("text_format"))
    _require_clean_splices(findings)
    final, findings = apply_page_proof(page, final, lines)
    _require_clean_splices(findings)
    final = _verify_line_dispositions(evidence["line_adjudications"], lines, final)
    actual = "\n".join(row["text"] for row in sorted(page["coverage"], key=lambda row: row["order"]))
    if UNKNOWN.search(actual) or checked_literal(actual) != checked_literal(final):
        raise ReviewError("page_repair_checked_text_destination_changed")
    coverage = {row["region_id"]: row["text"] for row in page["coverage"]}
    for block in page["body_blocks"]:
        if checked_literal(block["text"]) != "".join(checked_literal(coverage[i]) for i in block["region_ids"]):
            raise ReviewError("page_repair_checked_text_destination_changed")
    return {"differences": differences, "omissions": omissions, "final_text": actual}
