"""A user-pasted name list, split and looked up in delivered originals.

Object-agnostic: the same rules serve drug, charge and lab-test lists. The
host only splits, normalizes spelling (width, variant characters, case,
whitespace) and drops opaque leading/trailing bracket notes such as
"(集采)" or "(500ml/厂家)". Business equivalence (synonyms, brand names,
strength or dosage-form matching) is never inferred here; a skill that needs it
must say so in its own content.
"""
from __future__ import annotations

import re

from app.services.patient_record_medication_vocabulary import normalize_width
from app.services.text_variant_fold import fold_variants

SEPARATORS = frozenset('\n\r；;、，,')
OPENING, CLOSING = '([【[', ')]】]'
# One display marker per evaluated hit, e.g. 【L1】; read back only from the declared section.
MARK = re.compile(r'[【\[（(]\s*L([1-9][0-9]*)\s*[】\]）)]')
REFS_PER_HIT = 5


def split_items(text: str) -> list[str]:
    """Split on line breaks and list punctuation outside brackets; drop blanks."""
    items, current, depth = [], [], 0
    for char in normalize_width(text or ''):
        if char in OPENING or char == '（':
            depth += 1
        elif (char in CLOSING or char == '）') and depth:
            depth -= 1
        if char in SEPARATORS and (depth == 0 or char in '\n\r'):
            items.append(''.join(current))
            current, depth = [], 0
            continue
        current.append(char)
    items.append(''.join(current))
    return [item.strip() for item in items if item.strip()]


def _outer_note(text: str, *, leading: bool):
    """The span of one balanced bracket note at the start or end, or None."""
    if not text:
        return None
    pairs = dict(zip(OPENING, CLOSING))
    if leading:
        if text[0] not in pairs:
            return None
        depth = 0
        for index, char in enumerate(text):
            depth += char == text[0]
            depth -= char == pairs[text[0]]
            if depth == 0:
                return 0, index + 1
        return None
    closing = text[-1]
    if closing not in CLOSING:
        return None
    opening = OPENING[CLOSING.index(closing)]
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        depth += text[index] == closing
        depth -= text[index] == opening
        if depth == 0:
            return index, len(text)
    return None


def subject(item: str) -> str:
    """The item without its opaque leading/trailing bracket notes; never empty."""
    text = normalize_width(item).strip()
    while True:
        changed = False
        for leading in (True, False):
            span = _outer_note(text, leading=leading)
            rest = (text[span[1]:] if leading else text[:span[0]]).strip() if span else ''
            if span and rest:
                text, changed = rest, True
        if not changed:
            return text


def match_key(text: str) -> str:
    """Spelling-only key; equal-length folds, then case and whitespace."""
    return re.sub(r'\s+', '', fold_variants(normalize_width(text or ''))).lower()


def parse(text: str) -> list[dict]:
    """[{name, key, items}] in first-seen order; duplicates fold into one entry."""
    entries = {}
    for item in split_items(text):
        name = subject(item)
        key = match_key(name)
        if not key:
            continue
        entry = entries.setdefault(key, dict(name=name, key=key, items=[]))
        if item not in entry['items']:
            entry['items'].append(item)
    return list(entries.values())


def find(entries: list[dict], originals: list[tuple[str, str]]) -> tuple[list[dict], list[str]]:
    """(hits with L ids and every matching original ref in order, names not found)."""
    keyed = [(ref, match_key(text)) for ref, text in originals]
    hits, missing = [], []
    for entry in entries:
        refs = [ref for ref, key in keyed if entry['key'] in key]
        if refs:
            hits.append(dict(id='L' + str(len(hits) + 1), name=entry['name'], items=list(entry['items']), refs=refs))
        else:
            missing.append(entry['name'])
    return hits, missing


def marks(text: str) -> list[str]:
    return ['L' + number for number in MARK.findall(text or '')]


def without_marks(text: str) -> str:
    return MARK.sub('', text or '')
