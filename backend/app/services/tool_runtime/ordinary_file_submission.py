"""Accept only structured results supported by actually delivered file text."""
from collections import Counter, defaultdict
from dataclasses import replace
import hashlib
import json

from app.schemas.author_shape import AuthorShape
from app.services.common_result_exit_service import seal_submission
from app.services.skill_brief import digest

SCHEMA = 'ordinary_file_result/v1'


def _target(source, manifest):
    if source.get('source_role') != 'object':
        return None
    locator = source.get('file_locator')
    if locator:
        if all(locator.get(key) == manifest[key]
                for key in ('file_id', 'file_sha256', 'material_revision', 'parser_revision')):
            return locator['unit_key']
        return None
    exact = manifest['source_identity'].get('exact') or {}
    if exact and (source.get('document_id'), source.get('parse_run_id'), source.get('projection_id')) == (
            exact['doc_id'], exact['active_parse_run_id'], exact['active_projection_id']):
        return source.get('chunk_id')
    return None


def coverage(reader):
    manifest = reader.manifest
    delivered = defaultdict(list)
    for window in reader.registry.delivery_windows.values():
        key = _target(window['source'], manifest)
        if key:
            delivered[key].extend(window['sent_ranges'])
    units = []
    for unit in manifest['units']:
        merged = _merged_ranges(delivered[unit['unit_key']])
        state = ('delivered' if merged == [[0, unit['length']]]
                 else 'partial' if merged else 'not_delivered')
        units.append(dict(unit_key=unit['unit_key'], ordinal=unit['ordinal'], state=state,
            page_no=unit['locator'].get('page_no'), sent_ranges=merged))
    return dict(expected=len(units) + len(manifest['gaps']), delivered=sum(unit['state'] == 'delivered' for unit in units),
        units=units, gaps=manifest['gaps'])


def _source(reader, claim):
    if not isinstance(claim, dict) or set(claim) not in ({'source_ref', 'quote'}, {'source_ref', 'start', 'end', 'quote'}):
        return None, 'invalid_source_claim'
    ref, quote = claim['source_ref'], claim['quote']
    if not isinstance(ref, str) or not isinstance(quote, str) or not quote.strip():
        return None, 'invalid_source_claim'
    start, end = claim.get('start'), claim.get('end')
    if 'start' not in claim:
        window = reader.registry.delivery_windows.get(ref)
        if not window:
            return None, 'source_not_actually_sent'
        text = window['text']
        offset = text.find(quote)
        if offset < 0 or text.find(quote, offset + 1) >= 0:
            return None, 'quote_not_unique_in_source'
        start = window['start'] + offset
        end = start + len(quote)
    if type(start) is not int or type(end) is not int or end - start != len(quote):
        return None, 'invalid_source_claim'
    host, error = reader.registry.resolve_window(ref, start=start, end=end, quote=quote, role='object')
    if not host:
        return None, error
    key = _target(host, reader.manifest)
    if not key or host['excerpt'] != quote or not reader.registry.get(ref):
        return None, 'source_identity_mismatch'
    return dict(source_ref=ref, unit_key=key, start=start, end=end, quote=quote, page_no=host.get('page_no')), None


def _claim(reader, value, field):
    reasons, citations = [], []
    if not isinstance(value, dict) or set(value) != {field, 'citations'}:
        return dict(state='blocked', reasons=['invalid_result_unit'], citations=[])
    submitted = value['citations']
    if isinstance(submitted, list) and 1 <= len(submitted) <= 15:
        for claim in submitted:
            source, error = _source(reader, claim)
            if error:
                reasons.append(error)
            elif source not in citations:
                citations.append(source)
    else:
        reasons.append('source_required')
    if reasons:
        # Drop the affected assertion even when another assertion in its row/
        # paragraph succeeds. Nothing authorized it as a whole.
        return dict(state='manual_required', reasons=sorted(set(reasons)), citations=[])
    return dict(state='verified', citations=citations, **{field: value[field]})


def _anchor(citations):
    anchors = sorted({(source['unit_key'], source['start'], source['end']) for source in citations})
    return anchors[0] if len(anchors) == 1 else None


def _adopt_citation(reader, citation):
    original_ref = citation['source_ref']
    receipt = reader.registry.get(original_ref)
    start, end, quote = (citation[field] for field in ('start', 'end', 'quote'))
    window = reader.registry.delivery_windows[original_ref]
    sent_start, sent_end = next((lo, hi) for lo, hi in _merged_ranges(window['sent_ranges'])
                                if lo <= start < end <= hi)
    ref = original_ref
    if receipt.delivery_window != (start, end):
        prefix = original_ref.split('-', 1)[0]
        ref = f'{prefix}-{digest([original_ref, start, end])[:32]}'
    locator = receipt.file_locator
    if locator:
        window_hash = hashlib.sha256(quote.encode()).hexdigest()
        narrowed = replace(receipt, source_ref=ref, excerpt=quote, delivery_window=(start, end),
            evidence_text_hash=window_hash, file_locator=dict(locator, start=start, end=end, window_hash=window_hash))
    else:
        narrowed = replace(receipt, source_ref=ref, excerpt=quote, delivery_window=(start, end),
                           sent_window=(sent_start, sent_end))
    citation['source_ref'] = ref
    return narrowed.to_public()


def _merged_ranges(ranges):
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _units(reader, shape, payload):
    if not isinstance(payload, dict):
        raise ValueError('ordinary_file_submission_invalid')
    if shape.kind == 'row':
        columns = [field.key for field in shape.fields]
        labels = {field.label: field.key for field in shape.fields}
        rows = payload.get('rows')
        if set(payload) != {'rows'} or not isinstance(rows, list) or len(rows) > 100 or not columns:
            raise ValueError('ordinary_file_submission_invalid')
        for raw in rows:
            cells = raw.get('cells') if isinstance(raw, dict) else None
            if isinstance(cells, dict) and set(cells) == labels.keys() and set(cells) != set(columns):
                cells = {labels[label]: value for label, value in cells.items()}
            if isinstance(cells, list) and len(cells) == len(columns):
                cells = dict(zip(columns, cells))
            if isinstance(cells, dict):
                cells = {key: str(value) if type(value) is int else value for key, value in cells.items()}
            if (not isinstance(cells, dict) or set(cells) != set(columns)
                    or any(not isinstance(value, str) or len(value) > 4000 for value in cells.values())
                    or not any(value.strip() for value in cells.values())):
                yield 'row', dict(state='blocked', reasons=['invalid_result_row'], citations=[])
            else:
                row = _claim(reader, {**raw, 'cells': cells}, 'cells')
                if 'cells' in row:
                    row['cells'] = {key: cells[key] for key in columns}
                yield 'row', row
        return
    sections = payload.get('sections')
    keys = [section.key for section in shape.sections]
    if (set(payload) != {'sections'} or not isinstance(sections, list)
            or any(not isinstance(section, dict) or set(section) != {'key', 'paragraphs'} for section in sections)
            or [section['key'] for section in sections] != keys):
        raise ValueError('ordinary_file_submission_invalid')
    for section in sections:
        paragraphs = section['paragraphs']
        if not isinstance(paragraphs, list) or len(paragraphs) > 60:
            raise ValueError('ordinary_file_submission_invalid')
        for paragraph in paragraphs:
            sentences = paragraph.get('sentences') if isinstance(paragraph, dict) else None
            if (not isinstance(sentences, list) or not 1 <= len(sentences) <= 40
                    or set(paragraph) != {'sentences'}):
                yield section['key'], dict(state='blocked', reasons=['invalid_result_paragraph'], citations=[])
                continue
            content = []
            for sentence in sentences:
                text = sentence.get('text') if isinstance(sentence, dict) else None
                if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                    content.append(dict(state='blocked', reasons=['invalid_result_sentence'], citations=[]))
                else:
                    content.append(_claim(reader, sentence, 'text'))
            citations = [item for sentence in content for item in sentence['citations']]
            yield section['key'], dict(state='verified' if all(s['state'] == 'verified' for s in content) else 'manual_required',
                sentences=content, citations=citations)


def submit(reader, payload, *, version, shape):
    reader.check_access()
    shape = AuthorShape.model_validate(shape)
    entries = list(_units(reader, shape, payload))
    anchors = [(key, _anchor(unit['citations'])) for key, unit in entries]
    counts = Counter(anchors)
    units, adopted = [], {}
    for ordinal, ((key, unit), anchor) in enumerate(zip(entries, anchors), 1):
        stable = anchor[1] is not None and counts[anchor] == 1
        identity = [reader.manifest['material_revision'], anchor if stable else [reader.registry.run_id, ordinal]]
        units.append(dict(unit, key=key, unit_id=digest(identity), pairable=stable))
        for citation in unit['citations']:
            receipt = _adopt_citation(reader, citation)
            adopted[receipt['source_ref']] = receipt
    accounted = coverage(reader)
    complete = bool(units and all(unit['state'] == 'verified' for unit in units)
        and accounted['expected'] and accounted['delivered'] == accounted['expected'])
    report = dict(schema_version=SCHEMA, shape=shape.model_dump(), units=units, coverage=accounted,
        completion=dict(status='complete' if complete else 'incomplete'))
    result = dict(status='success', output=json.dumps(report, ensure_ascii=False), output_object=report,
        evidence_floor_active=True,
        knowledge_grounding=dict(status='used' if adopted else 'not_used', scope='skill_kb', sources=list(adopted.values())),
        trace=dict(evidence_floor=dict(schema_version='evidence_floor/v1', needs_manual=not complete, findings=[])))
    return seal_submission(result, version=version, run_id=reader.registry.run_id, original_input=reader.manifest)


def is_complete(report):
    coverage = report.get('coverage') or {}
    units = report.get('units') or []
    expected = coverage.get('expected')
    return bool(type(expected) is int and expected > 0 and coverage.get('delivered') == expected
        and not coverage.get('gaps') and units and all(unit['state'] == 'verified' for unit in units))


def report_gaps(report):
    accounted = report.get('coverage') or {}
    notices = []
    for gap in accounted.get('gaps') or []:
        page = gap.get('page_no')
        location = f'原文第 {page} 页' if page else f"原文第 {gap['block']} 处" if gap.get('block') else '原文'
        kind = gap.get('kind') or gap.get('reason')
        if kind == 'ocr_page_unreliable':
            notices.append(f'{location}有内容未能读取，请换清晰原件后再试。')
        elif kind == 'unmapped_original_unit':
            notices.append(f'{location}有内容未纳入可核对原文，请重新解析或更换原件。')
        else:
            notices.append(f'{location}有内容暂不能核对，请更换可读取的原件。')
    for unit in accounted.get('units') or []:
        if unit['state'] != 'delivered':
            location = f"原文第 {unit['page_no']} 页" if unit.get('page_no') else f"原文第 {unit['ordinal']} 段"
            notices.append(f'{location}有内容未读完，请重新试跑。')
    units = report.get('units') or []
    if not units:
        notices.append('本次没有可交付的整理结果。')
    elif any(unit['state'] != 'verified' for unit in units):
        notices.append('部分结果还需核对原文。')
    if not is_complete(report):
        notices.append('此结果暂不能用于发布。')
    return list(dict.fromkeys(notices))
