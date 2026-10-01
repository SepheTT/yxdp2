"""Encounter-only report gate. Receipt validity is not clinical correctness."""
import json
import re
import unicodedata
from functools import lru_cache
from fastapi import HTTPException
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_run_context as contexts
from app.services.knowledge_source_projection_service import SCOPE_SKILL_KB

CLINICAL_STATUS = 'pending_pharmacist_review'
ISSUE_FIELDS = ('problem', 'trigger', 'reasoning', 'recommendation')
TOKEN = re.compile(r'\{(fact|basis):([^{}\s]+)\}')
DIMENSIONS = ('medication', 'diagnosis', 'lab', 'vital_sign', 'procedure', 'allergy', 'history', 'course', 'observation', 'other')
GAP_CODES = ('record_evidence_missing', 'basis_not_found', 'coverage_incomplete', 'recognition_uncertain')


def report_prompt(context):
    return '\n[病历报告宿主契约]\n' + json.dumps({
        'encounter_ref': {k: context[k] for k in ('encounter_id', 'version_id')},
        'facts': [{'fact_id': 'f1', 'dimension': 'medication', 'raw_fields': {'name': '原文字面字段'},
                   'assertion': '完整引用原文，不改写',
                   'record_refs': [{'source_ref': '本运行宿主回执', 'excerpt': '原文字面引文'}]}],
        'issues': [{'problem': '请核对 {fact:f1}', 'trigger': '{fact:f1}',
                    'reasoning': '参考 {basis:本运行KB的source_ref}', 'fact_ids': ['f1'],
                    'basis_refs': [{'source_ref': '本运行KB的source_ref'}], 'recommendation': '请药师审核'}],
        'gaps': [{'code': 'coverage_incomplete', 'fact_ids': []}],
    }, ensure_ascii=False) + (
        '\n最终答复必须仅为严格 JSON，不写 Markdown、摘要、状态或文件。所有事实只能在 facts 中，'
        'assertion 必须是某条 record_ref 的完整字面 excerpt；raw_fields 为非空字符串字段，值必须存在于该引文。'
        'record_ref 必须提供 excerpt 或 start/end，不得引用分类或搜索候选。'
        'issues 四个正文允许自由分析，也可使用 {fact:ID}/{basis:source_ref} 占位符。'
        '分析提及的患者事实必须来自 fact_ids 引用的已核实 facts，不得补造药名、剂量或日期。'
        '指南中的数字、日期必须引用 basis_refs，且来自本运行实际返回的 KB 段落。'
        'fact_ids 必须列出全部患者事实引用。无依据用空 basis_refs。'
        'raw_fields 字段名仅为英文标识符；dimension 可选：' + ','.join(DIMENSIONS) + '。'
        'gaps 只允许 code/fact_ids，code 可选：' + ','.join(GAP_CODES) + '。不输出附件草稿。'
    )


def _keys(value, required):
    return isinstance(value, dict) and set(value) == set(required)


def _strings(values):
    return isinstance(values, list) and all(isinstance(v, str) and v for v in values) and len(set(values)) == len(values)


def _literal_field(value, excerpt):
    # Do not accept 10 within 100, 3 within 3.7, or mg within mcg.
    left = r'(?<![a-zA-Z0-9.])' if value[0].isascii() and value[0].isalnum() else ''
    right = r'(?![a-zA-Z0-9.])' if value[-1].isascii() and value[-1].isalnum() else ''
    return re.search(left + re.escape(value) + right, excerpt) is not None


def _record_ref(conn, run_id, claim):
    if not isinstance(claim, dict) or not isinstance(claim.get('source_ref'), str):
        return None, 'invalid_record_ref'
    if not (isinstance(claim.get('excerpt'), str) and claim['excerpt']) and not ('start' in claim and 'end' in claim):
        return None, 'excerpt_or_subrange_required'
    try:
        context, _, _ = contexts.receipt_context(conn, run_id, claim['source_ref'])
        record = evidence.lookup(conn, context, claim['source_ref'])
        if record is None:
            return None, 'ref_not_delivered'
        if (type(record.get('page_no')) is not int or record['page_no'] < 1
                or not record.get('original_page_url') or not record.get('quality')):
            return None, 'locator_or_quality_missing'
        if not record.get('citation_eligible'):
            return None, 'candidate_not_citable'
        if any(record.get(k) != context.get(k) for k in ('encounter_id', 'version_id', 'parse_run_id')):
            return None, 'frozen_identity_mismatch'
        if record.get('upload_document_id') != context['document_id']:
            return None, 'frozen_document_mismatch'
        resolved, reason = evidence.resolve_excerpt(record, claim, qa_run_id=context['qa_run_id'],
            user_id=context['user_id'], general_run_id=run_id)
        if resolved is None:
            return None, reason
        start, end = resolved['start'], resolved['end']
        return {**record, 'start': start, 'end': end,
                'excerpt': record['excerpt'][start-record['start']:end-record['start']],
                'receipt_content_hash': record['content_hash']}, None
    except HTTPException as exc:
        return None, str(exc.detail)
    except (KeyError, TypeError, ValueError):
        return None, 'receipt_shape_invalid'


def _basis_ref(registry, run_id, claim):
    if not _keys(claim, ('source_ref',)) or not isinstance(claim['source_ref'], str):
        return None, 'invalid_basis_ref'
    if registry is None or registry.scope != SCOPE_SKILL_KB or registry.run_id != run_id:
        return None, 'skill_kb_not_bound'
    receipt = registry.get(claim['source_ref'])
    if (receipt is None or receipt.registry_id != registry.registry_id or receipt.origin_run_id != run_id
            or receipt.runtime_owner != 'tool_runtime' or receipt.channel != 'search_skill_kb'):
        return None, 'basis_not_returned_this_run'
    return receipt.to_public(), None


# Reviewable spelling equivalences only: no scale, numeric or calendar conversion.
UNIT_SYNONYMS = {
    'mg': ('mg', '毫克'), 'g': ('g', '克'), 'kg': ('kg', '千克', '公斤'),
    'ug': ('ug', 'μg', 'µg', 'mcg', '微克'), 'ng': ('ng', '纳克'),
    'l': ('l', '升'), 'ml': ('ml', '毫升'), 'dl': ('dl', '分升'),
    'ul': ('ul', 'μl', 'µl', '微升'),
    'mmol': ('mmol', '毫摩尔'), 'umol': ('umol', 'μmol', 'µmol', '微摩尔'),
    'mol': ('mol', '摩尔'), 'meq': ('meq', '毫当量'), 'iu': ('iu', '国际单位'), 'u': ('u', '单位'),
    'h': ('h', 'hr', 'hrs', '小时'), 'min': ('min', '分钟'),
    's': ('s', 'sec', '秒'), 'd': ('d', 'day', 'days', '天', '日'),
    'week': ('week', 'weeks', '周'), 'month': ('month', 'months', '个月'),
    '%': ('%', '％'), 'mmhg': ('mmhg', '毫米汞柱'), 'kpa': ('kpa', '千帕'),
    '℃': ('℃', '°c', '摄氏度'), 'bpm': ('bpm', '次/分', '次/分钟'),
    'cm': ('cm', '厘米'), 'mm': ('mm', '毫米'), 'm': ('m', '米'),
    '片': ('片',), '粒': ('粒',), '支': ('支',), '滴': ('滴',), '次': ('次',),
}


def _compact(text, *, keep_space=False):
    """Normalised characters and their offsets in the original Python string."""
    chars, positions = [], []
    for index, char in enumerate(text):
        for normal in unicodedata.normalize('NFKC', char).casefold():
            if keep_space or not normal.isspace():
                chars.append(normal); positions.append(index)
    return ''.join(chars), positions


_UNIT_MAP = {_compact(alias)[0]: canonical for canonical, aliases in UNIT_SYNONYMS.items() for alias in aliases}
_UNIT_PATTERN = '|'.join(re.escape(u) for u in sorted(_UNIT_MAP, key=len, reverse=True))
_UNIT_RE = re.compile(_UNIT_PATTERN)
_NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+|[×x*]10\^[+-]?[0-9]+)?'
_QUANTITY = re.compile(r'(?<![0-9.])' + _NUMBER + r'/?(?:' + _UNIT_PATTERN + r')'
    + r'(?:/(?:' + _UNIT_PATTERN + r'))*(?![a-z0-9/])')
_DATE = re.compile(r'(?<![0-9])(?:[0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日'
    r'|[0-9]{4}\s*[-/.]\s*[0-9]{1,2}\s*[-/.]\s*[0-9]{1,2}(?![0-9])'
    r'|[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日)')
_TIME = re.compile(r'(?<![0-9:])(?:[0-9]{1,2}\s*:\s*[0-9]{2}(?:\s*:\s*[0-9]{2})?'
    r'|[0-9]{1,2}(?:时|点)[0-9]{1,2}分(?:[0-9]{1,2}秒)?)(?![0-9:])')
_DRUG_NAME_FIELDS = {'name', 'drug', 'drug_name', 'medication', 'medication_name'}


@lru_cache(maxsize=1)
def _drug_vocabulary():
    # Reuse packaged dictionary/alias loaders; never invoke optional model NER.
    from app.retrieval.linearrag.medical_ner import _load_dictionary
    from app.retrieval.linearrag.drug_normalizer import _ALIAS_MAP
    names = {_compact(n)[0]: _compact(n)[0] for n in _load_dictionary('drug_names.txt')}
    names.update({_compact(a)[0]: _compact(c)[0] for a, c in _ALIAS_MAP.items()})
    return names


def _drug_matcher(facts):
    from app.retrieval.linearrag.medical_ner import _DictionaryMatcher
    names = dict(_drug_vocabulary())
    for fact in facts:
        # The schema has free raw-field keys; only explicit medication name fields
        # extend the vocabulary, never a whole assertion or an arbitrary dose field.
        for key, value in fact['raw_fields'].items():
            if key in _DRUG_NAME_FIELDS and (key != 'name' or fact['dimension'] == 'medication'):
                name = _compact(value)[0]
                names.setdefault(name, name)
    return _DictionaryMatcher(list(names)), names


def _mentions(text, matcher, names, *, placeholders=False):
    if placeholders:
        text = TOKEN.sub(lambda m: '#' * len(m.group()), text)
    normal, positions = _compact(text)
    spaced, spaced_positions = _compact(text, keep_space=True)
    spans = []
    for kind, pattern in (('date', _DATE), ('time', _TIME), ('quantity', _QUANTITY)):
        scanned, offsets = (normal, positions) if kind == 'quantity' else (spaced, spaced_positions)
        for match in pattern.finditer(scanned):
            start, end = offsets[match.start()], offsets[match.end()-1]+1
            if any(start < b and end > a for a, b, _, _ in spans):
                continue
            value = _compact(match.group())[0]
            if kind == 'quantity':
                value = _UNIT_RE.sub(lambda m: _UNIT_MAP[m.group()], value)
            spans.append((start, end, kind, value))
    consumed = 0
    for start, end, value in matcher.finditer(normal):
        if start < consumed:
            continue
        raw_start, raw_end = positions[start], positions[end-1]+1
        # Check original word boundaries: removing spaces must not join English words.
        before = _compact(text[raw_start-1:raw_start])[0] if raw_start else ''
        after = _compact(text[raw_end:raw_end+1])[0]
        if ((value[0].isascii() and value[0].isalpha() and before.isascii() and before.isalpha())
                or (value[-1].isascii() and value[-1].isalpha() and after.isascii() and after.isalpha())):
            continue
        consumed = end
        spans.append((raw_start, raw_end, 'drug', names[value]))
    return [{'type': kind, 'normalised': value, 'start': start, 'end': end}
            for start, end, kind, value in sorted(spans)]


def _issue_text(text, fact_ids, basis_refs):
    """Only structure is blocking; ordinary prose has no word whitelist."""
    if not isinstance(text, str) or not text.strip():
        return False
    if any(ref not in (fact_ids if kind == 'fact' else basis_refs) for kind, ref in TOKEN.findall(text)):
        return False
    # Unclosed, stray, unknown or whitespace-bearing placeholders fail closed.
    residue = TOKEN.sub('', text)
    return '{' not in residue and '}' not in residue


def _check_prose(issue, facts, refs, matcher, names):
    patient = set()
    for fact in facts:
        for text in [fact['assertion'], *fact['raw_fields'].values()]:
            patient.update((m['type'], m['normalised']) for m in _mentions(text, matcher, names))
    basis = {(m['type'], m['normalised']) for ref in refs
             for m in _mentions(ref['excerpt'], matcher, names) if m['type'] != 'drug'}
    mentions = []
    for field in ISSUE_FIELDS:
        for mention in _mentions(issue[field], matcher, names, placeholders=True):
            key = (mention['type'], mention['normalised'])
            # Prefer explicit basis provenance for guideline numbers shared with facts.
            source = 'basis' if key in basis else 'fact' if key in patient else None
            mentions.append({**mention, 'field': field,
                'text': issue[field][mention['start']:mention['end']], 'matched_against': source})
    return mentions, [m for m in mentions if m['matched_against'] is None]


def render_report(report):
    lines = ['病历分析报告', '临床状态：待药师审核',
             '病历引用状态：' + report['record_evidence_status'],
             '已核实原文事实（仅字面来源校验）']
    for fact in report['facts']:
        if fact['record_evidence_status'] != 'verified':
            continue
        lines.append(f"[{fact['fact_id']}] {fact['assertion']}")
        for ref in fact['record_refs']:
            lines.append(f"原文：第{ref['page_no']}页 {ref['original_page_url']}\n引文：{ref['excerpt']}")
            for key in ('quality', 'recognition', 'scan_origin', 'page_handwriting_signal'):
                if ref.get(key) is not None:
                    lines.append(f"{key}：{ref[key]}")
    lines.append('模型分析（待药师审核）')
    lines.append(f"含未核实提及的问题：{report['unreferenced_issue_count']} 项")
    facts = {f['fact_id']: f for f in report['facts']}
    for issue in report['issues']:
        if issue['record_evidence_status'] == 'blocked':
            continue
        basis = {r['source_ref']: r for r in issue['basis_refs']}
        lines.append('问题提示；病历引用状态：' + issue['record_evidence_status'] + '；依据状态：' + issue['basis_status'])
        for key in ISSUE_FIELDS:
            def replace(match):
                kind, ref = match.groups()
                if kind == 'fact':
                    return f"[{ref}] {facts[ref]['assertion']}"
                source = basis.get(ref)
                return (f"{source['document_name']}（第{source['page_no']}页）：{source['excerpt']}"
                        if source else '[依据未核实]')
            text = issue[key]
            # Insert against raw offsets before placeholder expansion changes lengths.
            for mention in sorted((m for m in issue['unreferenced_mentions'] if m['field'] == key),
                                  key=lambda m: m['start'], reverse=True):
                text = text[:mention['start']] + '【未核实】' + text[mention['start']:]
            lines.append(dict(zip(ISSUE_FIELDS, ('问题点', '触发条件', '推理链路', '建议动作')))[key] + '：' + TOKEN.sub(replace, text))
    blocked = sum(f['record_evidence_status'] == 'blocked' for f in report['facts'])
    blocked += sum(i['record_evidence_status'] == 'blocked' for i in report['issues'])
    if blocked:
        lines.append(f'已阻断 {blocked} 项；原因见引用校验审计。')
    for gap in report['gaps']:
        lines.append('信息缺口：' + gap['code'])
    return '\n\n'.join(lines)


def validate_report(conn, run_id, raw, registry=None):
    """Return one safe object/output/audit for every terminal saving path."""
    audit = {'step': 'patient_record_result_contract', 'rejections': []}
    report = {'encounter_ref': {}, 'facts': [], 'issues': [], 'gaps': [],
              'record_evidence_status': 'blocked', 'basis_status': 'not_found',
              'clinical_review_status': CLINICAL_STATUS, 'unreferenced_issue_count': 0}
    def reject(path, reason):
        audit['rejections'].append({'path': path, 'reason': reason})
    try:
        context, _, _ = contexts.start_run_context(conn, run_id, lock=True)
        report['encounter_ref'] = {k: context[k] for k in ('encounter_id', 'version_id')}
        # No tolerant JSON repair: extra prose and duplicate keys both fail closed.
        def object_pairs(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError('duplicate_json_key')
                obj[key] = value
            return obj
        draft = json.loads(raw, object_pairs_hook=object_pairs) if isinstance(raw, str) else raw
        if not _keys(draft, ('encounter_ref', 'facts', 'issues', 'gaps')):
            raise ValueError('report_shape_invalid')
        if draft['encounter_ref'] != report['encounter_ref']:
            raise ValueError('encounter_ref_mismatch')
        if not all(isinstance(draft[k], list) for k in ('facts', 'issues', 'gaps')):
            raise ValueError('report_arrays_required')
        ids = []
        for fact in draft['facts']:
            if (not _keys(fact, ('fact_id', 'dimension', 'raw_fields', 'assertion', 'record_refs'))
                    or not isinstance(fact['fact_id'], str) or not re.fullmatch(r'[\w-]+', fact['fact_id'])
                    or fact['fact_id'] in ids or fact['dimension'] not in DIMENSIONS
                    or not isinstance(fact['assertion'], str) or not fact['assertion']
                    or not isinstance(fact['raw_fields'], dict) or not fact['raw_fields']
                    or not all(re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', k) and isinstance(v, str) and v
                               for k, v in fact['raw_fields'].items())
                    or not isinstance(fact['record_refs'], list)):
                raise ValueError('fact_shape_invalid')
            ids.append(fact['fact_id'])
        for index, fact in enumerate(draft['facts']):
            path = f'facts[{index}]'
            refs, errors = [], []
            for claim in fact['record_refs']:
                ref, reason = _record_ref(conn, run_id, claim)
                if reason: errors.append(reason)
                else: refs.append(ref)
            if not refs: errors.append('record_evidence_missing')
            if refs and not any(fact['assertion'] == r['excerpt'] and
                    all(_literal_field(v, r['excerpt']) for v in fact['raw_fields'].values()) for r in refs):
                errors.append('fact_not_literal_in_record')
            for reason in errors: reject(path, reason)
            # Blocked draft facts remain auditable, but never enter verified prose.
            report['facts'].append({**fact, 'record_refs': refs,
                'record_evidence_status': 'blocked' if errors else 'verified',
                'basis_status': 'not_found', 'clinical_review_status': CLINICAL_STATUS})
        verified = {f['fact_id'] for f in report['facts'] if f['record_evidence_status'] == 'verified'}
        matcher, names = _drug_matcher(report['facts'])
        for index, issue in enumerate(draft['issues']):
            if (not _keys(issue, (*ISSUE_FIELDS, 'fact_ids', 'basis_refs'))
                    or not _strings(issue['fact_ids']) or not isinstance(issue['basis_refs'], list)):
                raise ValueError('issue_shape_invalid')
            path = f'issues[{index}]'
            claims = issue['basis_refs']
            refs, reasons = [], []
            for claim in claims:
                ref, reason = _basis_ref(registry, run_id, claim)
                if reason: reject(path + '.basis_refs', reason)
                else: refs.append(ref)
            basis_ids = [c.get('source_ref') for c in claims if isinstance(c, dict)]
            if not issue['fact_ids'] or not set(issue['fact_ids']) <= verified:
                reasons.append('issue_fact_not_verified')
            if not all(_issue_text(issue[k], issue['fact_ids'], basis_ids) for k in ISSUE_FIELDS):
                reasons.append('issue_invalid_placeholder_or_text')
            for reason in reasons: reject(path, reason)
            mentions, unmatched = ([], []) if reasons else _check_prose(issue,
                [f for f in report['facts'] if f['fact_id'] in issue['fact_ids']], refs, matcher, names)
            # Preserve unmatched prose for pharmacist review; only structure blocks.
            report['issues'].append({**issue, **({k: '' for k in ISSUE_FIELDS} if reasons else {}),
                'basis_refs': refs, 'record_evidence_status': 'blocked' if reasons else 'partial' if unmatched else 'verified',
                'prose_check': 'blocked' if reasons else 'unreferenced_mentions' if unmatched else 'matched',
                'prose_mentions': mentions, 'unreferenced_mentions': unmatched,
                'basis_status': 'not_found' if not claims else ('source_verified' if len(refs) == len(claims) else 'unverified'),
                'clinical_review_status': CLINICAL_STATUS})
        for gap in draft['gaps']:
            if (not _keys(gap, ('code', 'fact_ids')) or gap['code'] not in GAP_CODES
                    or not _strings(gap['fact_ids']) or not set(gap['fact_ids']) <= set(ids)):
                raise ValueError('gap_shape_invalid')
            report['gaps'].append(gap)
        if not report['facts'] and report['issues']:
            reject('issues', 'facts_required_for_issues')
    except (ValueError, TypeError, HTTPException) as exc:
        reject('report', str(exc.detail) if isinstance(exc, HTTPException) else str(exc))
        report['facts'], report['issues'], report['gaps'] = [], [], []
    failed = any(not r['path'].endswith('.basis_refs') for r in audit['rejections'])
    report['unreferenced_issue_count'] = sum(i['prose_check'] == 'unreferenced_mentions' for i in report['issues'])
    report['record_evidence_status'] = ('blocked' if failed else 'partial' if report['unreferenced_issue_count']
                                        else 'verified' if report['facts'] else 'not_found')
    statuses = [i['basis_status'] for i in report['issues']]
    report['basis_status'] = ('unverified' if 'unverified' in statuses else
                            'source_verified' if statuses and all(s == 'source_verified' for s in statuses) else
                            'unverified' if 'source_verified' in statuses else 'not_found')
    # Prose partial is a report annotation, not a new general_run DB lifecycle.
    audit.update(status='failed' if failed else 'success',
                 record_evidence_status=report['record_evidence_status'], basis_status=report['basis_status'],
                 clinical_review_status=CLINICAL_STATUS,
                 unreferenced_issue_count=report['unreferenced_issue_count'],
                 facts=report['facts'], issues=report['issues'])
    return {'status': audit['status'], 'output_object': report, 'output': render_report(report),
            'patient_record_report_active': True,
            'error': 'PATIENT_RECORD_REPORT_INVALID' if failed else None,
            'warnings': (['patient_record_report_invalid'] if failed else []) +
                        (['patient_record_basis_unverified'] if report['basis_status'] == 'unverified' else []) +
                        (['patient_record_unreferenced_mentions'] if report['unreferenced_issue_count'] else []),
            'audit': audit}
