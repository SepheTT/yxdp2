"""Deterministic candidates from one exact active projection; never confirms."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from app.core.database import fetch_all, fetch_one, loads_json
from app.services.document_ocr_quality import unreliable_pages
from app.services.material_blocks.label_sections import assemble, catalog, same_drug, split_at_ocr_gaps, split_sections
from functools import lru_cache
from app.retrieval.linearrag.medical_ner import _load_dictionary_sections
from app.services.document_retrieval_projection_service import chunk_text_hash

EXTRACTOR_VERSION = 'document_identity/v8'
READ_ONLY_EXTRACTOR_VERSION = 'document_identity/v9'
PRODUCT_FIELDS = ('generic_name', 'brand_name', 'manufacturer', 'marketing_authorization_holder',
                  'ingredient_qualifier', 'dosage_form', 'specifications', 'approval_number', 'revision_date')


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def snapshot(row):
    return dict(source_file_id=row.get('source_file_id'), file_sha256=row.get('file_sha256'), parse_run_id=row.get('active_parse_run_id'),
                projection_id=row.get('active_retrieval_projection_id'), projection_hash=row.get('active_projection_hash'))


def load_document(conn, doc_id, *, lock=False, include_active_ocr_quality=False):
    """Use lock=True for mutations; lock='share' for consistent concurrent reads.

    KEY SHARE alone would permit non-key card/revision/projection updates.
    Both locking paths also protect the backing file hash from modification.
    The caller owns the transaction and releases these locks at its boundary.
    """
    lock_clause = {False: '', True: ' FOR UPDATE OF d', 'share': ' FOR SHARE OF d'}[lock]
    from app.services.document_file_identity_service import file_matches_sql, automatic_review_sql
    row = fetch_one(conn, f'''SELECT d.*, f.file_sha256, to_jsonb(f)->>'original_name' AS source_filename,
        {file_matches_sql("d.identity_card_json->'source_snapshot'")} AS _identity_file_matches,
        {automatic_review_sql()} AS _identity_automatic_review FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s''' + lock_clause, (doc_id,))
    if not row:
        raise ValueError('IDENTITY_DOCUMENT_NOT_FOUND')
    if lock and row.get('source_file_id'):
        file = fetch_one(conn, 'SELECT file_sha256 FROM files WHERE file_id=%s FOR SHARE', (row['source_file_id'],))
        if row.get('file_sha256') != (file['file_sha256'] if file else None):
            row.pop('_identity_file_matches', None)
        row['file_sha256'] = file['file_sha256'] if file else None
    if include_active_ocr_quality and row.get('active_parse_run_id'):
        # Read after the document lock so a concurrent activation cannot leave
        # the row pointing to a parse whose receipt was invisible to the lock query.
        parse = fetch_one(conn, '''SELECT ocr_quality_json FROM document_parse_runs
            WHERE parse_run_id=%s AND source_document_id=%s''', (row['active_parse_run_id'], doc_id))
        row['_active_ocr_quality'] = (parse or {}).get('ocr_quality_json')
    return row


class LocatorError(ValueError):
    """Only reason codes; source text must never enter error messages."""


def _anchors(spans, start, end, row):
    result = []
    covered = 0
    for a, b, hit, overlap in spans:
        left, right = max(a, start), min(b, end)
        if right <= left:
            continue
        ref = hit.get('source_ref') or {}
        if isinstance(ref, str):
            try:
                ref = json.loads(ref)
            except (ValueError, TypeError):
                raise LocatorError('anchor_source_ref_invalid')
        if not isinstance(ref, dict):
            raise LocatorError('anchor_source_ref_invalid')
        base, finish, value = ref.get('char_start'), ref.get('char_end'), hit['text']
        if (type(base) is not int or type(finish) is not int or base < 0
                or finish-base != len(value)):
            raise LocatorError('anchor_char_range_invalid')
        if (not hit.get('source_unit_id') or not hit.get('chunk_id')
                or type(hit.get('page_no')) is not int or hit['page_no'] < 1):
            raise LocatorError('anchor_identity_missing')
        for key, expected in (('source_unit_id', hit['source_unit_id']), ('page_no', hit['page_no']),
                              ('projection_id', row['active_retrieval_projection_id']),
                              ('parse_run_id', row['active_parse_run_id']), ('doc_id', row['doc_id'])):
            if key in ref and ref[key] != expected:
                raise LocatorError('anchor_identity_mismatch')
            if key in hit and hit[key] != expected:
                raise LocatorError('anchor_identity_mismatch')
        # Canonical projections store sha256:<hex>, not a naked hexdigest.
        if chunk_text_hash(value) != hit.get('evidence_text_hash'):
            raise LocatorError('anchor_evidence_hash_mismatch')
        result.append(dict(doc_id=row['doc_id'], parse_run_id=row['active_parse_run_id'],
            projection_id=row['active_retrieval_projection_id'], source_unit_id=hit['source_unit_id'],
            chunk_id=hit['chunk_id'], page_no=hit['page_no'], char_start=base+overlap+left-a,
            char_end=base+overlap+right-a, evidence_text_hash=hit['evidence_text_hash']))
        covered += right-left
    # assemble inserts exactly one newline between units. It is not evidence.
    gaps = end-start-covered
    separators = sum(start <= spans[i][0]-1 < end and spans[i][0]-spans[i-1][1] == 1
                     for i in range(1, len(spans)))
    if not result or gaps != separators:
        raise LocatorError('anchor_span_uncovered')
    return result


def anchors(spans, start, end, row):
    try:
        return _anchors(spans, start, end, row)
    except LocatorError:
        return []


def _store(card, field, value, spans, start, end, row):
    try:
        fragments = _anchors(spans, start, end, row)
    except LocatorError as exc:
        card['issues'].append(field + ':' + str(exc))
        return False
    if field.startswith('product.'):
        key = field.split('.', 1)[1]
        card['product'][key] = value
        if 'product_comparison' in card:
            card['product_comparison'][key] = comparison_product_value(value)
            card['product_original'][key] = ''.join(
                hit['text'][max(start, left) - left + overlap:min(end, right) - left + overlap]
                for left, right, hit, overlap in spans if min(end, right) > max(start, left)
            )
    else:
        card[field] = value
    card['provenance'][field] = fragments
    return True


_LABEL_SEPARATOR = r'\s*[:：;；]\s*'
_LABEL_PREFIX = re.compile(r'^(?:(?:企业名称|生产企业|上市许可持有人|名称|通用名称|商品名称|商品名)'+_LABEL_SEPARATOR+r')+')
_APPROVAL = re.compile(r'国药准字\s*([A-Z]{1,2})\s*(\d{8})(?!\d)', re.I)
_SPEC = re.compile(r'\d+(?:\.\d+)?(?:[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?\s*(?:万\s*(?:单位|IU|U)|mg|μg|ug|mcg|g|ml|l|IU|U|单位|毫克|微克|克|毫升|升|%)', re.I)
_SCRIPT_TABLES = {
    '_': str.maketrans('0123456789+-−=()', '₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎'),
    '^': str.maketrans('0123456789+-−=()', '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾'),
}
_FORMULA_SYMBOLS = {'cdot': '·', 'times': '×', 'sim': '～', '%': '%', 'mu': 'μ',
                    'geq': '≥', 'ge': '≥', 'leq': '≤', 'le': '≤', 'pm': '±'}
_READ_ONLY_SYMBOLS = {**_FORMULA_SYMBOLS, 'omega': 'ω', 'alpha': 'α', 'beta': 'β', 'gamma': 'γ', 'delta': 'δ'}


def _specification_script(match):
    content = (match[2] if match[2] is not None else match[3]).strip()
    table = _SCRIPT_TABLES[match[1]]
    if not content:
        return match[0]  # Malformed empty scripts retain braces and fail validation.
    if all(ord(character) in table for character in content):
        return content.translate(table)
    return match[1]+'('+content+')'


def _plain_specification_markup(value, *, symbols=_FORMULA_SYMBOLS):
    # Formatting wrappers/operators follow the existing OCR helpers, but script
    # levels must survive: 10^8 is not 108. Each pass removes inner markup, so
    # nested wrappers terminate at a fixed point without discarding unknowns.
    # Only stored values change; source text/ranges used by anchors stay intact.
    while True:
        previous = value
        value = re.sub(r'\\(?:left|right)\s*([()\[\]|.])',
                       lambda m: '' if m[1] == '.' else m[1], value)
        value = re.sub(r'\\(?:mathrm|text|rm)\s*\{([^{}]*)\}',
                       lambda m: m[1].replace('~', ' ').strip(), value)
        value = re.sub(r'([_^])\s*(?:\{([^{}]*)\}|([+\-−]?\d+))', _specification_script, value)
        # Preserve command arguments for the next pass and unresolved scripts like `_ {}`.
        value = re.sub(r'([_^]\s*|\\[A-Za-z]+\s*)?\{([^{}]*)\}',
                       lambda m: m[0] if m[1] else m[2], value)
        value = re.sub(r'\\mu\s*g\b', 'μg', value)
        value = re.sub(r'\\([A-Za-z]+|%)', lambda m: symbols.get(m[1], m[0]), value)
        value = value.replace('$', '')
        if value == previous:
            break
    # OCR may put spaces inside a unit, e.g. \\mathrm{~ m L}.
    return re.sub(r'(?<=[0-9⁰¹²³⁴⁵⁶⁷⁸⁹])\s*((?:m\s*c\s*g|m\s*[lg]|[μu]\s*g|I\s*U|g|l))\b',
                  lambda m: re.sub(r'\s+', '', m[1]), value, flags=re.I)


def _specification_parts(value):
    # A wrapped formula/strength is one specification, not a second unitless item.
    # Semicolons remain item boundaries; only empty items and clear wraps are joined.
    for item in re.split(r'[；;]+', value):
        parts = []
        for line in item.splitlines():
            line = line.strip()
            if not line or re.fullmatch(r'(?:表格行|表题|表注)\s*[:：]', line):
                continue
            formula_tail = re.fullmatch(r'[A-Za-z0-9₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹₊₋₌⁺⁻⁼\s.+·×\-]*计[）)][。.]?', line)
            open_parenthesis = parts and parts[-1].count('(') + parts[-1].count('（') > parts[-1].count(')') + parts[-1].count('）')
            if parts and ((open_parenthesis and formula_tail)
                          or (re.search(r'[:：/×]$', parts[-1]) and _SPEC.search(line))
                          or re.match(r'^[（(]\s*按', line)):
                parts[-1] += (' ' if re.search(r'[A-Za-z0-9]$', parts[-1]) else '') + line
            else:
                parts.append(line)
        yield from parts


def clean_product(field, raw):
    value = _LABEL_PREFIX.sub('', raw.strip())
    if field == 'approval_number':
        numbers = list(dict.fromkeys('国药准字'+m[1].upper()+m[2] for m in _APPROVAL.finditer(value)))
        return numbers[0] if len(numbers) == 1 else None
    if field == 'specifications':
        value = _plain_specification_markup(value)
        values = []
        for part in _specification_parts(value):
            part = re.sub(r'^\s*(?:[（(]\d+[）)]|\d+[、.]\s*(?!\d))\s*', '', part).strip()
            part = re.sub(r'\s+', ' ', part).replace('（', '(').replace('）', ')')
            part = re.sub(r'(?<=\d)\s+(?=(?:mg|g|ml|μg|IU)\b)', '', part, flags=re.I)
            part = re.sub(r'\s*([/:：()])\s*', r'\1', part)
            # Keep the old whole-field gates: these can signal a swallowed section.
            if (not _SPEC.search(part) or len(part) > 120
                    or re.search(r'[<>]|准字|企业|地址|电话|生产|持有人|适应|用法|药品|见|如下', part)):
                return None
            # OCR residue invalidates this item, never its clean siblings.
            if re.search(r'[\\{}]|(?:lateximages|images)/[0-9a-f]{8,}|[_^]\([0-9 ]+\)', part, re.I):
                continue
            if part not in values:
                values.append(part)
        return values or None
    if not value or len(value) > (500 if field == 'ingredient_qualifier' else 160):
        return None
    if re.search(r'<|>|(?:地址|电话|传真)\s*[:：]', value) or (field != 'ingredient_qualifier' and re.search(r'[:：]', value)):
        return None
    if field in ('generic_name', 'brand_name') and re.search(r'\s(?:英文名称|汉语拼音|商品名|通用名)', value):
        return None
    return value


def comparison_product_value(value):
    if isinstance(value, list):
        return [comparison_product_value(item) for item in value]
    return _plain_specification_markup(value, symbols=_READ_ONLY_SYMBOLS) if isinstance(value, str) else value


_WINDOW_LABELS = {
    'generic_name': r'通用名称?',
    'brand_name': r'商品名称?',
    'approval_number': r'批准文号',
    'manufacturer': r'(?:受托)?生产企业(?:名称)?',
    'marketing_authorization_holder': r'(?:药品)?上市许可持有人(?:名称)?',
    'specifications': r'规[ \t]*格',
}
_WINDOW_FIELDS = {field: re.compile(
    rf'(?m)^[ \t]*(?:[【\[]药品名称[】\]][ \t]*)?(?:[【\[][ \t]*{label}[ \t]*[】\]][ \t]*[:：]?[ \t]*(?:\r?\n[ \t]*)*'
    rf'|{label}[ \t]*[:：;；][ \t]*)([^\r\n]+)')
    for field, label in _WINDOW_LABELS.items()}


def single_window_products(text):
    """Identify explicitly labeled field lines without reading another window."""
    for field, pattern in _WINDOW_FIELDS.items():
        for match in pattern.finditer(text):
            raw = match[1].strip()
            if not raw or raw.startswith(('[', '【')) or re.match(r'^名称\s*[:：]', raw):
                continue
            value = clean_product(field, raw)
            if value:
                yield field, value, match.start(), match.end()
    if re.fullmatch(r'\s*国药准字\s*[A-Za-z]{1,2}\s*\d{8}[。\s]*', text):
        value = clean_product('approval_number', text)
        if value:
            yield 'approval_number', value, 0, len(text)


def _rescue_label_windows(card, chunks, row):
    candidates = {}
    for hit in chunks:
        text = hit['text']
        if hit['source_ref'].get('window_count') != 1:
            continue
        for field, value, start, end in single_window_products(text):
            spans = [(0, len(text), hit, 0)]
            if anchors(spans, start, end, row):
                key = digest(comparison_product_value(value))
                candidates.setdefault(field, {}).setdefault(key, (value, spans, start, end))
    for field, distinct in candidates.items():
        if len(distinct) != 1:
            card['issues'].append('ambiguous_' + field)
            continue
        value, spans, start, end = next(iter(distinct.values()))
        _store(card, 'product.' + field, value, spans, start, end, row)


def _product_matches(text, sections, field):
    if field == 'revision_date':
        return [(m[1], m.start(1), m.end(1)) for m in re.finditer(
            r'(?:修订日期|修改日期)\s*[】:：]?\s*(\d{4}[年./-]\s*\d{1,2}[月./-]\s*\d{1,2}日?)', text)]
    names = {'generic_name': ('药品名称',), 'brand_name': ('药品名称',),
             'manufacturer': ('生产企业',), 'marketing_authorization_holder': ('上市许可持有人',),
             'approval_number': ('批准文号',), 'specifications': ('规格',),
             'ingredient_qualifier': ('成份', '成分')}
    patterns = {'generic_name': r'通用名称'+_LABEL_SEPARATOR+r'([^\n]+)',
                'brand_name': r'(?:商品名称|商品名)'+_LABEL_SEPARATOR+r'([^\n]+)',
                'manufacturer': r'((?:企业名称|生产企业|名称)'+_LABEL_SEPARATOR+r'[^\n]+)',
                'marketing_authorization_holder': r'((?:企业名称|上市许可持有人|名称)'+_LABEL_SEPARATOR+r'[^\n]+)',
                'approval_number': r'([\s\S]+)', 'specifications': r'([\s\S]+)',
                'ingredient_qualifier': r'^\s*([^\n]+)'}
    matches = []
    for section in sections:
        if section['section_name'] not in names[field]:
            continue
        # splitter owns heading spelling and section boundaries, including spaced or [] headings.
        heading_end = re.search(r'[】\]]', text[section['start']:section['end']])
        if not heading_end:
            continue
        base = section['start']+heading_end.end()
        body = text[base:section['end']]
        found = list(re.finditer(patterns[field], body))
        if not found and field in ('manufacturer', 'marketing_authorization_holder'):
            # The explicit section itself labels an unlabeled first organization line.
            found = list(re.finditer(r'^\s*([^\n]+)', body))
        matches.extend((m[1], base+m.start(1), base+m.end(1)) for m in found)
    return matches


def _english_label_product(card, text, spans, row):
    """FDA title-page patterns, preserving exact source offsets and Chinese values."""
    front = text[:_front_range(text, spans)]
    matches = {}
    signature = re.compile(
        r'(?m)^[ \t]*([A-Z][A-Z0-9 -]{1,50}?)[ \t]*[®™]?\s*'
        r'\(([A-Za-z][A-Za-z0-9 ,+\-/]{1,100})\)\s*'
        r'(tablets?|capsules?|injection|oral solution|oral suspension|cream|ointment)\b', re.I)
    for m in signature.finditer(front):
        for field, group in (('brand_name', 1), ('generic_name', 2), ('dosage_form', 3)):
            matches.setdefault(field, []).append((m[group].strip(), m.start(group), m.end(group)))
    for m in re.finditer(r'(?im)\b(Distributed by|Manufactured for|Manufactured by)\s*:?\s*([^\n]+)', front):
        field = 'manufacturer' if m[1].lower() == 'manufactured by' else 'marketing_authorization_holder'
        matches.setdefault(field, []).append((m[2].strip(), m.start(2), m.end(2)))
    # Only labelled strength lines: prescribing doses elsewhere are not product strengths.
    for m in re.finditer(r'(?im)\b(?:tablets?|capsules?|strengths)\s*:\s*'
                         r'((?:\d+(?:\.\d+)?\s*(?:mg|mcg|g)?\s*(?:,|and)\s*)*'
                         r'\d+(?:\.\d+)?\s*(?:mg|mcg|g))\b', front):
        unit = re.search(r'(mg|mcg|g)\s*$', m[1], re.I)[1]
        strengths = [part.strip() for part in re.split(r'\s*(?:,|\band\b)\s*', m[1], flags=re.I)]
        strengths = [v if re.search(r'[a-z]$', v, re.I) else v+' '+unit for v in strengths]
        matches.setdefault('specifications', []).append((strengths, m.start(1), m.end(1)))
    for field, candidates in matches.items():
        if card['product'][field] or 'ambiguous_'+field in card['issues'] or 'invalid_'+field in card['issues']:
            continue
        unique = []
        for value, _, _ in candidates:
            if value not in unique:
                unique.append(value)
        if len(unique) == 1:
            value, start, end = candidates[0]
            _store(card, 'product.'+field, value, spans, start, end, row)
        else:
            card['issues'].append('ambiguous_'+field)


@lru_cache(maxsize=1)
def _tag_patterns():
    # The curated dictionary is deliberately used without suffix regex or auto-merged NER entries.
    return {field: re.compile('|'.join(re.escape(n) for n in sorted(set(_load_dictionary_sections(file)[0]),
                key=lambda n: (-len(n), n)) if len(n) >= 3))
            for field, file in (('diseases', 'disease_names.txt'), ('drugs', 'drug_names.txt'))}


TAG_LIMITS = {'diseases': 10, 'drugs': 5}
_TAG_NOISE = {'适应症', '不适', '疾病', '感染', '出血', '炎症', '症状', '不良反应'}


def _front_range(text, spans):
    # Only the first two source pages, additionally bounded against unpaginated long units.
    pages = [h['page_no'] for _, _, h, _ in spans if type(h.get('page_no')) is int]
    if not pages:
        return 0
    first_page = min(pages)
    end = next((a for a, _, h, _ in spans if type(h.get('page_no')) is int and h['page_no'] > first_page+1), len(text))
    return min(end, 8000)


def _title_range(text, row, end):
    from app.services.patient_record_result_contract import _compact
    title = re.sub(r'\.(?:pdf|docx?|md)$', '', row['doc_title'], flags=re.I)
    norm, positions = _compact(text[:end])
    needle = _compact(title)[0]
    start = norm.find(needle) if needle else -1
    if start < 0:
        return None
    return positions[start], positions[start+len(needle)-1]+1


def _tag_ranges(text, sections, row, spans, is_label):
    if is_label:
        return {field: [(s['start'], s['end']) for s in sections if s['section_name'] == name]
                for field, name in (('diseases', '适应症'), ('drugs', '药品名称'))}
    end = _front_range(text, spans)
    title = _title_range(text, row, end)
    ranges = [title] if title else []
    # Explicit abstract/scope paragraphs, not every disease mentioned by the document.
    for m in re.finditer(r'(?im)^[ \t]*(?:【|\[)?(?:摘\s*要|abstract|适用范围|适用人群)(?:】|\])?\s*[:：]?', text[:end]):
        stop = re.search(r'(?im)\n\s*(?:关键词|key\s*words|引言|前言|背景|参考文献|references|\d+[.、 ]|【)', text[m.end():end])
        right = min(end, m.end()+1500, m.end()+stop.start() if stop else end)
        ranges.append((m.end(), right))
    return {field: ranges for field in TAG_LIMITS}


def _tags(card, text, spans, sections, row, is_label):
    ranges = _tag_ranges(text, sections, row, spans, is_label)
    for field, pattern in _tag_patterns().items():
        found = {}
        if is_label and field == 'drugs':
            name = card['product']['generic_name']
            if name and ranges[field] and card['provenance'].get('product.generic_name'):
                found[name] = card['provenance']['product.generic_name']
        for left, right in ([] if is_label and field == 'drugs' else ranges[field]):
            for m in pattern.finditer(text[left:right]):
                if m[0] not in _TAG_NOISE and m[0] not in found:
                    fragments = anchors(spans, left+m.start(), left+m.end(), row)
                    if fragments:
                        found[m[0]] = fragments
        names = [n for n in found if not any(n != other and n.casefold() in other.casefold() for other in found)]
        if len(names) > TAG_LIMITS[field]:
            card['issues'].append(field+'_candidates_truncated')
        card[field] = names[:TAG_LIMITS[field]]
        for name in card[field]:
            card['provenance'][field+'.'+name] = found[name]
        if not card[field]:
            card['issues'].append(field+'_unknown')


def classify_title(row):
    title = row['doc_title']
    if re.search(r'平台.*(?:参考依据|样板)|表格批量规则筛查参考依据', title, re.I):
        return 'other', 'platform_internal_candidate'
    if re.search(r'部门规章|管理办法|国家基本药物目录', title):
        return 'policy', None
    if re.search(r'共识|consensus', title, re.I):
        return 'consensus', None
    if re.search(r'指南|guideline', title, re.I):
        return 'guideline', None
    if re.search(r'说明书|\blabel\b|prescribing', title, re.I):
        return 'drug_label', None
    return row['doc_type'], None


def title_years(row):
    found = []
    for field in ('doc_title', 'source_filename'):
        title = row.get(field) or ''
        for m in re.finditer(r'(?<!\d)((?:19|20)\d{2})(?!\d)', title):
            found.append((int(m[1]), dict(source='title' if field == 'doc_title' else 'filename',
                field=field, value=title, char_start=m.start(1), char_end=m.end(1))))
    return found


def _title_publication(card, row):
    years = title_years(row)
    if len({y for y, _ in years}) == 1:
        card['publication_year'] = years[0][0]
        card['provenance']['publication_year'] = years[0][1]
    elif years:
        card['issues'].append('ambiguous_publication_year')


def _publication(card, text, spans, row):
    end = _front_range(text, spans)
    front = text[:end]
    # Reference-list dates never establish the document's own publication date.
    ref = re.search(r'(?im)^\s*(?:参考文献|references)\b', front)
    if ref:
        front = front[:ref.start()]
    years = list(re.finditer(r'(?:出版年份|出版年|发表年份|出版日期|发表日期)\s*[:：]\s*((?:19|20)\d{2})', front))
    years += list(re.finditer(r'(?:©|copyright)\s*((?:19|20)\d{2})', front, re.I))
    title = _title_range(text, row, len(front))
    if title:
        years += [m for m in re.finditer(r'(?<!\d)((?:19|20)\d{2})(?!\d)', front)
                  if title[0] <= m.start() and m.end() <= title[1]]
    # Journal masthead date: year followed by a volume/issue, on title pages only.
    years += list(re.finditer(r'(?m)^([^\n]{0,60}(?:杂志|学报|Journal)[^\n]{0,60}?)\b((?:19|20)\d{2})\s*[,，;；]\s*\d+\s*[(（]', front, re.I))
    year_values = [(m[2] if m.lastindex == 2 else m[1], m.start(2) if m.lastindex == 2 else m.start(1),
                    m.end(2) if m.lastindex == 2 else m.end(1)) for m in years]
    title_values = title_years(row)
    all_years = {int(v[0]) for v in year_values} | {y for y, _ in title_values}
    card['publication_year'] = None
    card['provenance'].pop('publication_year', None)
    if len(all_years) == 1:
        if title_values:
            card['publication_year'] = title_values[0][0]
            card['provenance']['publication_year'] = title_values[0][1]
        else:
            value, a, b = year_values[0]
            _store(card, 'publication_year', int(value), spans, a, b, row)
    elif all_years:
        card['issues'].append('ambiguous_publication_year')
        if title_values and year_values:
            card['issues'].append('title_body_publication_year_conflict')
    publishers = list(re.finditer(r'(?:发布机构|发行者|发布单位|出版单位|出版社|版权所有)\s*[:：]\s*([^\n【]+)', front))
    values = {m[1].strip() for m in publishers}
    if len(values) == 1:
        m = publishers[0]
        value = clean_product('publisher', m[1])
        if value:
            _store(card, 'publisher', value, spans, m.start(1), m.end(1), row)
    elif values:
        card['issues'].append('ambiguous_publisher')
    for field in ('publication_year', 'publisher'):
        if card[field] is None:
            card['issues'].append(field+'_unknown')


def extract(row, chunks, *, read_only_enrichment=False):
    extractor_version = READ_ONLY_EXTRACTOR_VERSION if read_only_enrichment else EXTRACTOR_VERSION
    card = dict(schema_version=1, extractor_version=extractor_version, source_snapshot=snapshot(row),
        extraction_key=digest([row['doc_id'], snapshot(row), extractor_version,
            {k: row.get(k) for k in ('doc_type', 'doc_title', 'source_filename', 'version_label', 'effective_date')}]),
        proposed_changes=dict(doc_type=row['doc_type'], version_label=row.get('version_label'), effective_date=row.get('effective_date')),
        publication_year=None, publisher=None, authority_level='unknown', applicable_departments=[], diseases=[], drugs=[],
        product={k: [] if k == 'specifications' else None for k in PRODUCT_FIELDS},
        filename_at_extraction=row.get('source_filename') or row.get('doc_title'),
        sections=[], provenance={}, issues=[])
    if read_only_enrichment:
        card.update(product_comparison={}, product_original={})
    category, issue = classify_title(row)
    card['proposed_changes']['doc_type'] = category
    if category != row['doc_type']:
        card['provenance']['proposed_changes.doc_type'] = dict(source='title', value=row['doc_title'])
    if issue:
        card['issues'].append(issue)
    _title_publication(card, row)
    if not row.get('active_parse_run_id') or not row.get('active_retrieval_projection_id') or not chunks:
        card['issues'].append('canonical_source_unavailable')
        return card
    is_label = category == 'drug_label'
    if any(not isinstance(h.get('text'), str) for h in chunks):
        card['issues'].append('projection_evidence_text_missing')
        return card
    try:
        normalized = []
        for hit in chunks:
            ref = hit.get('source_ref') or {}
            if isinstance(ref, str):
                try:
                    ref = json.loads(ref)
                except (ValueError, TypeError):
                    raise LocatorError('anchor_source_ref_invalid')
            if not isinstance(ref, dict):
                raise LocatorError('anchor_source_ref_invalid')
            normalized.append({**hit, 'source_ref': ref})
        text, spans = assemble(normalized)
    except ValueError as exc:
        card['issues'].append(str(exc))
        if is_label:
            card['sections'] = [dict(section_name=n, state='unlocatable', fragments=[], reason_codes=[str(exc)]) for n in ('用法用量', '儿童用药', '禁忌')]
            if read_only_enrichment and str(exc) == 'label_order_unreliable':
                _rescue_label_windows(card, normalized, row)
        return card
    sections = split_sections(text)
    if is_label:
        root = Path(__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
        card['drug_catalog_ref'] = {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in ('drug_names.txt', 'drug_aliases.txt')}
        aliases = catalog()
        from app.services.patient_record_result_contract import _compact
        identity = _compact(row['doc_title'] + '\n' + '\n'.join(s['content'] for s in sections if s['section_name'] == '药品名称'))[0]
        possible = {canonical for alias, canonical in aliases.items() if alias and alias in identity}
        candidates = sorted(c for c in possible if same_drug(c, row['doc_title'], sections, aliases))
        card['drug_name_candidates'] = candidates
        # Candidate names are advisory; exact salt/form/combination is kept verbatim below.
        for section in sections:
            try:
                fragments = _anchors(spans, section['start'], section['end'], row)
                reasons = []
            except LocatorError as exc:
                fragments, reasons = [], [str(exc)]
            card['sections'].append(dict(section_name=section['section_name'], state='ready' if fragments else 'unlocatable', fragments=fragments, reason_codes=reasons))
        for name in ('用法用量', '儿童用药', '禁忌'):
            if not any(s['section_name'] == name for s in card['sections']):
                card['sections'].append(dict(section_name=name, state='missing', fragments=[], reason_codes=['section_heading_missing']))
        for field in PRODUCT_FIELDS:
            if field == 'dosage_form':
                continue
            matches = _product_matches(text, sections, field)
            values = [clean_product(field, raw) for raw, _, _ in matches]
            unique = []
            for value in values:
                if value is not None and value not in unique:
                    unique.append(value)
            if any(value is None for value in values):
                ambiguous_approval = field == 'approval_number' and any(len({m[1].upper()+m[2] for m in _APPROVAL.finditer(raw)}) > 1 for raw, _, _ in matches)
                card['issues'].append(('ambiguous_' if ambiguous_approval else 'invalid_')+field)
            elif len(unique) == 1:
                # Original range includes the uncleaned labels, strength prefixes and line wraps.
                _store(card, 'product.'+field, unique[0], spans, matches[0][1], matches[0][2], row)
            elif unique:
                card['issues'].append('ambiguous_'+field)
        name = card['product']['generic_name'] or ''
        form = re.search(r'(注射用浓溶液|肠溶胶囊|肠溶片|缓释片|注射液|滴眼液|胶囊|颗粒|片|软膏|乳膏)$', name)
        if form or name.startswith('注射用'):
            card['product']['dosage_form'] = form[1] if form else '注射用'
            card['provenance']['product.dosage_form'] = card['provenance'].get('product.generic_name', [])
        _english_label_product(card, text, spans, row)
        for field in ('generic_name', 'manufacturer', 'dosage_form', 'specifications'):
            if not card['product'][field]:
                card['issues'].append('missing_'+field)
    _tags(card, text, spans, sections, row, is_label)
    _publication(card, text, spans, row)
    return card


def load_identity_windows(conn, rows, *, pattern=None, chunk_ids=None):
    """Metadata-only reads from exact current versions already resolved by the caller."""
    versions = [(row['doc_id'], row.get('active_parse_run_id'), row.get('active_retrieval_projection_id'))
                for row in rows]
    versions = [version for version in versions if all(version)]
    if not versions or chunk_ids == []:
        return []
    params = [list(column) for column in zip(*versions)]
    filters = []
    if pattern:
        filters.append('evidence_text ~ %s')
        params.append(pattern)
    if chunk_ids is not None:
        filters.append('kb_chunk_id=ANY(%s)')
        params.append(chunk_ids)
    return fetch_all(conn, '''SELECT kb_chunk_id AS chunk_id, evidence_text AS text,
        source_ref_json AS source_ref,source_unit_id,page_no,evidence_text_hash,chunk_order,
        doc_id,parse_run_id,projection_id
        FROM kb_chunks WHERE (doc_id,parse_run_id,projection_id) IN
            (SELECT * FROM unnest(%s::text[],%s::text[],%s::text[]))'''
        + ''.join(' AND ' + clause for clause in filters) + ' ORDER BY doc_id,chunk_order', tuple(params))


def generate_candidate(conn, doc_id, *, row=None, sections_only=False):
    # Original text is never delivered here; LabelReader fetches it through the gateway.
    row = load_document(conn, doc_id) if row is None else row
    chunks = load_identity_windows(conn, [row])
    return _locate_sections(row, chunks) if sections_only else extract(row, chunks)


def live_sections(conn, row):
    """Rebuild quote locators only; never replace human-confirmed metadata."""
    return generate_candidate(conn, row['doc_id'], row=row, sections_only=True)


def _locate_sections(row, chunks):
    if not chunks:
        return [dict(section_name=n, state='unlocatable', fragments=[], reason_codes=['label_projection_incomplete'])
                for n in ('用法用量', '儿童用药', '禁忌')]
    excluded = unreliable_pages(loads_json(row.get('_active_ocr_quality'), None))
    result = []
    for segment, missing_after in split_at_ocr_gaps(chunks, excluded):
        try:
            text, spans = assemble(segment)
        except ValueError as exc:
            return [dict(section_name=n, state='unlocatable', fragments=[], reason_codes=[str(exc)])
                    for n in ('用法用量', '儿童用药', '禁忌')]
        sections = split_sections(text, include_empty=bool(missing_after))
        for section in sections:
            heading_only = not section.get('has_body', True)
            crosses_gap = bool(missing_after) and section['end'] == len(text)
            if heading_only and not crosses_gap:
                continue
            try:
                fragments = _anchors(spans, section['start'], section['end'], row)
                reasons = []
            except LocatorError as exc:
                fragments, reasons = [], [str(exc)]
            located = dict(section_name=section['section_name'], state='ready' if fragments else 'unlocatable',
                           fragments=fragments, reason_codes=reasons)
            if fragments and crosses_gap:
                located.update(state='partial', excluded_page_numbers=missing_after,
                               reason_codes=['source_section_ocr_pages_excluded'])
                if heading_only:
                    located['heading_only'] = True
            result.append(located)
    from app.services.material_blocks.label_sections import DOSE, PEDIATRIC
    for name in ('用法用量', '儿童用药', '禁忌'):
        aliases = DOSE if name == '用法用量' else PEDIATRIC if name == '儿童用药' else {name}
        if not any(s['section_name'] in aliases for s in result):
            result.append(dict(section_name=name, state='missing', fragments=[], reason_codes=['section_heading_missing']))
    return result
