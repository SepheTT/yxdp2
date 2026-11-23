"""Read-time projection of lossless M2-B units; never writes or regrades pages.

Historical artifacts remain the audit representation. OCR's normalized display
coordinates are usable when conversion and page mapping validate (including
sideways content); transcription confidence is independent of location quality.
"""
from __future__ import annotations

import copy
import math

import fitz

_ALIGNMENT = {'结构来自 OCR、数值尚未对齐', '表格结构与原文数值尚未对齐'}
_LOCATION = '坐标仅供候选定位，需核对原页'
_TABLE_STRUCTURE_NOTE = '表格结构由图像识别得到，数值以原文文字为准。'
# M2-A also records candidate status and numeric alignment in structure_issues.
# Neither proves that rows, columns or merged cells are wrong.
_DEFECT_MARKERS = ('行列冲突', '合并关系异常', '合并单元格异常',
                   '结构缺失', '解析失败', '单元格越界', '表格没有 HTML 单元格')


def _structure_defect(issues):
    return any(any(marker in issue for marker in _DEFECT_MARKERS)
               for issue in issues if isinstance(issue, str))


def _numbers(value, size):
    return (isinstance(value, (list, tuple)) and len(value) == size
            and all(type(v) in (int, float) and math.isfinite(v) for v in value))


def _inside(box, width, height):
    return (_numbers(box, 4) and type(width) in (int, float) and type(height) in (int, float)
            and math.isfinite(width) and math.isfinite(height)
            and 0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)


def _coordinates(unit, transcript, block=None):
    content = (block or unit)['content']
    source = unit['source']
    geometry = transcript.get('geometry') or {}
    coordinates = unit.get('coordinates') or {}
    bbox = content.get('bbox')
    visual = content.get('visual_bbox')
    reason = None
    ocr = source.get('method') == 'ocr'
    raw = content.get('raw') or {}
    local = transcript.get('raw_response_page_no')
    mapping_bad = (source.get('page_no') != transcript.get('page_no')
        or any(s.get('code') == 'page_mapping_anomaly' and s.get('triggered')
               for s in transcript.get('quality_signals', []))
        or (ocr and source.get('raw_response_page_no') != local)
        or (ocr and 'page_idx' in raw and
            (type(raw['page_idx']) is not int or type(local) is not int or raw['page_idx'] != local-1)))
    if mapping_bad:
        reason = 'page_mapping_anomaly'
    else:
        try:
            if ocr and raw:
                normalized = raw.get('bbox')
                if not _inside(normalized, 1000, 1000):
                    reason = 'invalid_or_missing_bbox'
                else:
                    visual = [normalized[i] * geometry['display_width' if i % 2 == 0 else 'display_height']/1000
                              for i in range(4)]
                    matrix = geometry.get('derotation_matrix')
                    if not _numbers(matrix, 6) or abs(matrix[0]*matrix[3]-matrix[1]*matrix[2]) < 1e-12:
                        raise ValueError('invalid transform')
                    bbox = list(fitz.Rect(visual) * fitz.Matrix(matrix))
            elif bbox is not None:
                matrix = geometry.get('rotation_matrix')
                if not _numbers(matrix, 6) or abs(matrix[0]*matrix[3]-matrix[1]*matrix[2]) < 1e-12:
                    raise ValueError('invalid transform')
                visual = list(fitz.Rect(bbox) * fitz.Matrix(matrix))
            if not reason and not (_inside(bbox, geometry.get('width'), geometry.get('height'))
                                   and _inside(visual, geometry.get('display_width'), geometry.get('display_height'))):
                reason = 'invalid_or_missing_bbox'
        except (KeyError, TypeError, ValueError, OverflowError):
            reason = 'coordinate_conversion_unavailable'
    coordinates.update(bbox=bbox if not reason else None, visual_bbox=visual if not reason else None,
                       coordinate_space='pymupdf_unrotated_points', geometry=geometry,
                       can_highlight=reason is None, location_reason=reason or 'in_bounds_page_mapping_valid')
    unit['coordinates'] = coordinates
    unit['quality']['location_quality'] = 'unavailable' if reason else 'exact'
    unit['usage_restrictions'] = [r for r in unit['usage_restrictions'] if r != _LOCATION]
    if reason:
        unit['usage_restrictions'].append('仅定位到页：坐标缺失、越界、无法换算或页号映射异常')


def _coverage(inner, outer):
    if not _numbers(inner, 4) or not _numbers(outer, 4):
        return 0
    a, b = fitz.Rect(inner), fitz.Rect(outer)
    return (a & b).get_area() / a.get_area() if a.get_area() > 0 else 0


def _reading_units(units, method, selected_source):
    selected = [u for u in units if u['source'].get('method') == method]
    blocks = [u for u in selected if u['source']['collection'] in ('blocks', 'selected_text')]
    tables = [u for u in selected if u['source']['collection'] == 'tables']
    consumed, output = set(), []
    for table in tables:
        original = table['content']
        if method == 'ocr':
            linked = [u for u in blocks if u['content'].get('block_id') == original.get('table_id')]
        else:
            # Native table rows are separate blocks; replace only rows contained
            # in this table, preserving their original IDs and authoritative text.
            linked = [u for u in blocks if u['unit_id'] not in consumed
                      and _coverage(u['content'].get('bbox'), original.get('bbox')) >= .8]
        table['related_unit_ids'] = [u['unit_id'] for u in linked] + [table['unit_id']]
        if linked:
            table['order_index'] = min(u['order_index'] for u in linked)
            consumed.update(u['unit_id'] for u in linked)
        if method == 'text_layer':
            if linked:
                table['full_text'] = '\n'.join(u['full_text'] for u in linked)
                markers=[]; offset=0
                for u in linked:
                    markers.extend({**m, 'char_offset':offset+m['char_offset']}
                                   for m in u['content'].get('inline_images', []))
                    offset += len(u['full_text'])+1
                if markers: table['content']['inline_images']=markers
            supplements = [u for u in units if u['source']['collection'] == 'tables'
                           and u['source'].get('method') == 'ocr'
                           and _coverage(original.get('bbox'), u['content'].get('bbox')) >= .8]
            if supplements:
                # OCR cell values are explicitly reference-only, never native text.
                table['table_ref']['ocr_structure_reference'] = {
                    'unit_id': supplements[0]['unit_id'],
                    'raw_structure': supplements[0]['table_ref']['raw_structure'],
                    'values_authoritative': False}
                table['related_unit_ids'].append(supplements[0]['unit_id'])
                if '结构来自 OCR、数值尚未对齐' not in table['usage_restrictions']:
                    table['usage_restrictions'].append('结构来自 OCR、数值尚未对齐')
                table['content'].setdefault('structure_issues', []).append('结构来自 OCR、数值尚未对齐')
                table['quality']['numeric_alignment'] = 'not_aligned'
                if method == selected_source:
                    table['structure_note'] = _TABLE_STRUCTURE_NOTE
        output.append(table)
    output.extend(u for u in blocks if u['unit_id'] not in consumed)
    return sorted(output, key=lambda u: (u['order_index'], u['unit_id']))


def page_reading_view(transcript, units, *, view='reading', include_inline_images=False):
    """Return derived UI fields; raw content/transcript and all stored units survive."""
    transcript = transcript or {}
    selected_source = transcript.get('selected_source')
    projected = copy.deepcopy(units)
    # M4 and document-structure callers keep their byte-identical input view.
    if not include_inline_images:
        transcript = {**transcript, 'quality_signals': [s for s in transcript.get('quality_signals', [])
                      if s.get('code') != 'inline_handwriting']}
        for unit in projected:
            unit['content'].pop('inline_images', None)
    # Only OCR gives a table and its layout block the same ID; text-layer table and
    # block IDs are separate sequences ("native:0" table != "native:0" text block).
    blocks = {u['content'].get('block_id'): u for u in projected
              if u['source']['collection'] == 'blocks' and u['source'].get('method') == 'ocr'}
    tables = {u['content'].get('table_id'): u for u in projected
              if u['source']['collection'] == 'tables' and u['source'].get('method') == 'ocr'}
    from app.services.patient_record_search import table_rows, table_text
    from app.services.patient_record_scan_hint import unit_recognition, unit_scan_origin, page_handwriting_signal
    for unit in projected:
        content = unit['content']
        ocr = unit['source'].get('method') == 'ocr'
        unit['recognition'] = unit_recognition(unit, transcript)
        unit['scan_origin'] = unit_scan_origin(unit, transcript)
        unit['page_handwriting_signal'] = page_handwriting_signal(transcript)
        block = blocks.get(content.get('table_id')) if ocr and content.get('table_id') else None
        if selected_source == 'ocr':
            unit['usage_restrictions'] = [r for r in unit['usage_restrictions'] if r not in _ALIGNMENT]
        if unit['unit_type'] == 'table':
            issues = list(content.get('structure_issues') or [])
            counterpart = block or (tables.get(content.get('block_id')) if ocr and content.get('block_id') else None)
            if counterpart:
                issues.extend(counterpart['content'].get('structure_issues') or [])
            unit['structure_defect'] = _structure_defect(issues)
            unit['structure_note'] = (_TABLE_STRUCTURE_NOTE if selected_source != 'ocr'
                                      and any(r in _ALIGNMENT for r in issues) else None)
            structural = [r for r in issues if r not in _ALIGNMENT]
            unit['quality']['structure_quality'] = 'needs_review' if structural else 'available'
            unit['quality']['numeric_alignment'] = ('not_aligned' if any(
                r in _ALIGNMENT for r in unit['usage_restrictions']) else 'not_applicable')
            unit['table_rows'] = table_rows(unit)
            unit['raw_table_text'] = table_text(unit) or unit['full_text']
            unit['table_recognition'] = unit_recognition(unit, transcript, 'table_text')
            unit['table_scan_origin'] = unit_scan_origin(unit, transcript, 'table_text')
        _coordinates(unit, transcript, block)
    other = []
    for method in dict.fromkeys(u['source'].get('method') for u in projected):
        if method != selected_source:
            other.extend(_reading_units(copy.deepcopy(projected), method, selected_source))
    reading = _reading_units(copy.deepcopy(projected), selected_source, selected_source)
    for unit in reading:
        if unit['unit_type'] == 'table':
            unit['table_rows'] = table_rows(unit)
            unit['raw_table_text'] = table_text(unit) or unit['full_text']
    if selected_source == 'ocr':
        for unit in reading + other:
            if 'structure_issues' in unit['content']:
                unit['content']['structure_issues'] = [r for r in unit['content']['structure_issues'] if r not in _ALIGNMENT]
    return {'view':view, 'selected_source':selected_source,
            'units':projected if view == 'all' else reading,
            'other_text':other,
            'other_text_description':'页面上的其他文字（可能是水印或页眉）',
            'other_text_collapsed_by_default':True}


def snapshot_reading_view(version, snapshot, units, document):
    """Raw text and code-point locations; no PDF projection or citation receipt."""
    return {'source_kind':'mda_medcase','version_id':version['version_id'],
            'parse_run_id':version['parse_run_id'],'voided':version['status']=='voided',
            'document':document,'units':[{**u,'source':{**u['source'],'locator':{
                **u['source']['locator'],'record_document_id':document['document_id']}}} for u in units]}


def public_snapshot_reading(value, *, is_admin):
    """Keep raw snapshot fields inside trusted readers or the admin UI."""
    if is_admin or value.get('source_kind') != 'mda_medcase':
        return value
    result = {key: item for key, item in value.items() if key not in {'raw', 'data_json'}}
    result['units'] = [
        {**unit, 'content': {key: item for key, item in (unit.get('content') or {}).items()
                             if key not in {'data_json', 'raw_metadata'}}}
        for unit in value.get('units', [])
    ]
    return result
