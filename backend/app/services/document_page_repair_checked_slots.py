"""Derive manuscript destinations from the frozen source order and adjudication ranges."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from difflib import SequenceMatcher
import re

from app.services.document_page_repair_checked_text import Corpus, Part, _line_links, _ocr_support, reconstruct_checked_text
from app.services.document_page_repair_review import contains


def compact(text):
    return "".join(text.split())


def literal_offsets(rows, key):
    text, offsets, start = [], {}, 0
    for row in rows:
        fragment = compact(row["text"])
        offsets[row[key]] = (start, start + len(fragment))
        text.append(fragment)
        start += len(fragment)
    return "".join(text), offsets


def character_positions(text):
    return [match.start() for match in re.finditer(r"\S", text)]


def hit(left, right, start, end):
    return max(left, start) < min(right, end)


@dataclass(frozen=True)
class Witness:
    old: tuple
    new: tuple
    decision: dict | None
    owners: tuple


def _witnesses(trace):
    """Transport decision ranges through the exact splice offsets, in compact coordinates."""
    old_positions = character_positions(trace[0][0])
    witnesses = []
    # Each carried segment maps to the old range that produced it.
    provenance = [(i, i + 1) for i in range(len(old_positions))]
    for before, after, raw_edits in trace:
        source = character_positions(before)
        dest = character_positions(after)
        old_end = new_end = 0
        transferred = []
        carried = []
        for a, b, c, d, decision, owners in [*raw_edits, (len(before), len(before), len(after), len(after), None, [])]:
            a, b = bisect_left(source, a), bisect_left(source, b)
            c, d = bisect_left(dest, c), bisect_left(dest, d)
            carried.extend(provenance[old_end:a])
            shift = new_end - old_end
            for w in witnesses:
                left, right = w.new
                lo, hi = max(left, old_end), min(right, a)
                if lo < hi or left == right and old_end <= left <= a:
                    transferred.append(Witness(w.old, (lo + shift, hi + shift), w.decision, w.owners))
            if a < b:
                old = (provenance[a][0], provenance[b - 1][1])
            else:
                point = provenance[a - 1][1] if a else 0
                old = point, point
            carried.extend([old] * (d - c))
            if decision is not None or a < b or c < d:
                if decision is None:
                    # Display formatting can rewrite punctuation inside a prior decision.
                    inherited = [w for w in witnesses if w.new[0] <= a <= b <= w.new[1]]
                    transferred.extend(Witness(w.old, (c, d), w.decision, w.owners) for w in inherited)
                    if not inherited and a < b:
                        transferred.append(Witness(old, (c, d), None, ()))
                else:
                    transferred.append(Witness(old, (c, d), decision, tuple(owners)))
            old_end, new_end = b, d
        witnesses = transferred
        provenance = carried
    return witnesses


class PageAlignment:
    def __init__(self, page, units):
        trace = []
        _, _, self.text = reconstruct_checked_text(page, trace=trace)
        self.new_text = compact(self.text)
        self.positions = character_positions(self.text)
        self.old_text, self.old_offsets = literal_offsets(units, "id")
        self.opcodes = SequenceMatcher(None, self.old_text, self.new_text, autojunk=False).get_opcodes()
        self.witnesses = _witnesses(trace)
        self.ocr = page["checked_text"]["rapidocr"]["lines"]
        lines = self.text.splitlines(keepends=True)
        self.corpus = Corpus([Part(line.rstrip("\r\n")) for line in lines])
        offset = 0
        self.normal_positions = []
        self.line_boundaries = {0}
        for line, offsets in zip(lines, self.corpus.offsets, strict=True):
            self.normal_positions.extend(offset + start for start, _ in offsets)
            offset += len(line)
            self.line_boundaries.add(bisect_left(self.positions, offset))
        self.ocr_links = None

    def old_owners(self, a, b):
        return [identifier for identifier, (lo, hi) in self.old_offsets.items() if hit(a, b, lo, hi)]

    def localized(self, identifier, box, op):
        _, a, b, c, d = op
        lo, hi = self.old_offsets[identifier]
        if not lo <= a <= b <= hi:
            return False
        # Only witnesses for these exact occurrences of both the old and new
        # material can support the edit. A block-wide vote cannot cover a gap.
        candidates = [
            w for w in self.witnesses
            if (not w.owners or w.owners == (identifier,))
            and (w.owners or lo <= w.old[0] <= w.old[1] <= hi)
            and ((a == b and w.old[0] <= a <= w.old[1])
                 or hit(a, b, *w.old))
            and (hit(c, d, *w.new) if c < d else w.new[0] <= c <= w.new[1])
        ]
        old_covered, new_covered = set(), set()
        for w in candidates:
            left, right = max(c, w.new[0]), min(d, w.new[1])
            if self._in_box(w, box) or (left < right and self._ocr_covers(w, box, left, right)):
                old_covered.update(range(max(a, w.old[0]), min(b, w.old[1])))
                new_covered.update(range(left, right))
        return len(old_covered) == b - a and len(new_covered) == d - c

    @staticmethod
    def _in_box(witness, box):
        return witness.decision is None or all(
            contains(box, item["bbox"], tolerance=4) for item in witness.decision["basis"])

    def _ocr_covers(self, witness, box, start, end):
        lines = {item["line"] for item in witness.decision["basis"]
                 if "line" in item and contains(box, item["bbox"], tolerance=4)}
        if not lines:
            return False
        if self.ocr_links is None:
            self.ocr_links = _line_links(self.ocr, self.corpus)
        a = bisect_left(self.normal_positions, self.positions[start])
        b = bisect_left(self.normal_positions, self.positions[end - 1] + 1)
        return a < b and bool(_ocr_support(self.corpus, {i: self.ocr_links[i] for i in lines & self.ocr_links.keys()}, a, b))

    def window(self, identifier, box):
        """Map a whole old block to one contiguous manuscript interval."""
        lo, hi = self.old_offsets[identifier]
        spans = []
        for op in self.opcodes:
            tag, a, b, c, d = op
            if tag == "equal" and hit(a, b, lo, hi):
                spans.append((c + max(lo - a, 0), d - max(b - hi, 0)))
            elif hit(a, b, lo, hi) or (a == b and lo < a < hi):
                if not self.localized(identifier, box, op):
                    return None
                spans.append((c, d))
            elif a == b and a in (lo, hi) and self.localized(identifier, box, op):
                spans.append((c, d))
        return (spans[0][0], spans[-1][1]) if spans else None

    def deferred_owner(self, start, end, boxes):
        """Locate all characters in a row, using unique ordered surviving text and local edits."""
        if start == end:
            return None
        owners = set()
        anchored = False
        for op in self.opcodes:
            tag, a, b, c, d = op
            if not hit(start, end, c, d):
                continue
            if tag == "equal":
                literal = self.old_text[a:b]
                if (self.old_text.find(literal) != self.old_text.rfind(literal)
                        or self.new_text.find(literal) != self.new_text.rfind(literal)):
                    return None
                found = self.old_owners(a + max(0, start - c), b - max(0, d - end))
                anchored = True
            else:
                found = [key for key in self.old_owners(a, b) if boxes.get(key) and self.localized(key, boxes[key], op)]
            if len(found) != 1:
                return None
            owners.update(found)
        if anchored and len(owners) == 1:
            owner, = owners
            if boxes.get(owner):
                return owner
        return None

    def fragment(self, start, end):
        left = self.positions[start - 1] + 1 if start else 0
        right = self.positions[end - 1] + 1 if end < len(self.positions) else len(self.text)
        return self.text[left:right].strip("\r\n")
