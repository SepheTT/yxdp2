"""Accept only structured results supported by actually delivered file text."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import hashlib
import json
import math
import re
from typing import Optional

from app.schemas.author_shape import AuthorShape
from app.services.common_result_exit_service import seal_submission
from app.services.material_blocks.report_json import parse
from app.services.skill_brief import digest

SCHEMA = 'ordinary_file_result/v1'
# Like record findings, not_found means an item was looked for in a known
# scope. Frozen author instructions can explicitly designate its exact label.
_ABSENCE_DIRECTIVE = re.compile(
    r'(?:^|[。！？；\n])\s*(?:原文确实未标时|原文未标注时|未找到时)写[“「"]([^”」"\n]{1,40})[”」"]'
    r'(?=[，。！？；、\n,;]|$)'
)


def not_found_labels(version):
    return frozenset(_ABSENCE_DIRECTIVE.findall(version.get('logic_notes') or ''))


class InvalidSubmission(ValueError):
    def __init__(self, *details):
        super().__init__('ordinary_file_submission_invalid')
        self.details = list(details)


@dataclass
class ReviewedUnit:
    key: str
    result: dict
    submitted: object
    replaces: Optional[int] = None
    rejected_id: Optional[int] = None


def _correction(raw):
    if not isinstance(raw, dict) or 'replaces' not in raw:
        return raw, None
    correction_id = raw['replaces']
    if type(correction_id) is not int or correction_id < 1:
        raise InvalidSubmission(dict(code='invalid_rejected_id', field='replaces'))
    return {key: value for key, value in raw.items() if key != 'replaces'}, correction_id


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
    repeated = False
    if 'start' not in claim:
        window = reader.registry.delivery_windows.get(ref)
        if not window or not window['actually_sent']:
            return None, 'source_not_actually_sent'
        text = window['text']
        base = window['start']
        for lo, hi in _merged_ranges(window['sent_ranges']):
            offset = text.find(quote, lo - base, hi - base)
            if offset < 0:
                continue
            if start is not None:
                repeated = True
                break
            start = base + offset
            if text.find(quote, offset + 1, hi - base) >= 0:
                repeated = True
                break
        if start is None:
            return None, 'quote_not_literal_in_sent_range'
        end = start + len(quote)
    if type(start) is not int or type(end) is not int or end - start != len(quote):
        return None, 'invalid_source_claim'
    host, error = reader.registry.resolve_window(ref, start=start, end=end, quote=quote, role='object')
    if not host:
        return None, error
    key = _target(host, reader.manifest)
    if not key or host['excerpt'] != quote or not reader.registry.get(ref):
        return None, 'source_identity_mismatch'
    citation = dict(source_ref=ref, unit_key=key, start=start, end=end, quote=quote, page_no=host.get('page_no'))
    if repeated:
        citation['repeated_in_source'] = True
    return citation, None


def _claim(reader, value, field):
    submitted = value['citations']
    if not isinstance(submitted, list) or not submitted:
        return dict(state='manual_required', reasons=['source_required'], citations=[], details=[
            dict(code='citations_missing', field='citations',
                 received_items=len(submitted) if isinstance(submitted, list) else None, min_items=1)])
    reasons, citations = set(), {}
    for claim in submitted:
        source, error = _source(reader, claim)
        if error:
            reasons.add(error)
            continue
        key = source['source_ref'], source['start'], source['end']
        stored = citations.setdefault(key, source)
        if source.get('repeated_in_source'):
            stored['repeated_in_source'] = True
    if reasons:
        # Drop the affected assertion even when another assertion in its row/
        # paragraph succeeds. Nothing authorized it as a whole.
        return dict(state='manual_required', reasons=sorted(reasons), citations=[])
    return dict(state='verified', citations=list(citations.values()), **{field: value[field]})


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
                               citations={field.key: sentence['citations'] for field in shape.fields})])
    return dict(sections=[dict(key=section.key, paragraphs=[dict(sentences=[sentence])])
                          for section in shape.sections])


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


def empty_section_issue():
    return dict(code='empty_section', field='paragraphs', expected='合并结果中每个已确认小标题都需有已核对正文')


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


def _split_citations(rows, claims):
    allocated = [[] for _ in rows]
    if not isinstance(claims, list):
        return allocated
    for claim in claims:
        quote = claim.get('quote') if isinstance(claim, dict) else None
        if not isinstance(quote, str):
            continue
        matched = []
        for index, cells in enumerate(rows):
            values = cells.values() if isinstance(cells, dict) else cells
            if any(isinstance((value := _as_text(cell)), str) and value.strip() and value.strip() in quote
                   for cell in values):
                matched.append(index)
        if len(matched) == 1:
            allocated[matched[0]].append(claim)
    return allocated


def row_from_cell_claims(claims):
    pending = [claim for claim in claims.values() if claim['state'] != 'verified']
    row = dict(state='manual_required' if pending else 'verified', cell_claims=claims,
               cells={key: claim['text'] for key, claim in claims.items() if claim['state'] == 'verified'},
               citations=[cite for claim in claims.values() for cite in claim['citations']])
    if pending:
        row['reasons'] = list(dict.fromkeys(reason for claim in pending for reason in claim.get('reasons', [])))
    return row


def _cell_claim(reader, key, text, citations, absence_labels, fully_read):
    if text.strip() not in absence_labels:
        return _claim(reader, dict(text=text, citations=citations), 'text')
    if not fully_read:
        return dict(state='manual_required', reasons=['coverage_incomplete'], citations=[])
    if citations != []:
        return _blocked('not_found_requires_coverage', [dict(code='not_found_requires_coverage',
            field=key, expected='已查未见的字段请留空引用。')])
    return dict(state='verified', evidence_status='not_found', text=text, citations=[])


def _assign_row_citations(values, citations):
    if not isinstance(citations, list) or not citations:
        return None
    assigned = {key: [] for key in values}
    for claim in citations:
        quote = claim.get('quote') if isinstance(claim, dict) else None
        if not isinstance(quote, str) or not quote.strip():
            continue
        matches = [key for key, value in values.items() if quote in value or value in quote]
        if len(matches) == 1:
            assigned[matches[0]].append(claim)
    return assigned


def _row(reader, raw, columns, labels, split, absence_labels, fully_read):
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
    if not details:
        empty = [key for key, value in values.items() if not value.strip()]
        if empty:
            details = [dict(code='empty_row' if len(empty) == len(columns) else 'empty_fields',
                            field='cells', missing_keys=empty, expected='每个已确认字段都需填写')]
    if details:
        return _blocked('invalid_result_row', details, normalized=normalized)
    if isinstance(raw['citations'], dict):
        citations = raw['citations']
        result = row_from_cell_claims({
            key: _cell_claim(reader, key, value, citations.get(key, []), absence_labels, fully_read)
            for key, value in values.items()
        })
    elif any(value.strip() in absence_labels for value in values.values()):
        if not fully_read:
            result = dict(state='manual_required', reasons=['coverage_incomplete'], citations=[])
        elif raw['citations'] != []:
            return _blocked('not_found_requires_coverage', [dict(code='not_found_requires_coverage',
                field='citations', expected='本行是已查未见，按本次阅读范围说明。请将本行 citations 留空。')],
                normalized=normalized)
        else:
            result = dict(state='verified', evidence_status='not_found', citations=[], cells=values)
    else:
        result = _claim(reader, dict(raw, cells=values), 'cells')
        if result['state'] != 'verified' and len(values) > 1:
            # A row-wide list may contain a bad quote that matches no cell.
            # Only quotes tied to exactly one cell may support that cell.
            if assigned := _assign_row_citations(values, raw['citations']):
                result = row_from_cell_claims({
                    key: _claim(reader, dict(text=value, citations=assigned[key]), 'text')
                    for key, value in values.items()
                })
        if split and raw['citations'] == []:
            result['details'] = [dict(code='row_source_not_matched', field='citations',
                expected='合写的出处无法唯一对应本行。请把每行分别放进 rows，并在该行 citations 填逐字原句。')]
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


def _row_array(value):
    if not isinstance(value, str):
        return value
    try:
        return parse(value, unwrap=False)
    except json.JSONDecodeError:
        # The model can close the last row before its optional null correction
        # marker. Keep the complete rows and discard only that no-op marker.
        repaired, count = re.subn(r'},\s*"replaces"\s*:\s*null\s*}\s*\]\s*\Z', '}]', value, count=1)
        if count:
            try:
                return parse(repaired, unwrap=False)
            except (ValueError, RecursionError):
                pass
    except (ValueError, RecursionError):
        pass
    return value


def _units(reader, shape, payload, absence_labels, fully_read):
    container = 'rows' if shape.kind == 'row' else 'sections'
    details = _keys(payload, {container}, 'submission')
    if details:
        raise InvalidSubmission(*details)
    submitted = payload[container]
    content = _row_array(submitted) if shape.kind == 'row' else submitted
    if not isinstance(content, list):
        raise InvalidSubmission(dict(code='expected_array', field=container,
                                     received_type=type(submitted).__name__))
    if shape.kind == 'row':
        columns = [field.key for field in shape.fields]
        if not columns:
            raise InvalidSubmission(dict(code='row_shape_has_no_fields', field='cells'))
        labels = {field.label: field.key for field in shape.fields}
        count = 0
        for raw in content:
            raw, correction_id = _correction(raw)
            details = _keys(raw, {'cells', 'citations'}, 'row')
            split = None if details else _split_cells(raw['cells'], len(columns))
            if correction_id and split:
                raise InvalidSubmission(dict(code='correction_requires_one_row', field='replaces'))
            if split and isinstance(raw['citations'], dict):
                raise InvalidSubmission(dict(code='cell_citations_require_one_row', field='cells'))
            count += len(split) if split else 1
            if count > 100:
                raise InvalidSubmission(dict(code='too_many_rows', field='rows', max_items=100))
            if details:
                yield ReviewedUnit('row', _blocked('invalid_result_unit', details), raw, correction_id)
                continue
            rows = split or [raw['cells']]
            claims = _split_citations(split, raw['citations']) if split else [raw['citations']]
            for cells, citations in zip(rows, claims):
                row = dict(cells=cells, citations=citations)
                result = _row(reader, row, columns, labels, split is not None, absence_labels, fully_read)
                if content is not submitted:
                    result['normalized'] = True
                yield ReviewedUnit('row', result, row, correction_id)
        return
    sections = content
    keys = [section.key for section in shape.sections]
    for index, section in enumerate(sections, 1):
        details = _keys(section, {'key', 'paragraphs'}, 'section')
        if details:
            raise InvalidSubmission(*(dict(issue, section_index=index) for issue in details))
    submitted_keys = [section['key'] for section in sections]
    if submitted_keys != [key for key in keys if key in submitted_keys]:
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
            paragraph, correction_id = _correction(paragraph)
            details = _keys(paragraph, {'sentences'}, 'paragraph')
            if not details:
                sentences = paragraph['sentences']
                if not isinstance(sentences, list):
                    details = [dict(code='expected_array', field='sentences', received_type=type(sentences).__name__)]
                elif not 1 <= len(sentences) <= 40:
                    details = [dict(code='invalid_sentence_count', field='sentences', min_items=1, max_items=40)]
            if details:
                result = _blocked('invalid_result_paragraph', [dict(issue, paragraph_index=index) for issue in details])
                yield ReviewedUnit(section['key'], result, paragraph, correction_id)
                continue
            content = [_sentence(reader, sentence) for sentence in sentences]
            citations = [item for sentence in content for item in sentence['citations']]
            result = dict(state='verified' if all(s['state'] == 'verified' for s in content) else 'manual_required',
                          sentences=content, citations=citations)
            if any(sentence.get('normalized') for sentence in content):
                result['normalized'] = True
            yield ReviewedUnit(section['key'], result, paragraph, correction_id)


def submit(reader, payload, *, version, shape, stop_reason=None):
    shape = AuthorShape.model_validate(shape)
    entries, accounted = review_submission(reader, payload, version=version, shape=shape)
    if any(entry.replaces for entry in entries):
        raise InvalidSubmission(dict(code='invalid_rejected_id', field='replaces'))
    return seal_result(reader, [(entry.key, entry.result) for entry in entries], accounted=accounted,
                       version=version, shape=shape, stop_reason=stop_reason)


def review_submission(reader, payload, *, version, shape):
    reader.check_access()
    accounted = coverage(reader)
    entries = list(_units(reader, shape, payload, not_found_labels(version), full_coverage(accounted)))
    return entries, accounted


def seal_result(reader, entries, *, accounted, version, shape, stop_reason=None):
    # Adopting citations narrows their public refs. Keep the reviewed entries
    # intact, including the original refs and decision at submission time.
    from copy import deepcopy

    entries = deepcopy(entries)
    if shape.kind == 'sections' and (entries or accounted['delivered']):
        # Only the final report needs a placeholder for a heading with no
        # submitted content. Rejected content already has its own placeholder.
        present = {key for key, _ in entries}
        entries.extend((section.key, _blocked('empty_section', [empty_section_issue()]))
                       for section in shape.sections if section.key not in present)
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
    report = dict(schema_version=SCHEMA, shape=shape.model_dump(), units=units, coverage=accounted)
    if stop_reason:
        report['completion'] = dict(stop_reason=stop_reason)
    complete = is_complete(report)
    report.setdefault('completion', {})['status'] = 'complete' if complete else 'incomplete'
    result = dict(status='success', output=json.dumps(report, ensure_ascii=False), output_object=report,
        evidence_floor_active=True,
        knowledge_grounding=dict(status='used' if adopted else 'not_used', scope='skill_kb', sources=list(adopted.values())),
        trace=dict(evidence_floor=dict(schema_version='evidence_floor/v1',
            needs_manual=not complete or any(unit['state'] != 'verified' for unit in units), findings=[])))
    return seal_submission(result, version=version, run_id=reader.registry.run_id, original_input=reader.manifest)


def full_coverage(accounted):
    units = accounted.get('units') or []
    return bool(units and len(units) == accounted.get('delivered') == accounted.get('expected')
                and not accounted.get('gaps') and all(unit['state'] == 'delivered' for unit in units))


def readable_coverage(accounted):
    # Every unit the material could deliver was read in full. Recorded gaps
    # (unreadable or unmappable regions) are reported in place, not blockers.
    units = accounted.get('units') or []
    return bool(units and len(units) == accounted.get('delivered')
                and all(unit['state'] == 'delivered' for unit in units))


def verified_section_keys(entries):
    return {key for key, unit in entries if any(sentence['state'] == 'verified' and sentence.get('text', '').strip()
                                               for sentence in unit.get('sentences') or [])}


def is_complete(report):
    units = report.get('units') or []
    accounted = report.get('coverage') or {}
    if (report.get('completion') or {}).get('stop_reason') or not readable_coverage(accounted):
        return False
    shape = AuthorShape.model_validate(report['shape'])
    if shape.kind == 'row':
        return any(any(value.strip() for value in (unit.get('cells') or {}).values()) for unit in units)
    verified = [unit for unit in units if unit['state'] == 'verified']
    if not verified or any(
            unit['state'] != 'verified' and not (
                accounted.get('gaps') and unit.get('reasons') == ['coverage_incomplete'])
            for unit in units):
        return False
    return {section.key for section in shape.sections} == verified_section_keys((unit['key'], unit) for unit in units)


def row_review_items(report):
    labels = {field['key']: field['label'] for field in report['shape']['fields']}
    for index, unit in enumerate(report['units'], 1):
        if unit['state'] == 'verified':
            continue
        if claims := unit.get('cell_claims'):
            for key, claim in claims.items():
                if claim['state'] != 'verified':
                    yield labels.get(key, key), ' '.join(source_review_notes(claim)) or '本栏待人工核对原文。'
        else:
            yield f'第 {index} 行', ' '.join(source_review_notes(unit)) or '本行待人工核对原文。'


def gap_location(gap):
    page = gap.get('page_no')
    return f'原文第 {page} 页' if page else f"原文第 {gap['block']} 处" if gap.get('block') else '原文'


_SOURCE_REVIEW_NOTES = {
    'source_required': '缺少可核对的出处，请重新试跑补齐引用。',
    'source_not_actually_sent': '引用编号不存在或未在本次试跑读到，请重新试跑核对出处。',
    'source_range_not_actually_sent': '引用的原文范围未在本次试跑读到，请重新试跑核对出处。',
    'quote_not_literal_in_sent_range': '所引原句未在本次读到的原文中逐字找到，请重新试跑核对出处。',
    'quote_not_unique_in_source': '所引原句未能在本次原文中唯一定位，请核对引用原页后重新试跑。',
    'source_identity_mismatch': '引用与本次主资料或版本不符，请核对所选原件后重新试跑。',
    'source_role_mismatch': '引用未指向本次主资料，请重新试跑核对出处。',
    'source_unavailable': '保存的出处目前无法核对，请确认原件仍可读取后重新试跑。',
    'invalid_source_claim': '出处信息不完整或位置无效，请重新试跑核对出处。',
}


def source_review_notes(assertion):
    for issue in assertion.get('details', []):
        if issue['code'] == 'too_many_citations':  # Receipt from before count stopped blocking.
            return [f"这次提交了 {issue['received_items']} 条出处，超过当时的上限。请重新试跑。"]
    return [_SOURCE_REVIEW_NOTES[reason] for reason in assertion.get('reasons', [])
            if reason in _SOURCE_REVIEW_NOTES]


def citation_notes(assertion):
    notes = source_review_notes(assertion)
    if any(cite.get('repeated_in_source') for cite in assertion['citations']):
        notes.append('所引原句在原文多处出现，出处定位到本次读到的第一处。请对照所标位置核对上下文。')
    return notes


def report_gaps(report):
    accounted = report.get('coverage') or {}
    stop = (report.get('completion') or {}).get('stop_reason')
    notices = ['未完成：用量上限'] if stop == 'cumulative_input_cap' else []
    units = report.get('units') or []
    for unit in units:
        assertions = unit.get('sentences') or unit.get('cell_claims', {}).values() or [unit]
        for assertion in assertions:
            notices.extend(source_review_notes(assertion))
    for gap in accounted.get('gaps') or []:
        location = gap_location(gap)
        kind = gap.get('kind') or gap.get('reason')
        if kind == 'ocr_page_unreliable':
            notices.append(f'{location}有内容看不清，本次结果没有用到这部分。'
                           '请对照原件这一处自行核对；需要时可换一份清晰的原件再试。')
        elif kind == 'unmapped_original_unit':
            notices.append(f'{location}有一处内容（可能是图片或表格）没能转成可核对的文字，本次结果没有用到这部分。'
                           '请对照原件这一处自行核对；需要时可换一份文字版原件再试。')
        else:
            notices.append(f'{location}有内容暂不能核对，本次结果没有用到这部分。'
                           '请对照原件这一处自行核对；需要时可换一份可读取的原件再试。')
    for unit in accounted.get('units') or []:
        if unit['state'] != 'delivered':
            location = f"原文第 {unit['page_no']} 页" if unit.get('page_no') else f"原文第 {unit['ordinal']} 段"
            notices.append(f'{location}有内容未读完，请重新试跑。')
    if not units:
        notices.append('本次没有可交付的整理结果。')
    elif any(unit['state'] != 'verified' for unit in units):
        notices.append('部分结果还需核对原文。')
    if not is_complete(report):
        notices.append('此结果暂不能用于发布。')
    return list(dict.fromkeys(notices))
