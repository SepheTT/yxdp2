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
# The one display marker of an evaluated hit, exactly 【L1】; other bracket forms are ordinary text.
MARK = re.compile(r'【L([1-9][0-9]*)】')
# An evaluation item opens with its marker, after optional table pipes, list bullets,
# ordinal numbers or bold markers; a marker anywhere else (a recap line) is not an item.
ITEM_LEAD = r'(?:\s|\||\*\*|[-*+•·](?=\s)|[0-9]{1,3}[.、)）]|[（(][0-9]{1,3}[)）])*'
ITEM_START = re.compile('^' + ITEM_LEAD + r'【L([1-9][0-9]*)】')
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


def item_mark(text: str) -> str | None:
    """The L id an evaluation item opens with, or None (mechanical format only, no wording check)."""
    match = ITEM_START.match(text or '')
    return 'L' + match[1] if match else None


def has_item_body(shown: str) -> bool:
    """Whether a shown item (marks and citations already removed) still has words.

    Leading list bullets/ordinals, punctuation and leftover [S..] markers are not words.
    """
    rest = re.sub(r'\[S[0-9]+\]', '', without_marks(shown or ''))
    rest = re.sub('^' + ITEM_LEAD, '', rest)
    return re.search(r'[^\W_]', rest) is not None


def without_marks(text: str) -> str:
    return MARK.sub('', text or '')


def coverage_notes(listed: dict, covered) -> dict:
    """Readers' notes for one run's list from the ids its shown evaluation items open with.

    ``listed`` is the frozen host lookup (hits, not_found, delivered, reading gap);
    ``covered`` comes from the same items the reader sees, so counts and body agree.
    """
    hits = {hit['id']: hit for hit in listed.get('hits') or []}
    key, title, label = listed.get('section_key'), listed.get('section_title') or '', listed.get('label') or ''
    covered = sorted({i for i in covered if i in hits}, key=lambda i: int(i[1:]))
    delivered = set(listed.get('delivered') or ())
    undelivered = [i for i in hits if i not in covered and i not in delivered]
    uncovered = [i for i in hits if i not in covered and i in delivered]
    names = lambda ids: '、'.join(hits[i]['name'] for i in ids)
    notes = [f"名单「{label}」共 {listed.get('entries', 0)} 项：病历原文中检索到 {len(hits)} 项"
             + (f"，「{title}」已逐项评价 {len(covered)} 项。" if key is not None else '。')]
    if key is None:
        notes.append(f"作者指定的评价章节「{title}」不在本报告中，未核对逐项评价，需人工核对。")
    elif uncovered:
        notes.append(f"以下名单项在病历原文中检索到，但「{title}」未能按编号确认逐项评价，需人工核对：{names(uncovered)}。")
    if key is not None and undelivered:
        notes.append(f"以下名单项在病历原文中检索到，但本次未送入「{title}」的写作材料，需人工核对：{names(undelivered)}。")
    if listed.get('not_found'):
        notes.append('名单中以下项本次病历原文未检索到（只按名称原样查找，同义名、商品名、其他写法不算；'
                     '未检索到不等于未使用）：' + '、'.join(listed['not_found']) + '。')
    if listed.get('reading_gap'):
        notes.append('病历有部分页面本次无法读取，名单项也可能出现在这些页面中。')
    return dict(covered=covered, uncovered=uncovered, undelivered=undelivered, notes=notes)


def coverage_gaps(listed: dict, notes: dict) -> dict | None:
    """The found hits a person must check by hand, for the administrator's list.

    Taken from the same coverage_notes result readers see. None when the evaluated
    section is not in the report (its own note says so) or every found hit was evaluated;
    hits not found in the record are never gaps.
    """
    if listed.get('section_key') is None:
        return None
    names = {hit['id']: hit['name'] for hit in listed.get('hits') or []}
    uncovered = [names[i] for i in notes['uncovered']]
    undelivered = [names[i] for i in notes['undelivered']]
    if not uncovered and not undelivered:
        return None
    return dict(section_key=listed['section_key'], section_title=listed.get('section_title') or '',
                uncovered=uncovered, undelivered=undelivered)
