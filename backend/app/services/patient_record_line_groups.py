"""Read-time native line grouping; stored units and offsets stay authoritative."""
from __future__ import annotations

from dataclasses import dataclass
import math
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
    page_bounds: tuple[float, float] | None = None


def native_line(unit, representation):
    return (representation == 'full_text' and unit.get('unit_type') in ('paragraph', 'text')
            and (unit.get('source') or {}).get('method') == 'text_layer'
            and (unit.get('source') or {}).get('collection') == 'blocks')


def line_bbox(unit):
    coordinates = unit.get('coordinates')
    bbox = coordinates.get('bbox') if isinstance(coordinates, dict) else None
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x0, y0, x1, y1 = map(float, bbox)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)) or x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def native_page_bounds(units):
    """Use the entire physical page, even when the reader selects only a range."""
    boxes = [bbox for unit in units if native_line(unit, 'full_text')
             if (bbox := line_bbox(unit)) is not None]
    return (min(b[0] for b in boxes), max(b[2] for b in boxes)) if boxes else None


def wrapped_native_line(previous, current):
    before, after = line_bbox(previous.unit), line_bbox(current.unit)
    if before is None or after is None or previous.page_bounds is None:
        return False
    left, right = previous.page_bounds
    # Native CJK glyphs are roughly square: two line heights allow about two
    # characters of right-edge slack. Both lines must occupy the body column;
    # a right-aligned barcode/field is not a wrapped body line.
    tolerance = 2 * (before[3] - before[1])
    return (before[2] >= right - tolerance
            and before[0] <= left + tolerance and after[0] <= left + tolerance)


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
            and wrapped_native_line(previous, current)
            and group_chars + current.end - current.start <= max_chars)


def group_native_lines(windows, *, max_chars):
    groups = []
    chars = 0
    for window in windows:
        if groups and joins_native_line(groups[-1][-1], window, group_chars=chars, max_chars=max_chars):
            groups[-1].append(window)
            chars += window.end - window.start
        else:
            groups.append([window])
            chars = window.end - window.start
    return groups


def joined_fragment(group):
    """Physical wraps add no characters; spans retain exact stored-unit offsets."""
    first = group[0]
    if len(group) == 1:
        return first.unit, first.text, first.representation, first.start, first.end, {}
    text, spans, restrictions = '', [], []
    for window in group:
        start = len(text)
        text += window.text[window.start:window.end]
        spans.append(dict(unit_id=window.unit['unit_id'], representation=window.representation,
            start=window.start, end=window.end, chunk_start=start, chunk_end=len(text)))
        restrictions.extend(window.unit.get('usage_restrictions') or [])
    unit = {**first.unit, 'unit_id':'record-fragment:' + uuid.uuid4().hex, 'coordinates':None,
            'usage_restrictions':list(dict.fromkeys(restrictions))}
    return unit, text, 'sourceqa_fragment', 0, len(text), {'physical_spans':spans}
