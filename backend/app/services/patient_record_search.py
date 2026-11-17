"""Small, version-bound literal search over the selected reading projection."""
from __future__ import annotations

from html.parser import HTMLParser
import json


class _Cells(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.cell = None
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style', 'svg', 'template'}:
            self.hidden += 1
        if self.hidden:
            return
        if tag == 'tr':
            self.row = []
        if tag in {'td', 'th'} and self.row is not None:
            attrs = dict(attrs)
            def span(key):
                try:
                    value = int(attrs.get(key, 1))
                    return value if 1 <= value <= 100 else 1
                except (TypeError, ValueError):
                    return 1
            self.cell = {'text':'', 'row_span':span('rowspan'),
                         'col_span':span('colspan'), 'header':tag == 'th'}

    def handle_data(self, data):
        if self.cell is not None and not self.hidden:
            self.cell['text'] += data

    def handle_endtag(self, tag):
        if tag in {'script', 'style', 'svg', 'template'}:
            self.hidden = max(0, self.hidden - 1)
        if self.hidden:
            return
        if tag in {'td', 'th'} and self.cell is not None and self.row is not None:
            cell = self.cell
            cell['text'] = cell['text'].strip()
            cell['state'] = ('blank' if not cell['text'] else
                             'unrecognized' if cell['text'] in {'无法识别', '未识别', '识别失败'} else 'text')
            self.row.append(cell)
            self.cell = None
        if tag == 'tr' and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None


def table_rows(unit):
    if unit.get('structure_defect'):
        return None
    ref = unit.get('table_ref') or {}
    raw = ref.get('raw_structure') or {}
    ocr_raw = (ref.get('ocr_structure_reference') or {}).get('raw_structure') or {}
    html = raw.get('html') or ocr_raw.get('html')
    if not html:
        return None
    parser = _Cells()
    parser.feed(html)
    return parser.rows[:500] or None


def table_text(unit):
    ref = unit.get('table_ref') or {}
    raw = ref.get('raw_structure') or {}
    ocr_raw = (ref.get('ocr_structure_reference') or {}).get('raw_structure') or {}
    html = raw.get('html') or ocr_raw.get('html')
    if not html:
        return raw.get('text') or ocr_raw.get('text') or ''
    parser = _Cells()
    parser.feed(html)
    return '\n'.join(' '.join(cell['text'] for cell in row) for row in parser.rows) or raw.get('text') or ocr_raw.get('text') or ''



def physical_text(unit, representation):
    """Text of one stored unit, excluding serialized structural metadata."""
    raw = (unit.get('table_ref') or {}).get('raw_structure') or {}
    if representation == 'table_text':
        if raw.get('rows') and not raw.get('html'):
            return '\n'.join(' '.join(str(value) if value is not None else '' for value in row)
                             for row in raw['rows'])
        return table_text(unit)
    original = unit.get('full_text') or ''
    if unit.get('unit_type') == 'table':
        if original == raw.get('html'):
            return ''
        try:
            if raw and json.loads(original) == raw:
                return ''
        except (ValueError,TypeError):
            pass
    return original


def default_physical_text(unit):
    """The ordinary reader's default representation and exact physical text."""
    text = physical_text(unit, 'full_text')
    if unit.get('unit_type') == 'table' and not text:
        return 'table_text', physical_text(unit, 'table_text')
    return 'full_text', text


def search_representation(unit, query, *, physical=False):
    original = physical_text(unit,'full_text') if physical else unit.get('full_text') or ''
    if unit.get('unit_type') != 'table':
        return 'full_text', original
    raw = (unit.get('table_ref') or {}).get('raw_structure') or {}
    if original == raw.get('html'):
        original = ''
    cells = physical_text(unit,'table_text') if physical else table_text(unit)
    if cells.count(query) > original.count(query) or not original:
        return 'table_text', cells
    return 'full_text', original


def searchable_text(unit, query, *, physical=False):
    return search_representation(unit, query, physical=physical)[1]


def find_matches(units, query, *, physical=False):
    """Literal, case-sensitive, overlapping matches; no tokenization or HTML markup."""
    if not query:
        return []
    matches = []
    for unit in units:
        haystack = searchable_text(unit, query, physical=physical)
        start = 0
        while (position := haystack.find(query, start)) >= 0:
            end = position + len(query)
            matches.append({'unit_id':unit['unit_id'], 'page_no':unit['page_no'],
                            'match_start':position, 'match_end':end,
                            'snippet':{'before':haystack[max(0,position-35):position],
                                       'match':haystack[position:end], 'after':haystack[end:end+35]},
                            'can_highlight':bool((unit.get('coordinates') or {}).get('can_highlight'))})
            start = position + 1
    return matches


def completeness(rows, structure, *, manifest=None):
    if manifest is not None:
        return {"source_kind":"mda_medcase","status":"empty" if not manifest["detail_count"] else
                "complete" if structure.get("status")=="complete" and not manifest["unreadable_count"] else "partial",
                "directory_complete":structure.get("status")=="complete",
                "detail_count":manifest["detail_count"],"searched_units":manifest["unit_count"],
                "empty_details":manifest["empty_count"],"unreadable_details":manifest["unreadable_count"],
                "unsearched_details":0,"empty_source":not manifest["detail_count"],"failed_pages":0,"processing_pages":0}
    return {'failed_pages':sum(r['status']=='failed' for r in rows),
            'processing_pages':sum(r['status'] in {'pending', 'running', 'retry_pending'} for r in rows),
            'directory_complete':structure.get('status')=='complete'}


def find_snapshot_matches(units, query):
    """Search a complete detail, so a segmentation boundary cannot hide a hit.

    The primary locator covers only its real unit intersection. Additional
    intersections and the full-detail range are navigation, never source_refs.
    """
    if not query: return []
    details={}
    for unit in units:
        details.setdefault(unit['source']['locator']['detail_id'],[]).append(unit)
    matches=[]
    for selected in details.values():
        text=''.join(u['full_text'] for u in selected)
        start=0
        while (position:=text.find(query,start))>=0:
            end=position+len(query); locators=[]
            for u in selected:
                loc=u['source']['locator'];a=max(position,loc['detail_start']);b=min(end,loc['detail_end'])
                if a<b: locators.append({**loc,'start':a-loc['detail_start'],'end':b-loc['detail_start']})
            first=locators[0]
            matches.append({'unit_id':first['unit_id'],'page_no':None,
                'match_start':first['start'],'match_end':first['end'],
                'detail_match_start':position,'detail_match_end':end,'locators':locators,
                'snippet':{'before':text[max(0,position-35):position],'match':text[position:end],'after':text[end:end+35]},
                'can_highlight':True})
            start=position+1
    return matches
