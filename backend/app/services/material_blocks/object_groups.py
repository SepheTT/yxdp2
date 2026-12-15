"""Same-name record groups: a pure, object-agnostic core of checkable date facts.

The core sees only an opaque object id, a name read from the original, an
interval (start/end day) or a point (one day), the original's [S] alias and
the field values shown verbatim. It never knows what an object is; adapters
declare where those values come from and how the rows are called.

Only recomputable facts are written: date ranges two rows share (split where
they are not contiguous), one row's end day being another's start day, and a
later same-name row after a gap. Whether that means simultaneous use, a
duplicate, a stop or a handover is the skill's judgement, never the host's.
Nothing here may be read as "not recorded / did not happen / stopped".
"""
import re

INTERVAL, POINT = 'interval', 'point'
# Initial per-request limits of the rendered listing; not a coverage claim.
MAX_CHARS = 4000
MAX_REFS = 150


def name_key(value):
    """Same name only after removing whitespace and folding full-width forms; no other merging."""
    if not isinstance(value, str):
        return None
    folded = ''.join(chr(ord(ch) - 0xff01 + 0x21) if 0xff01 <= ord(ch) <= 0xff5e else ch for ch in value)
    folded = re.sub(r'\s+', '', folded.replace('　', ' '))
    return folded or None


def _days(start, end):
    return (end - start).days + 1


def _span(low, high):
    return low if low == high else f'{low}至{high}'


def _checkable(row):
    if row['ref'] is None:
        return False
    if row['kind'] == INTERVAL:
        return row['start'] is not None and row['end'] is not None and row['start'] <= row['end']
    return row['day'] is not None


def facts(rows):
    """Recomputable date relations among one group's checkable interval rows.

    ``overlaps``: maximal contiguous ranges covered by at least two rows' shared
    days, each with the refs whose shared days fall inside it. A pair sharing
    only the day one ends and the other starts is a ``touch``, listed on its own.
    ``gaps``: a row starting more than one day after every earlier row ended.
    """
    spans = sorted((r for r in rows if r['kind'] == INTERVAL and _checkable(r)), key=lambda r: (r['start'], r['end']))
    shared, touches = [], []
    for i, a in enumerate(spans):
        for b in spans[i+1:]:
            low, high = max(a['start'], b['start']), min(a['end'], b['end'])
            if low > high:
                continue
            first, second = (a, b) if (a['end'], a['start']) <= (b['end'], b['start']) else (b, a)
            if (low == high == first['end'] == second['start']
                    and first['start'] < low < second['end']):
                touches.append(dict(day=low.isoformat(), ended=first['ref'], started=second['ref']))
                continue
            shared.append((low, high, a['ref'], b['ref']))
    shared.sort()
    overlaps = []
    for low, high, *refs in shared:
        # Day differences, never date + timedelta: a valid last day (9999-12-31) must not overflow.
        if overlaps and (low - overlaps[-1]['high']).days <= 1:
            last = overlaps[-1]
            last['high'] = max(last['high'], high)
            last['refs'].update(refs)
        else:
            overlaps.append(dict(low=low, high=high, refs=set(refs)))
    order = {r['ref']: i for i, r in enumerate(spans)}
    overlaps = [dict(range=[o['low'].isoformat(), o['high'].isoformat()], days=_days(o['low'], o['high']),
        refs=sorted(o['refs'], key=order.__getitem__)) for o in overlaps]
    gaps, reach = [], None
    for row in spans:
        if reach is not None and (row['start'] - reach['end']).days > 1:
            gaps.append(dict(ended=reach['ref'], end=reach['end'].isoformat(),
                started=row['ref'], start=row['start'].isoformat()))
        if reach is None or row['end'] > reach['end']:
            reach = row
    latest = max(spans, key=lambda r: r['end'], default=None)
    return dict(overlaps=overlaps, touches=touches, gaps=gaps,
        latest_end=dict(day=latest['end'].isoformat(), ref=latest['ref']) if latest else None)


def build(entries):
    """Group rows by (object, name); keep only names with two or more rows.

    ``entries``: dicts in record order with ``object``, ``name`` (None when the
    name cannot be read from exactly one labelled line), ``kind``, ``ref`` (None
    when the row is not one complete original), ``start``/``end`` or ``day``
    (None when unreadable) and ``shown`` (verbatim field values).
    Unnamed rows join no group; they are only counted per object.
    """
    groups, unnamed = {}, {}
    for index, entry in enumerate(entries):
        key = name_key(entry.get('name')) if entry.get('ref') is not None else None
        if key is None:
            unnamed[entry['object']] = unnamed.get(entry['object'], 0) + 1
            continue
        groups.setdefault((entry['object'], key), []).append(dict(entry, index=index))
    result = []
    for (obj, key), rows in groups.items():
        if len(rows) < 2:
            continue
        result.append(dict(object=obj, key=key, name=rows[0]['name'], rows=rows,
            unverifiable=sum(not _checkable(r) for r in rows),
            unverifiable_intervals=sum(r['kind'] == INTERVAL and not _checkable(r) for r in rows),
            first=rows[0]['index'], **facts(rows)))
    return result, unnamed


def _priority(group):
    return (not group['overlaps'], not group['gaps'], -len(group['rows']), group['first'])


def _row_text(row):
    shown = ' '.join(v for v in row.get('shown') or () if v)
    if not _checkable(row):
        when = '日期无法核对'
    elif row['kind'] == INTERVAL:
        when = f"{row['start'].isoformat()}至{row['end'].isoformat()}"
    else:
        when = row['day'].isoformat()
    return ' '.join(part for part in (row['ref'], shown, when) if part)


def render(group, labels, *, unnamed=0, rows=None):
    """One group as the host's fixed wording; ``rows`` is a listed prefix when the group is cut."""
    listed = group['rows'] if rows is None else rows
    cut = len(listed) < len(group['rows'])
    known = facts(listed) if cut else group
    interval, point = labels['interval'], labels['point']
    counts = [f'{label} {n} 条' for label, n in (
        (interval, sum(r['kind'] == INTERVAL for r in group['rows'])),
        (point, sum(r['kind'] == POINT for r in group['rows']))) if n]
    parts = [f"{group['name']}（{'，'.join(counts)}）：" + '；'.join(_row_text(r) for r in listed) + '。']
    for o in known['overlaps']:
        parts.append(f"日期区间相交：{_span(*o['range'])}（{'、'.join(o['refs'])}）。")
    for t in known['touches']:
        parts.append(f"{t['ended']} 的结束日与 {t['started']} 的开始日同为 {t['day']}。")
    if not cut:
        for g in known['gaps']:
            parts.append(f"{g['ended']} 结束于 {g['end']}，之后 {g['started']} 于 {g['start']} 另有同名{interval}。")
    if cut:
        parts.append(f"未列全：本组另有 {len(group['rows']) - len(listed)} 条未列出，请按原文核对。")
        return ''.join(parts), [r['ref'] for r in listed if r['ref'] is not None]
    if group['unverifiable']:
        parts.append(f"本组有 {group['unverifiable']} 条日期或内容无法核对，请按原文核对。")
    # Only an unreadable interval row or an unnamed row of this object could hide a later end;
    # a single-day row without its day is flagged above but cannot.
    if group['latest_end'] and not group['unverifiable_intervals'] and not unnamed:
        latest = group['latest_end']
        parts.append(f"可核对的同名{interval}中，最晚结束日为 {latest['day']}（{latest['ref']}）。")
    return ''.join(parts), [r['ref'] for r in listed if r['ref'] is not None]


def listing(entries, labels, *, max_chars=MAX_CHARS, max_refs=MAX_REFS):
    """The request listing: whole groups by priority within the limits, or one cut group.

    ``labels``: object id -> dict(interval=..., point=...) row-kind words.
    Returns dict(lines, refs, groups, listed, unnamed, cut, chars) with refs in listing order.
    """
    groups, unnamed = build(entries)
    lines, refs, chars, listed, cut = [], [], 0, 0, False
    head = [f'另有 {n} 条{labels[obj]["name"]}名称或内容无法核对，未归入任何组，可能与下列同名，请按原文核对。'
        for obj, n in unnamed.items() if n and any(g['object'] == obj for g in groups)]
    chars = sum(map(len, head))
    for group in sorted(groups, key=_priority):
        line, group_refs = render(group, labels[group['object']], unnamed=unnamed.get(group['object'], 0))
        if chars + len(line) <= max_chars and len(refs) + len(group_refs) <= max_refs:
            lines.append(line)
            refs += group_refs
            chars += len(line)
            listed += 1
            continue
        if listed or cut:
            continue
        # The first group alone is over the limit: list the prefix that fits and say so.
        rows = group['rows'][:max(1, max_refs - len(refs))]
        while len(rows) > 1:
            line, group_refs = render(group, labels[group['object']], rows=rows)
            if chars + len(line) <= max_chars:
                break
            rows = rows[:-1]
        line, group_refs = render(group, labels[group['object']], rows=rows)
        if chars + len(line) > max_chars:
            continue
        lines.append(line)
        refs += group_refs
        chars += len(line)
        listed, cut = 1, True
    tail = []
    if len(groups) > listed:
        tail.append(f'另有 {len(groups) - listed} 组同名记录未列出，请按原文核对。')
    lines = head + lines + tail
    return dict(lines=lines, refs=list(dict.fromkeys(refs)), groups=len(groups), listed=listed,
        unnamed=sum(unnamed.values()), cut=cut, chars=sum(map(len, lines)))
