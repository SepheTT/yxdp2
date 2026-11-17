"""Lossless physical table rows. No object classification or business rules."""
from __future__ import annotations

import hashlib
import json

from app.services.patient_record_search import _Cells, physical_text


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


class _PhysicalCells(_Cells):
    def __init__(self):
        super().__init__()
        self.issues = []

    def handle_starttag(self, tag, attrs):
        if tag in ('td', 'th') and not self.hidden:
            for key, value in attrs:
                if key in ('rowspan', 'colspan'):
                    try:
                        if not 1 <= int(value) <= 100:
                            raise ValueError('span')
                    except (ValueError, TypeError):
                        self.issues.append('invalid_html_span')
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag == 'tr' and self.row == [] and not self.hidden:
            self.issues.append('html_row_without_cells')
        super().handle_endtag(tag)


def _raw_rows(unit, *, legacy=False):
    """Read the full selected representation, never the 500-row UI projection."""
    ref = unit.get('table_ref') or {}
    raw = ref.get('raw_structure') or {}
    if raw.get('rows') and (legacy or not raw.get('html')):
        return [[dict(text=str(v) if v is not None else '', col_span=1, row_span=1)
                 for v in row] for row in raw['rows']], []
    if legacy:
        return unit.get('table_rows') or [], []
    html = raw.get('html') or ((ref.get('ocr_structure_reference') or {}).get('raw_structure') or {}).get('html')
    parser = _PhysicalCells()
    if html:
        parser.feed(html)
        parser.close()
    return parser.rows, parser.issues


def raw_rows(unit, *, legacy=False):
    return _raw_rows(unit, legacy=legacy)[0]


def _native_spans(unit, rows):
    """Only exact, complete native cell geometry proves merged-cell ownership."""
    raw = (unit.get('table_ref') or {}).get('raw_structure') or {}
    boxes = raw.get('cells')
    if not raw.get('rows') or not boxes or raw.get('html'):
        return None
    try:
        xs = sorted({v for b in boxes if b is not None for v in (b[0], b[2])})
        ys = sorted({v for b in boxes if b is not None for v in (b[1], b[3])})
        if len(xs)-1 != raw.get('col_count') or len(ys)-1 != len(rows):
            return None
        if any(len(r) != len(xs)-1 for r in rows):
            return None
        result = {}
        for b in boxes:
            if b is None:
                continue
            r, c = ys.index(b[1]), xs.index(b[0])
            rs, cs = ys.index(b[3])-r, xs.index(b[2])-c
            if rs < 1 or cs < 1 or (r, c) in result:
                return None
            result[r, c] = (rs, cs)
        covered = set()
        for (r, c), (rs, cs) in result.items():
            for y in range(r, r+rs):
                for x in range(c, c+cs):
                    if (y, x) in covered:
                        return None
                    covered.add((y, x))
        if len(covered) != len(rows)*(len(xs)-1):
            return None
        return result
    except (TypeError, ValueError, IndexError):
        return None


def physical_rows(unit):
    """Unicode code-point spans into physical_text(table_text), including headers.

    A cell's source remains its original row even when an explicit rowspan owns
    a slot on a later row. Blank cells never borrow neighbouring values.
    """
    raw, parse_issues = _raw_rows(unit)
    text = physical_text(unit, 'table_text')
    lines = [' '.join(c['text'] for c in row) for row in raw]
    if '\n'.join(lines) != text:
        return dict(rows=[], text=text, issues=['table_text_mismatch'], width=0)
    native = _native_spans(unit, raw)
    occupied, result, issues = {}, [], list(parse_issues)
    structure = (unit.get('table_ref') or {}).get('raw_structure') or {}
    if structure.get('rows') and not structure.get('html'):
        if structure.get('row_count') is not None and structure['row_count'] != len(raw):
            issues.append('native_row_count_mismatch')
        if structure.get('col_count') is not None and any(len(r) != structure['col_count'] for r in raw):
            issues.append('native_column_count_mismatch')
        if structure.get('cells') and native is None:
            issues.append('native_cell_geometry_unverified')
    offset = 0
    for number, (cells, line) in enumerate(zip(raw, lines)):
        anchors, cursor, column = [], offset, 0
        for index, cell in enumerate(cells):
            value = cell['text']
            if native is not None and (number, index) not in native:
                # Native rows retain placeholder separators in table_text.
                if value.strip():
                    issues.append('nonempty_merged_placeholder')
                cursor += len(value)+1
                continue
            if native is not None:
                column = index
                rs, cs = native[number, index]
            else:
                while (number, column) in occupied:
                    column += 1
                rs, cs = cell.get('row_span', 1), cell.get('col_span', 1)
            anchor = dict(cell, row_no=number, cell_no=index, column=column,
                          row_span=rs, col_span=cs, char_start=cursor, char_end=cursor+len(value))
            anchors.append(anchor)
            if number+rs > len(raw):
                issues.append('rowspan_outside_table')
            for y in range(number, min(number+rs, len(raw))):
                for x in range(column, column+cs):
                    if (y, x) in occupied:
                        issues.append('overlapping_cells')
                    occupied[y, x] = anchor
            column += cs
            cursor += len(value)+1
        result.append(dict(row_no=number, raw_cells=cells, cells=[c['text'] for c in cells],
                           anchors=anchors, text=line, char_start=offset,
                           char_end=min(offset+len(line)+1, len(text))))
        offset += len(line)+1
    width = max((c+1 for _, c in occupied), default=0)
    for row in result:
        row['slots'] = [occupied.get((row['row_no'], c)) for c in range(width)]
        row['structure_issues'] = sorted(set(issues + (
            ['incomplete_row_topology'] if any(s is None for s in row['slots']) else [])))
    return dict(rows=result, text=text, width=width, issues=sorted(set(issues)),
                native_geometry_verified=native is not None)


def document_tables(snapshot, documents):
    """Only units from the already selected page_reading_view; no text dedup."""
    for document in documents:
        for unit in sorted((u for u in snapshot.get('units', []) if u['unit_id'] in document.get('unit_ids', [])),
                           key=lambda u: (u['page_no'], u.get('order_index', 0), u['unit_id'])):
            if unit['unit_type'] == 'table':
                yield document, unit


def legacy_order_rows(snapshot):
    """Compatibility interpretation only. New PDF adapters use physical_rows."""
    rows, limitations = [], []
    docs = [d for d in snapshot.get('documents', []) if '医嘱单' in d.get('document_type', '')]
    for d, u in document_tables(snapshot, docs):
        grid = raw_rows(u, legacy=True)
        header = next((i for i, r in enumerate(grid) if any('医嘱内容' in c['text'] for c in r)), None)
        if header is None:
            limitations.append(dict(code='unrecognised_order_table', page_no=u['page_no'], unit_id=u['unit_id']))
        start = header+1 if header is not None else 0
        for n, r in enumerate(grid[start:], start):
            cells, malformed = [], False
            for c in r:
                cells.append(c['text'])
                span = c.get('col_span', 1)
                malformed |= span != 1 or c.get('row_span', 1) != 1
                cells.extend(['']*(span-1))
            if not any(c.strip() for c in cells):
                continue
            known = header is not None and len(cells) in (6, 7, 9, 10) and not malformed
            fields, columns = {}, {}
            if known:
                fields['start_time'] = ' '.join(cells[:2]).strip() or None
                columns['start_time'] = [0, 1]
                if '长期' in d['document_type']:
                    fields['stop_time'] = ' '.join(cells[5:7]).strip() or None
                    columns['stop_time'] = [5, 6]
                else:
                    fields['recorded_execution_time'] = cells[4] or None
                    columns['recorded_execution_time'] = [4]
            rows.append(dict(document_id=d['document_id'], document_type=d['document_type'], page_no=u['page_no'],
                unit_id=u['unit_id'], table_id=(u.get('content') or {}).get('table_id', u['unit_id']), row_no=n,
                physical_row=n-start+1, order_index=u.get('order_index', 0), cells=cells,
                name_raw=cells[2] if known else ' | '.join(cells), fields=fields, field_columns=columns,
                source_role='order', order_type='long_term' if '长期' in d['document_type'] else 'temporary' if '临时' in d['document_type'] else 'unknown',
                structure_defect=bool(u.get('structure_defect') or not known), scan_origin=bool(u.get('table_scan_origin') or u.get('scan_origin')),
                source_hash=hashlib.sha256(json.dumps(r, ensure_ascii=False, sort_keys=True).encode()).hexdigest()))
    return rows, limitations
