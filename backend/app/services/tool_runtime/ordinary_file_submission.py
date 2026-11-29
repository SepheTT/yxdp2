"""Accept only structured results supported by actually delivered file text."""
from collections import Counter, defaultdict
from dataclasses import replace
import hashlib
import json
import math

from app.schemas.author_shape import AuthorShape
from app.services.common_result_exit_service import seal_submission
from app.services.skill_brief import digest

SCHEMA = 'ordinary_file_result/v1'


class InvalidSubmission(ValueError):
    def __init__(self, *details):
        super().__init__('ordinary_file_submission_invalid')
        self.details = list(details)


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


def submission_example(shape):
    sentence = dict(text='<逐字可核的整理内容>',
                    citations=[dict(source_ref='<本次已读的 source_ref>', quote='<逐字原句>')])
    if shape.kind == 'row':
        return dict(rows=[dict(cells={field.key: '<字段文本>' for field in shape.fields},
                               citations=sentence['citations'])])
    return dict(sections=[dict(key=section.key, paragraphs=[dict(sentences=[sentence])] if index == 0 else [])
                          for index, section in enumerate(shape.sections)])


def _keys(value, expected, field):
    if not isinstance(value, dict):
        return [dict(code='expected_object', field=field, received_type=type(value).__name__)]
    missing, extra = sorted(expected - value.keys()), sorted(value.keys() - expected)
    if missing or extra:
        return [dict(code='unexpected_keys', field=field, missing_keys=missing, extra_keys=extra)]
    return []


def _blocked(reason, details, *, normalized=False):
    result = dict(state='blocked', reasons=[reason], details=details, citations=[])
    if normalized:
        result['normalized'] = True
    return result


def _as_text(value):
    if value is None:
        return ''
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return str(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return '、'.join(value)
    return value


def _text_issue(value, field):
    if not isinstance(value, str):
        return dict(code='expected_string', field=field, received_type=type(value).__name__)
    if len(value) > 4000:
        return dict(code='string_too_long', field=field, max_length=4000)
    return None


def _split_cells(cells, width):
    if isinstance(cells, list) and cells:
        if all(isinstance(item, dict) for item in cells):
            return cells
        if all(isinstance(item, list) and len(item) == width for item in cells):
            # A square array can also be one positional row of string lists.
            if len(cells) != width or any(not isinstance(item, str) for row in cells for item in row):
                return cells
    return None


def _row(reader, raw, columns, labels, split):
    normalized = split
    cells = raw['cells']
    if isinstance(cells, dict) and cells.keys() == labels.keys() and cells.keys() != set(columns):
        cells = {labels[label]: value for label, value in cells.items()}
        normalized = True
    elif isinstance(cells, list):
        if not split and cells and all(isinstance(item, list) and len(item) == len(columns) for item in cells):
            return _blocked('invalid_result_row', [dict(code='nested_cells', field='cells',
                received_type='list', expected='每行使用一个字段键对象，多行分别放入 rows')])
        if len(cells) == len(columns):
            cells = dict(zip(columns, cells))
            normalized = True
    details = _keys(cells, set(columns), 'cells')
    if details:
        if isinstance(cells, list):
            details[0].update(expected='每行使用一个字段键对象，多行分别放入 rows')
        return _blocked('invalid_result_row', details, normalized=normalized)
    values = {key: _as_text(cells[key]) for key in columns}
    normalized = normalized or any(values[key] is not cells[key] for key in columns)
    details = [issue for key, value in values.items() if (issue := _text_issue(value, key))]
    if not details and not any(value.strip() for value in values.values()):
        details = [dict(code='empty_row', field='cells', expected='至少一个字段含非空文本')]
    if details:
        return _blocked('invalid_result_row', details, normalized=normalized)
    result = _claim(reader, dict(raw, cells=values), 'cells')
    if normalized:
        result['normalized'] = True
    return result


def _sentence(reader, sentence):
    details = _keys(sentence, {'text', 'citations'}, 'sentence')
    if details:
        return _blocked('invalid_result_sentence', details)
    value = _as_text(sentence['text'])
    normalized = value is not sentence['text']
    issue = _text_issue(value, 'text')
    if issue or not value.strip():
        return _blocked('invalid_result_sentence', [issue or dict(code='empty_text', field='text')],
                        normalized=normalized)
    result = _claim(reader, dict(sentence, text=value), 'text')
    if normalized:
        result['normalized'] = True
    return result


def _units(reader, shape, payload):
    container = 'rows' if shape.kind == 'row' else 'sections'
    details = _keys(payload, {container}, 'submission')
    if details:
        raise InvalidSubmission(*details)
    if not isinstance(payload[container], list):
        raise InvalidSubmission(dict(code='expected_array', field=container,
                                     received_type=type(payload[container]).__name__))
    if shape.kind == 'row':
        columns = [field.key for field in shape.fields]
        if not columns:
            raise InvalidSubmission(dict(code='row_shape_has_no_fields', field='cells'))
        labels = {field.label: field.key for field in shape.fields}
        count = 0
        for raw in payload['rows']:
            details = _keys(raw, {'cells', 'citations'}, 'row')
            split = None if details else _split_cells(raw['cells'], len(columns))
            count += len(split) if split else 1
            if count > 100:
                raise InvalidSubmission(dict(code='too_many_rows', field='rows', max_items=100))
            if details:
                yield 'row', _blocked('invalid_result_unit', details)
                continue
            for cells in split or [raw['cells']]:
                yield 'row', _row(reader, dict(raw, cells=cells), columns, labels, split is not None)
        return
    sections = payload['sections']
    keys = [section.key for section in shape.sections]
    for index, section in enumerate(sections, 1):
        details = _keys(section, {'key', 'paragraphs'}, 'section')
        if details:
            raise InvalidSubmission(*(dict(issue, section_index=index) for issue in details))
    if [section['key'] for section in sections] != keys:
        raise InvalidSubmission(dict(code='unexpected_section_keys', field='sections', expected_keys=keys))
    for section in sections:
        paragraphs = section['paragraphs']
        if not isinstance(paragraphs, list):
            raise InvalidSubmission(dict(code='expected_array', field='paragraphs',
                section_key=section['key'], received_type=type(paragraphs).__name__))
        if len(paragraphs) > 60:
            raise InvalidSubmission(dict(code='too_many_paragraphs', field='paragraphs',
                                         section_key=section['key'], max_items=60))
        for index, paragraph in enumerate(paragraphs, 1):
            details = _keys(paragraph, {'sentences'}, 'paragraph')
            if not details:
                sentences = paragraph['sentences']
                if not isinstance(sentences, list):
                    details = [dict(code='expected_array', field='sentences', received_type=type(sentences).__name__)]
                elif not 1 <= len(sentences) <= 40:
                    details = [dict(code='invalid_sentence_count', field='sentences', min_items=1, max_items=40)]
            if details:
                yield section['key'], _blocked('invalid_result_paragraph',
                                               [dict(issue, paragraph_index=index) for issue in details])
                continue
            content = [_sentence(reader, sentence) for sentence in sentences]
            citations = [item for sentence in content for item in sentence['citations']]
            result = dict(state='verified' if all(s['state'] == 'verified' for s in content) else 'manual_required',
                          sentences=content, citations=citations)
            if any(sentence.get('normalized') for sentence in content):
                result['normalized'] = True
            yield section['key'], result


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
