"""Author-declared date slices of a record's structured rows: a pure, object-agnostic core.

The core only sees opaque category ids, citation aliases and calendar days. It
never knows what a category means; the author owns the categories and the
window, the host only reports checkable facts (counts, absences, unreadable
dates). Nothing here may be read as "not recorded / did not happen".
"""
from datetime import timedelta

STARTS = ('admission_day', 'first_record')
MAX_DAY = 30
MAX_PER_SECTION = 3
DECLARATION_KEYS = frozenset({'categories', 'start', 'from_day', 'to_day'})

COMPLETE, PARTIAL, NO_DATA = 'complete', 'partial', 'no_data'
INCOMPLETE, UNAVAILABLE = 'incomplete', 'unavailable'
# Slices whose lines are still sent with their section.
ACTIVE = frozenset({COMPLETE, INCOMPLETE})

BASIS = {'admission_day': '入院那天', 'first_record': '入院后第一条这类记录那天'}
REASON_NOTES = {
    'no_anchor': '这份病历找不到入院日期，这次没有先列出{span}的记录，已按全部病历来写。',
    'pdf': '这份病历不是逐条记录的格式，这次没有先列出{span}的记录，已按全部病历来写。',
    'first_record_gap': '有记录看不清日期，找不到起算的那一天，这次没有先列出{span}的记录，已按全部病历来写。',
    'no_start_day': '入院后没有这几类记录，找不到起算的那一天，这次没有先列出{span}的记录，已按全部病历来写。',
    'capacity': '内容较多，这次没有先列出{span}的记录，已按全部病历来写。',
}
DELIVERY_GAP_NOTE = '先列出的{span}的记录有部分没能一起交给写作，请按原文核对。'
# Every reader note opens with this, so a refreshed projection replaces older saved ones.
NOTE_PREFIX = '先列出的记录：'


def check_declaration(value, catalog):
    """One declaration, normalised: categories in catalogue order, integer day offsets."""
    order = {item: index for index, item in enumerate(catalog)}
    if not isinstance(value, dict) or set(value) != DECLARATION_KEYS:
        raise ValueError
    categories, start, low, high = (value[k] for k in ('categories', 'start', 'from_day', 'to_day'))
    # Element types first: an unhashable element is an invalid declaration, never a server error.
    if (not isinstance(categories, list) or not categories
            or any(not isinstance(item, str) or item not in order for item in categories)
            or len(categories) != len(set(categories))
            or start not in STARTS
            or any(type(day) is not int or not 0 <= day <= MAX_DAY for day in (low, high)) or low > high):
        raise ValueError
    return dict(categories=sorted(categories, key=order.__getitem__), start=start, from_day=low, to_day=high)


def span_text(declaration):
    """Plain words for the window, the same the authoring page shows."""
    basis, low, high = BASIS[declaration['start']], declaration['from_day'], declaration['to_day']
    if low == high == 0:
        return basis
    if low == 0:
        return f'{basis}及之后 {high} 天'
    if low == high:
        return f'{basis}之后第 {low} 天'
    return f'{basis}之后第 {low} 到第 {high} 天'


def select_slice(entries, anchor, declaration, labels, *, reason=None):
    """Pick the declared categories' rows inside the window.

    ``entries``: (category, ref, day) in record order for every candidate row of
    the declared categories; ``ref`` is None when the row's content cannot be
    tied to exactly one delivered original, ``day`` None when its date cannot be
    read. Every category keeps its own state; the slice status is only derived.
    """
    declared = declaration['categories']
    rows = {category: [] for category in declared}
    for category, ref, day in entries:
        if category in rows:
            rows[category].append((ref, day if ref is not None else None))
    categories = []
    for category in declared:
        found = rows[category]
        unverifiable = sum(ref is None or day is None for ref, day in found)
        state = NO_DATA if not found else PARTIAL if unverifiable else COMPLETE
        categories.append(dict(id=category, label=labels.get(category, category), candidates=len(found),
            unverifiable=unverifiable, hits=0, refs=[], state=state))
    result = dict(start=declaration['start'], from_day=declaration['from_day'], to_day=declaration['to_day'],
        span=span_text(declaration), window=None, categories=categories, refs=[], reason=reason)
    if reason is None and anchor is None:
        reason = 'no_anchor'
    base = anchor
    if reason is None and declaration['start'] == 'first_record':
        taking = [c for c in categories if c['state'] != NO_DATA]
        if any(c['state'] == PARTIAL for c in taking):
            # A row without a readable day may be the earlier one.
            reason = 'first_record_gap'
        elif taking:
            days = [day for c in taking for ref, day in rows[c['id']] if day >= anchor]
            if days:
                base = min(days)
            else:
                reason = 'no_start_day'
    if reason is None and all(c['state'] == NO_DATA for c in categories):
        result['status'] = NO_DATA
        return result
    if reason is not None:
        result.update(status=UNAVAILABLE, reason=reason)
        return result
    low, high = base + timedelta(days=declaration['from_day']), base + timedelta(days=declaration['to_day'])
    result['window'] = [low.isoformat(), high.isoformat()]
    picked = set()
    for category in categories:
        refs = [ref for ref, day in rows[category['id']] if ref is not None and day is not None and low <= day <= high]
        category.update(hits=len(refs), refs=refs)
        picked.update(refs)
    # Record order across categories; one original is listed once.
    result['refs'] = list(dict.fromkeys(ref for _, ref, _ in entries if ref in picked))
    result['status'] = COMPLETE if all(c['state'] == COMPLETE for c in categories) else INCOMPLETE
    return result


def window_words(selected):
    low, high = selected['window']
    return low if low == high else f'{low} 至 {high}'


def category_line(category):
    """The host's fixed wording; "no such records" and "none in this period" never share a sentence."""
    label = category['label']
    if category['state'] == NO_DATA:
        return f'{label}：本病历没有这类结构化记录，不能据此判断没有发生，请看其他原文'
    refs = '、'.join(category['refs'])
    if category['state'] == PARTIAL:
        found = f'已核对 {category["hits"]} 条（{refs}）' if category['hits'] else '已核对的记录里这段时间没有'
        return (f'{label}：{found}；另有 {category["unverifiable"]} 条日期或内容无法核对，'
                '可能也在这段时间，请到原文核对')
    if category['hits']:
        return f'{label}：{category["hits"]} 条（{refs}）'
    return f'{label}：这段时间没有记录（本病历这类记录共 {category["candidates"]} 条，日期都能核对）'


def request_entry(selected, section_title):
    return dict(slice_id=selected['slice_id'], section=section_title,
        window=f'{selected["span"]}（{window_words(selected)}）',
        lines=[category_line(c) for c in selected['categories']], refs=list(selected['refs']))


def delivery(selected, parts):
    """Per sent request, never by union: every request of the section must carry every listed ref."""
    if selected['status'] not in ACTIVE or not parts:
        return 'not_sent'
    for part in parts:
        carried = next((row for row in part.get('date_slices') or () if row['slice_id'] == selected['slice_id']), None)
        if carried is None or carried['refs_sent'] != selected['refs']:
            return 'gap'
    return 'complete' if selected['refs'] else 'empty'


def notes(slices):
    """Reader notes: nothing for a complete slice, one plain sentence per gap otherwise, named by section."""
    result = []
    for selected in slices or ():
        if not isinstance(selected, dict) or not isinstance(selected.get('span'), str):
            continue
        span = selected['span']
        title = selected.get('section_title')
        where = f'“{title}”这一节' if isinstance(title, str) and title else '这一节'
        lines = []
        if selected.get('status') == UNAVAILABLE:
            lines.append(REASON_NOTES.get(selected.get('reason'), REASON_NOTES['capacity']).format(span=span))
        else:
            for category in selected.get('categories') or ():
                label = category.get('label')
                if category.get('state') == NO_DATA:
                    lines.append(f'这份病历没有“{label}”这类记录，已按其余病历内容来写，请留意是否另有记载。')
                elif category.get('state') == PARTIAL:
                    lines.append(f'“{label}”有 {category.get("unverifiable")} 条看不清日期，可能也在{span}，'
                        '已提示按原文核对。')
            if selected.get('delivered') == 'gap':
                lines.append(DELIVERY_GAP_NOTE.format(span=span))
        result.extend(f'{NOTE_PREFIX}{where}，{line}' for line in lines)
    return list(dict.fromkeys(result))
