"""Read-only presentation of persisted source-bound reports; never alters evidence."""
import re
from app.core.database import fetch_one, loads_json

FIELDS=('problem','trigger','reasoning','recommendation')
TOKEN=re.compile(r'\{(fact|basis):([^{}]+)\}')
MARKER=re.compile(r'\[(?:m_[\w-]+|(?:basics|procedures|diagnoses|labs)_[\w-]+)\]')


def report_status_label(value):
    return {'verified': '已核实', 'partial': '部分未核实', 'blocked': '已阻断',
            'not_found': '未找到', 'source_verified': '来源已核实',
            'unverified': '未核实', 'pending_pharmacist_review': '待药师审核'}.get(value, '状态待确认')


def gap_detail(gap):
    detail = gap.get('detail') or ''
    if detail and gap.get('detail_origin') == 'model':
        if gap.get('code') == 'record_evidence_missing':
            detail = '病历未记载：' + detail
        return detail + '（模型说明，不可引用）'
    return detail


def record_identity(conn, version_id):
    row=fetch_one(conn,'''SELECT confirmed_values_json FROM encounter_identity_confirmations
        WHERE version_id=%s ORDER BY confirmed_at DESC,confirmation_id DESC LIMIT 1''',(version_id,))
    values={}
    for item in loads_json((row or {}).get('confirmed_values_json'),[]):
        if item['field'] in ('medical_record_no','inpatient_no','admission_date','hospital'):
            values.setdefault(item['field'],[])
            if item['value'] not in values[item['field']]:values[item['field']].append(item['value'])
    number=' / '.join(values.get('medical_record_no') or values.get('inpatient_no') or [])
    date=' / '.join(values.get('admission_date',[]));hospital=' / '.join(values.get('hospital',[]))
    return dict(record_number=number,admission_date=date,hospital=hospital,
                label=' · '.join(v for v in [('病案号 '+number) if number else '病案号未确认',date+' 入院' if date else '',hospital] if v))


_IDENTITY_FIELDS = re.compile(
    r'(?:姓名\s*[:：]\s*(?:[\u3400-\u9fff]{2,4}|[A-Za-z]+(?:[ ·-][A-Za-z]+){0,3})'
    r'|(?:病案号|住院号|门诊号|身份证号)\s*[:：]\s*[A-Za-z0-9-]{1,32}'
    r'|性别\s*[:：]\s*(?:男性|女性|男|女|未知|未记录)'
    r'|年龄\s*[:：]\s*\d{1,3}(?:\.\d+)?(?:[ \t]*(?:岁|个月|月|天|日))?)'
    r'(?=\s|[,，;；、。|】\]]|$)'
)
_IDENTITY_KEYS = {'patient_name', 'name', 'sex', 'gender', 'age', 'medical_record_no',
                  'inpatient_no', 'outpatient_no', 'id_number', '姓名', '性别', '年龄', '病案号'}


def identity_only(fact):
    fields = fact.get('raw_fields') or {}
    if isinstance(fields, dict) and fields and not set(fields).issubset(_IDENTITY_KEYS):
        return False
    text = fact.get('assertion')
    if not isinstance(text, str):
        return False
    remaining, count = _IDENTITY_FIELDS.subn('', text)
    return count > 0 and not remaining.strip(' \t\r\n,，;；、。|【】[]')


def visible_facts(report):
    return [fact for fact in report.get('facts', []) if not identity_only(fact)]


def annotated_text(text, mentions, field):
    """Saved positions use Python code points; unresolved boundaries stay explicit."""
    insertions, uncertain = set(), False
    for mention in mentions or ():
        if mention.get('field') != field:
            continue
        start, end = mention.get('start'), mention.get('end')
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
            uncertain = True
            continue
        # The host parser already delimited these complete values, even in
        # joined text such as “10月2日08:31” or “999mg需核对”.
        if mention.get('type') in ('date', 'time', 'quantity') and mention.get('text') == text[start:end]:
            insertions.add(end)
            continue
        while end < len(text) and (text[end].isascii() and text[end].isalnum()):
            end += 1
        if end < len(text) and (text[end] in '/／' or '\u3400' <= text[end] <= '\u9fff'):
            uncertain = True
            continue
        insertions.add(end)
    for end in sorted(insertions, reverse=True):
        if not text[end:].startswith('【未核实】'):
            text = text[:end] + '【未核实】' + text[end:]
    if uncertain and not text.endswith('（本段部分内容未核实）'):
        text += '（本段部分内容未核实）'
    return text


def reading_notice(coverage):
    if not coverage or not coverage.get('question_scoped'):
        return ''
    count = coverage.get('original_read_count')
    reading = (f'已读取病历原文 {count} 条' if type(count) is int and count > 0
               else '未读取病历原文' if count == 0 else '未保存病历原文读取数量')
    if coverage.get('expected_count'):
        reading += f"。预整理条目 {coverage['expected_count']} 条，本次交付 {coverage.get('delivered_count', 0)} 条"
        if coverage.get('pending_count'):
            reading += f"，还有 {coverage['pending_count']} 条未交付"
    return reading + '。'


def recognition_notice(ref):
    if ref.get('page_handwriting_signal'):
        return '含手写内容，请核对原页。'
    if any(ref.get(k) for k in ('quality', 'recognition', 'scan_origin')):
        return '原文识别情况可在原页核对。'
    return ''


def issue_sources(report,issue):
    ids=set(issue.get('fact_ids',[]))
    for field in FIELDS:
        text=issue.get(field) or ''
        ids.update(m[2] for m in TOKEN.finditer(text) if m[1]=='fact')
        ids.update(m[0][1:-1] for m in MARKER.finditer(text))
    refs=[]
    for fact in visible_facts(report):
        if fact['fact_id'] in ids:
            refs.extend({**r,'source_kind':'record','record_evidence_status':fact.get('record_evidence_status')} for r in fact.get('record_refs',[]))
    refs.extend({**r,'source_kind':'basis'} for r in issue.get('basis_refs',[]))
    # Distinct physical refs must survive even if their excerpts happen to match.
    seen=set();result=[]
    for ref in refs:
        key=repr(sorted((k,repr(v)) for k,v in ref.items()))
        if key not in seen:result.append(ref);seen.add(key)
    return result


def issue_fields(report,issue):
    sources=issue_sources(report,issue); result={};detached=[]
    hidden = {f['fact_id'] for f in report.get('facts', []) if identity_only(f)}
    literals=[r.get('excerpt','') for r in sources]
    literals += [f.get('assertion','') for f in report.get('facts',[]) if f['fact_id'] in issue.get('fact_ids',[])]
    # Remove exact known source fragments only, not clinical values/short drug names.
    fragments=sorted({s.strip() for text in literals for s in [text,*text.splitlines()] if len(s.strip())>=20},key=len,reverse=True)
    for field in FIELDS:
        text=issue.get(field) or ''
        def replace(m):
            if m[1] == 'fact' and m[2] in hidden:
                return ''
            known=any(f['fact_id']==m[2] and f.get('record_evidence_status')=='verified' for f in report.get('facts',[])) if m[1]=='fact' else any(r['source_ref']==m[2] for r in issue.get('basis_refs',[]))
            return '（见原文出处）' if known else '【未核实】'
        mentions = issue.get('unreferenced_mentions', [])
        # Strip a copied source before annotating it; positions belong to the original string.
        if any(fragment in text for fragment in fragments):
            for fragment in fragments:
                text = text.replace(fragment, '')
            if any(m.get('field') == field for m in mentions):
                text += '（本段部分内容未核实）'
        else:
            text = annotated_text(text, mentions, field)
        text=TOKEN.sub(replace,text)
        for identity in {f['fact_id'] for f in report.get('facts',[])} | {r['source_ref'] for r in issue.get('basis_refs',[])}:
            text=text.replace('['+identity+']','')
        lines=[]
        for line in text.splitlines():
            if line.count('|')>=3 or line.count('\t')>=3:
                detached.append(dict(source_ref='',field=field,excerpt=line,source_kind='unlocated',record_evidence_status='unverified'));continue
            lines.append(line)
        text=MARKER.sub('', '\n'.join(lines))
        result[field]=re.sub(r'\n{3,}','\n\n',text).strip()
    if issue.get('evidence_floor_verdict') == '需人工':
        result['problem'] = '【需人工】' + result['problem']
    return dict(**result,original_sources=sources+detached)


def summary_note_text(report, note):
    """Render explicit notes and historical host-moved issues without recategorizing."""
    if 'issue' in note:
        fields = issue_fields(report, note['issue'])
        return '；'.join(fields[k] for k in FIELDS if fields[k])
    text = note.get('text', '')
    if note.get('unverified_fact_ids'):
        text += '（引用的病历内容未核实到原文）'
    return text

_REPORT_FIELDS = ('record_evidence_status', 'basis_status', 'clinical_review_status',
                  'display', 'ledger_status', 'analysis_completion', 'result_completion')
_FACT_FIELDS = ('fact_id', 'dimension', 'assertion', 'record_evidence_status', 'basis_status',
                'clinical_review_status', 'model_text_status', 'source_type')
_ISSUE_FIELDS = ('issue_id', 'record_evidence_status', 'basis_status', 'clinical_review_status',
                 'evidence_floor_verdict', 'evidence_floor_reasons', 'fact_ids')
_SOURCE_FIELDS = ('source_ref', 'source_kind', 'record_evidence_status', 'excerpt', 'quote', 'channel',
                  'general_run_id', 'document_name', 'document_id', 'page_no', 'unit_id', 'start', 'end',
                  'source_date', 'row_no', 'representation',
                  'locator', 'locators', 'original_locations', 'original_page_url', 'location', 'physical_spans',
                  'scan_origin', 'page_handwriting_signal')


def _selected(value, fields):
    return {key: value[key] for key in fields if key in value}


def report_view(report, *, technical=False):
    """A result-facing copy. Frozen report, indexes and review digest stay intact."""
    if not isinstance(report, dict) or not report.get('encounter_ref') or 'facts' not in report or 'issues' not in report:
        return report
    projected = {**report, 'facts': visible_facts(report),
                 'issues': [{**issue, 'display_fields': issue_fields(report, issue)}
                            for issue in report['issues']],
                 'reading_notice': reading_notice(report.get('material_coverage'))}
    if technical:
        return projected

    def source_view(ref):
        view = _selected(ref, _SOURCE_FIELDS)
        if notice := recognition_notice(ref):
            view['recognition_notice'] = notice
        return view

    facts = [{**_selected(fact, _FACT_FIELDS),
              'raw_fields': {k: v for k, v in (fact.get('raw_fields') or {}).items()
                             if k not in _IDENTITY_KEYS - {'name'}},
              'record_refs': [source_view(ref) for ref in fact.get('record_refs', [])]}
             for fact in projected['facts']]
    visible_ids = {fact['fact_id'] for fact in facts}
    hidden_ids = {fact['fact_id'] for fact in report['facts']} - visible_ids

    def subject(source):
        return {**source, 'fact_ids': [key for key in source.get('fact_ids', []) if key in visible_ids]}

    issues = []
    for issue in projected['issues']:
        display = issue['display_fields']
        text = _selected(display, FIELDS)
        issues.append({**subject(_selected(issue, _ISSUE_FIELDS)), **text,
            'basis_refs': [source_view(ref) for ref in issue.get('basis_refs', [])],
            'display_fields': {**text, 'original_sources': [source_view(ref) for ref in display['original_sources']]}})
    ledger = [{**subject(_selected(row, ('entry_id', 'name', 'source_role', 'verdict', 'reason', 'fact_ids'))),
               'basis_refs': [source_view(ref) for ref in row.get('basis_refs', [])]} for row in report.get('ledger', [])]
    return {**_selected(report, _REPORT_FIELDS), 'facts': facts, 'issues': issues, 'ledger': ledger,
            'encounter_ref': _selected(report['encounter_ref'], ('encounter_id', 'version_id')),
            'reading_notice': projected['reading_notice'],
            'gaps': [subject(_selected(gap, ('code', 'detail', 'detail_origin', 'fact_ids', 'entry_ids')))
                     for gap in report.get('gaps', [])],
            'summary_notes': [{'text': summary_note_text(report, note)} for note in report.get('summary_notes', [])],
            'ledger_missing_entries': [_selected(row, ('entry_id', 'name', 'source_role'))
                                       for row in report.get('ledger_missing_entries', [])],
            'supplement_conflicts': [_selected(row, ('field', 'record_fact_id', 'record_value', 'supplement_fact_id', 'supplement_value'))
                                     for row in report.get('supplement_conflicts', [])
                                     if not {row.get('record_fact_id'), row.get('supplement_fact_id')} & hidden_ids],
            'material_coverage': _selected(report.get('material_coverage') or {}, (
                'expected_count', 'delivered_count', 'pending_count', 'question_scoped', 'original_read_count'))}
