"""Read-time native line grouping; stored units and offsets stay authoritative."""
from __future__ import annotations

from dataclasses import dataclass
import uuid


@dataclass
class TextWindow:
    page_no: int | None
    unit: dict
    text: str
    representation: str
    start: int
    end: int
    document_id: str | None
    position: int


def native_line(unit, representation):
    return (representation == 'full_text' and unit.get('unit_type') in ('paragraph', 'text')
            and (unit.get('source') or {}).get('method') == 'text_layer'
            and (unit.get('source') or {}).get('collection') == 'blocks')


def joins_native_line(previous, current, *, group_chars, max_chars):
    # Explicit sentence/paragraph ends, with optional closing brackets/quotes.
    tail = previous.text[previous.start:previous.end].rstrip().rstrip('）)]】》」』”’\"\'').rstrip()
    return (previous.page_no is not None and previous.page_no == current.page_no
            and previous.document_id == current.document_id
            and previous.position + 1 == current.position
            and previous.end == len(previous.text) and current.start == 0
            and native_line(previous.unit, previous.representation)
            and native_line(current.unit, current.representation)
            and bool(tail) and tail[-1] not in '。！？；;!?：:'
            and group_chars + 1 + current.end - current.start <= max_chars)


def group_native_lines(windows, *, max_chars):
    groups = []
    chars = 0
    for window in windows:
        if groups and joins_native_line(groups[-1][-1], window, group_chars=chars, max_chars=max_chars):
            groups[-1].append(window)
            chars += 1 + window.end - window.start
        else:
            groups.append([window])
            chars = window.end - window.start
    return groups


def joined_fragment(group):
    """Single windows retain their exact receipt; joined windows use PR #1228 coordinates."""
    first = group[0]
    if len(group) == 1:
        return first.unit, first.text, first.representation, first.start, first.end, {}
    text, spans, restrictions = '', [], []
    for window in group:
        if text:
            text += '\n'
        start = len(text)
        text += window.text[window.start:window.end]
        spans.append(dict(unit_id=window.unit['unit_id'], representation=window.representation,
            start=window.start, end=window.end, chunk_start=start, chunk_end=len(text)))
        restrictions.extend(window.unit.get('usage_restrictions') or [])
    unit = {**first.unit, 'unit_id':'record-fragment:' + uuid.uuid4().hex, 'coordinates':None,
            'usage_restrictions':list(dict.fromkeys(restrictions))}
    return unit, text, 'sourceqa_fragment', 0, len(text), {'physical_spans':spans}
