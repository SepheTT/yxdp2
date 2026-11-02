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


def issue_sources(report,issue):
    ids=set(issue.get('fact_ids',[]))
    for field in FIELDS:
        text=issue.get(field) or ''
        ids.update(m[2] for m in TOKEN.finditer(text) if m[1]=='fact')
        ids.update(m[0][1:-1] for m in MARKER.finditer(text))
    refs=[]
    for fact in report.get('facts',[]):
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
    literals=[r.get('excerpt','') for r in sources]
    literals += [f.get('assertion','') for f in report.get('facts',[]) if f['fact_id'] in issue.get('fact_ids',[])]
    # Remove exact known source fragments only, not clinical values/short drug names.
    fragments=sorted({s.strip() for text in literals for s in [text,*text.splitlines()] if len(s.strip())>=20},key=len,reverse=True)
    for field in FIELDS:
        text=issue.get(field) or ''
        for m in sorted((m for m in issue.get('unreferenced_mentions',[]) if m.get('field')==field),key=lambda m:m['start'],reverse=True):
            text=text[:m['start']]+'【未核实】'+text[m['start']:]
        def replace(m):
            known=any(f['fact_id']==m[2] and f.get('record_evidence_status')=='verified' for f in report.get('facts',[])) if m[1]=='fact' else any(r['source_ref']==m[2] for r in issue.get('basis_refs',[]))
            return '（见原文出处）' if known else '【未核实】'
        text=TOKEN.sub(replace,text)
        for fragment in fragments:text=text.replace(fragment,'')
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
