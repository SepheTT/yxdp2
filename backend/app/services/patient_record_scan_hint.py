"""Read-time provenance for content shown as patient-record text."""
import json

from app.core.database import fetch_all

SCAN_HINT = '扫描识别，关键内容请看原件'
HANDWRITING_HINT = '本页疑似手写，关键内容请看原件'
INLINE_HANDWRITING_HINT = '本页含手写内容，关键内容请看原页'


def _signals(page):
    signals = (page or {}).get('quality_signals')
    if signals is None:
        signals = (page or {}).get('quality_signals_json') or []
        if isinstance(signals, str):
            signals = json.loads(signals)
    return signals


def page_handwriting_signal(page):
    return any(s.get('code') in {'suspected_handwriting', 'inline_handwriting'} and s.get('triggered') is True
               for s in _signals(page))


def page_handwriting_hint(page):
    if any(s.get('code') == 'inline_handwriting' and s.get('triggered') is True for s in _signals(page)):
        return INLINE_HANDWRITING_HINT
    return HANDWRITING_HINT if page_handwriting_signal(page) else ''


def page_scan_origin(page):
    if (page or {}).get('recognition_method') == 'ocr':
        return True
    return ((page or {}).get('recognition_method') == 'text_layer+ocr' and
            any(s.get('code') == 'native_layout' and
                isinstance((s.get('value') or {}).get('image_coverage'), (int, float)) and
                s['value']['image_coverage'] >= .95 for s in _signals(page)))


def unit_recognition(unit, page=None, representation=None, *, physical=False):
    """Trust the stored unit method; use a page only for missing legacy provenance."""
    method = (unit.get('source') or {}).get('method')
    if method == 'ocr':
        return 'ocr'
    if method == 'text_layer':
        if representation == 'table_text':
            ref = unit.get('table_ref') or {}
            raw = ref.get('raw_structure') or {}
            ocr = (ref.get('ocr_structure_reference') or {}).get('raw_structure') or {}
            if ocr.get('html') and not raw.get('html') and (not physical or not raw.get('rows')):
                return 'ocr'
        return None
    if (page or {}).get('recognition_method') == 'ocr':
        return 'ocr'
    return None


def unit_scan_origin(unit, page=None, representation=None, *, physical=False):
    if unit_recognition(unit, page, representation, physical=physical) == 'ocr':
        return True
    # Some scan PDFs contain a pre-existing, inaccurate OCR text layer. The
    # extractor calls it text_layer, but a near-full-page raster is the source.
    if (unit.get('source') or {}).get('method') != 'text_layer':
        return False
    return page_scan_origin(page) and (page or {}).get('recognition_method') == 'text_layer+ocr'


def annotate_fact_sources(conn, parse_run_id, facts):
    """Resolve fact citations against immutable content units, without rewriting facts."""
    sources = [source for fact in facts for source in fact.get('sources', [])]
    ids = list(dict.fromkeys(source['unit_id'] for source in sources if source.get('unit_id')))
    if not ids:
        return facts
    rows = fetch_all(conn, '''SELECT u.unit_id,u.source_json,p.recognition_method,p.quality_signals_json
        FROM document_content_units u JOIN document_parse_pages p
          ON p.parse_run_id=u.parse_run_id AND p.page_no=u.page_no
        WHERE u.parse_run_id=%s AND u.unit_id=ANY(%s)''', (parse_run_id, ids))
    origins = {}
    for row in rows:
        raw = row['source_json']
        unit = {'source': json.loads(raw) if isinstance(raw, str) else raw}
        origins[row['unit_id']] = (unit_recognition(unit, row), unit_scan_origin(unit, row),
                                   # Inline-image hints belong to transcription/Source QA,
                                   # not the third-layer fact presentation.
                                   any(s.get('code') == 'suspected_handwriting' and s.get('triggered') is True
                                       for s in _signals(row)))
    for source in sources:
        recognition, scan_origin, handwriting = origins.get(source.get('unit_id'), (None, False, False))
        if recognition == 'ocr':
            source['recognition'] = 'ocr'
        if scan_origin:
            source['scan_origin'] = True
        if handwriting:
            source['page_handwriting_signal'] = True
    return facts
