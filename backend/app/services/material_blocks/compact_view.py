"""Model-side page view of prepared original rows (runs declaring deliver_originals).

Host state -- messages, materials, delivery ranges, coverage, ledger -- keeps the
full form. Only the request sent to the model groups the original rows of
``prepared_materials`` by page: page fields are written once and each line keeps
its source_ref, its start when not 0, its end when not start+len(text), and its
text. Every view is expanded back and compared with the host rows; a mismatch,
or any error while building the view, sends the full form and records one trace
step.
"""
import hashlib
import json
from collections import OrderedDict

from app.services.patient_record_output_budget import encoded

SOURCE_FIELDS = frozenset(('source_ref', 'start', 'end', 'page_no', 'unit_id', 'unit_length', 'version_id',
                           'parse_run_id', 'locator', 'citation_eligible', 'physical_spans'))
ROW_EXTRAS = ('usage_restrictions', 'structure_defect')
TEXT_ROW = frozenset(('text', 'source', 'quality', *ROW_EXTRAS))
RECEIPT_ROW = frozenset(('source', 'quality', 'previously_delivered_original', *ROW_EXTRAS))
RECEIPT_FIELDS = frozenset(('source_ref', 'start', 'end', 'page_no', 'unit_id', 'chars', 'text_hash', 'notice'))
LINE_FORMAT = ('lines 每行为 [source_ref, 原文]、[source_ref, 起始字符, 原文] 或 [source_ref, 起, 止, 原文]，'
               '末尾可能附限制或缺陷说明；页号与质量写在所在页。引用照常写该行 source_ref 与区间。')
DELIVERED_FORMAT = 'delivered 每行为 [source_ref, 起, 止]，末尾可能附限制或缺陷说明。'
CACHE_SIZE = 64


def _int(value):
    return type(value) is int


def _text_row(row):
    source = row.get('source') if isinstance(row, dict) else None
    return (isinstance(source, dict) and isinstance(row.get('text'), str) and set(row) <= TEXT_ROW
            and set(source) <= SOURCE_FIELDS and isinstance(source.get('source_ref'), str)
            and _int(source.get('start')) and _int(source.get('end'))
            and source.get('citation_eligible', True) is True)


def _receipt_row(row):
    source = row.get('source') if isinstance(row, dict) else None
    receipt = row.get('previously_delivered_original') if isinstance(row, dict) else None
    return (isinstance(source, dict) and isinstance(receipt, dict) and set(row) <= RECEIPT_ROW
            and set(source) <= SOURCE_FIELDS and set(receipt) <= RECEIPT_FIELDS
            and isinstance(source.get('source_ref'), str) and _int(source.get('start')) and _int(source.get('end'))
            and source.get('citation_eligible', True) is True
            and all(receipt.get(k) == source.get(k) for k in ('source_ref', 'start', 'end', 'page_no')))


def _extras(row):
    extras = {k: row[k] for k in ROW_EXTRAS if k in row}
    if row['source'].get('locator') is not None:
        extras['locator'] = row['source']['locator']
    return extras


def visible(row):
    """The fields the model reads from one host row; the rest is host state."""
    source = row['source']
    return (source['source_ref'], source['start'], source['end'], row.get('text'), source.get('page_no'),
            'quality' in row, row.get('quality'), *((k in row, row.get(k)) for k in ROW_EXTRAS), source.get('locator'))


def _pages(rows, receipts):
    pages = []
    for row in rows:
        source = row['source']
        key = (source.get('page_no'), 'quality' in row, row.get('quality'))
        if not pages or pages[-1][0] != key:
            page = {}
            if source.get('page_no') is not None:
                page['page_no'] = source['page_no']
            if 'quality' in row:
                page['quality'] = row['quality']
            page['delivered' if receipts else 'lines'] = []
            pages.append((key, page))
        start, end = source['start'], source['end']
        if receipts:
            line = [source['source_ref'], start, end]
        else:
            text = row['text']
            line = [source['source_ref']]
            if end != start + len(text):
                line += [start, end]
            elif start:
                line.append(start)
            line.append(text)
        extras = _extras(row)
        if extras:
            line.append(extras)
        pages[-1][1]['delivered' if receipts else 'lines'].append(line)
    return [page for _, page in pages]


def expand(pages):
    """Rebuild the visible tuples a page view carries (self-check and tests)."""
    rows = []
    for page in pages:
        receipts = 'delivered' in page
        for line in page['delivered' if receipts else 'lines']:
            line = list(line)
            extras = line.pop() if isinstance(line[-1], dict) else {}
            ref = line[0]
            if receipts:
                start, end, text = line[1], line[2], None
            else:
                text = line[-1]
                numbers = line[1:-1]
                start = numbers[0] if numbers else 0
                end = numbers[1] if len(numbers) > 1 else start + len(text)
            rows.append((ref, start, end, text, page.get('page_no'), 'quality' in page, page.get('quality'),
                         *((k in extras, extras.get(k)) for k in ROW_EXTRAS), extras.get('locator')))
    return rows


def packet(material):
    """The page view of one prepared packet; unchanged when no row list qualifies."""
    if not isinstance(material, dict):
        return material
    view = None
    for key in ('items', 'originals'):
        rows = material.get(key)
        if not isinstance(rows, list) or not rows:
            continue
        if all(_text_row(r) for r in rows):
            view = dict(material) if view is None else view
            view[key] = _pages(rows, receipts=False)
            view['line_format'] = LINE_FORMAT
        elif all(_receipt_row(r) for r in rows):
            notices = {r['previously_delivered_original'].get('notice') for r in rows}
            if len(notices) != 1:
                continue
            view = dict(material) if view is None else view
            view[key] = _pages(rows, receipts=True)
            view['delivered_format'] = DELIVERED_FORMAT
            notice = notices.pop()
            if notice is not None:
                view['delivered_notice'] = notice
    return material if view is None else view


class CompactView:
    """Cached, idempotent model view of a message list; host messages never change."""

    def __init__(self, steps):
        self.steps = steps
        self.cache = OrderedDict()
        self.fallbacks = set()

    def messages(self, messages):
        out, changed = [], False
        for message in messages:
            viewed = self.message(message)
            changed = changed or viewed is not message
            out.append(viewed)
        return out if changed else messages

    def message(self, message):
        if not isinstance(message, dict) or message.get('role') != 'user':
            return message
        content = message.get('content')
        if not isinstance(content, str) or '"prepared_materials"' not in content:
            return message
        if content in self.cache:
            self.cache.move_to_end(content)
            viewed = self.cache[content]
        else:
            viewed = self._view(content)
            self.cache[content] = viewed
            if len(self.cache) > CACHE_SIZE:
                self.cache.popitem(last=False)
        return message if viewed is None else dict(message, content=viewed)

    def _view(self, content):
        try:
            payload = json.loads(content)
        except ValueError:
            return None
        try:
            return self._build(content, payload)
        except Exception as exc:  # noqa: BLE001 -- any view fault sends the full form
            self._fallback(content, None, 'view_error:' + type(exc).__name__)
            return None

    def _build(self, content, payload):
        packets = payload.get('prepared_materials') if isinstance(payload, dict) else None
        if not isinstance(packets, list):
            return None
        viewed = [packet(m) for m in packets]
        if all(v is m for v, m in zip(viewed, packets)):
            return None
        result = encoded(dict(payload, prepared_materials=viewed))
        # Lossless self-check on what is actually sent: every host row must come
        # back, in order, from the serialized view.
        sent = json.loads(result)['prepared_materials']
        for host, view in zip(packets, sent):
            for key in ('items', 'originals'):
                rows = host.get(key) if isinstance(host, dict) else None
                pages = view.get(key) if isinstance(view, dict) else None
                if rows is pages or not isinstance(rows, list) or rows == pages:
                    continue
                if [visible(r) for r in rows] != expand(pages):
                    self._fallback(content, key, 'view_rows_mismatch')
                    return None
        return result

    def _fallback(self, content, key, reason):
        digest = hashlib.sha256(content.encode()).hexdigest()
        if digest not in self.fallbacks:
            self.fallbacks.add(digest)
            self.steps.append(dict(step='record_compact_view_fallback', payload_hash=digest, row_list=key,
                                   reason=reason, sent='full_form'))
