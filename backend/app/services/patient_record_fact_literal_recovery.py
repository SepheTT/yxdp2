"""Post-response recovery of literal items, with the unchanged evidence gate.

The model request and physical atoms stay fixed. Institutions, abbreviations,
clinical interpretation and inferred events are outside this grammar.
"""
import re

from app.services.patient_record_fact_items import LAB_UNIT, NUMBER, PLAN, VITAL_LABELS
from app.services.patient_record_fact_text_rules import DATE
from app.services.patient_record_fact_assembly import EXAM, chains, pieces

# Lexical boundaries, without an arbitrary maximum name length.
LAB_NAME=r'[★*A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff0-9★*αβγ\-/]*'


def literal_items(atom):
    if atom.get('header_no_fact'):
        return []
    if atom.get('row_no') is not None:
        return []
    text = atom['text']; output = []

    def add(dimension, fields):
        if all(value and value in text for value in fields.values()):
            output.append({'dimension':dimension, 'fields':fields})

    def prospective(start):
        left=max(text.rfind(mark,0,start) for mark in ('。','；',';','，',',','\n'))+1
        return bool(PLAN.search(text[left:start]) or re.search(r'若|如果|假设|例如|示例|参考|目标|正常值',text[left:start]))

    lab_context = re.search(r'检验|化验|免疫组化|血常规|血生化|肝功|肾功|抗体|抗原',
                            atom.get('document_type','') + text) or atom.get('narrative_window')
    if lab_context and not re.search(r'病案首页|费用|医嘱|同意|计划',atom.get('document_type','')):
        # Parentheses are printed result syntax. Preserve the full literal
        # suffix (including sign/percentage), rather than silently stripping it.
        name = r'(?:[A-Za-z][A-Za-z0-9αβγ\-/]*|[\u4e00-\u9fff]+)'
        for m in re.finditer(r'(?<![A-Za-z0-9])('+name+r')\s*([（(][^()（）\n，,；;]+[）)])',text):
            if (not prospective(m.start()) and not re.search(r'时间|日期|编号|代码|范围|参考',m[1])
                    and m[1] not in VITAL_LABELS and re.search(r'[+\-]|阳性|阴性|反应|滤泡|\d\s*%',m[2])):
                add('lab_result',{'name':m[1],'result':m[2]})
        # Explicit numeric/qualitative pairs, bounded by their own delimiter.
        # No lexical hospital aliases and no reference-range values as results.
        for m in re.finditer(r'(?<![A-Za-z\u4e00-\u9fff0-9])('+LAB_NAME+r')\s*[:：]\s*('
                +NUMBER+r'(?:\s*[（(](?:非)?反应(?:性)?[）)])?)\s*('
                +LAB_UNIT+r')?(?=[，,；;。\s]|$)',text):
            if not prospective(m.start()) and not re.search(r'时间|日期|号$|次数|范围|参考|目标|正常值|代码|诊断|金额',m[1]) and m[1] not in VITAL_LABELS:
                fields={'name':m[1],'result':m[2]}
                if m[3]:fields['unit']=m[3]
                add('lab_result',fields)
        shared=re.compile(r'(?:^|[:：；;。\n])\s*('+LAB_NAME+r'(?:、'+LAB_NAME+
            r')+)\s*(?:[:：]\s*|均\s*)(正常|阴性|阳性|未见异常)(?=[，,；;。]|$)')
        for m in shared.finditer(text):
            left=max(text.rfind(mark,0,m.start()) for mark in ('。','；',';'))+1
            tail=re.split(r'[。；;]',text[m.end():],maxsplit=1)[0]
            if PLAN.search(text[left:m.start()]) or re.search(r'但|除|部分|分别|疑|可能|待|未复查',tail):continue
            for member in m[1].split('、'):
                add('lab_result',{'name':member,'result':m[2]})

    # These are written measurement labels, not an institutional shorthand.
    labels='|'.join(map(re.escape,sorted(VITAL_LABELS-{'意识'},key=len,reverse=True)))
    units=r'(?:℃|°C|次/分|次/min|mmHg|kPa|%|mL|ml|L)'
    for m in re.finditer('('+labels+r')\s*(?:[（(]('+units+r')[）)])?\s*[:：]?\s*('
            +NUMBER+r'(?:/'+NUMBER+r')?)\s*('+units+r')?(?=[，,；;。\s]|$)',text):
        if prospective(m.start()):continue
        fields={'name':m[1],'value':m[3]}
        if m[4] or m[2]:fields['unit']=m[4] or m[2]
        add('vital_sign',fields)

    # A dated, explicitly named report owns its following body. A second date,
    # diagnostic/plan/signature heading or next report ends that body.
    anchors=list(re.finditer('('+DATE+r')\s*('+EXAM+r')\s*[:：]\s*',text))
    for i,m in enumerate(anchors):
        if prospective(m.start()):continue
        body=text[m.end():anchors[i+1].start() if i+1<len(anchors) else len(text)]
        stop=re.search(DATE+r'|辅助检查符合本诊断|(?:初步诊断|入院诊断|出院诊断|诊疗计划|治疗计划|医师|签名)\s*[:：]',body)
        body=body[:stop.start()] if stop else body
        body=body.strip()
        if not body:continue
        fields={'name':m[2],'time':m[1]}
        parts=re.split(r'(?:超声提示|影像学诊断|检查结论|诊断意见)[:：]\s*',body,maxsplit=1)
        if parts[0].strip():fields['findings']=parts[0].strip()
        if len(parts)==2 and parts[1].strip():fields['conclusion']=parts[1].strip()
        add('exam_report',fields)
    return output


def recover(data, refs, dimensions=None):
    """Add missing literal pairs only after a non-contradictory model receipt.

    Failed, ambiguous, missing and conflicting refs cannot be promoted. Existing
    semantic values and their sources are not replaced by an inventory guess.
    """
    from app.services.patient_record_facts import ws, not_counted
    original={r for item in data['facts'] for r in [item['ref']]+[s['ref'] for s in item['additional_sources']]}
    forbidden=set(data['failed']+data['needs_review']) | (original & set(data['no_fact']))
    # A countability rejection cannot seed unrelated facts from its paragraph.
    forbidden.update(item['ref'] for item in data['facts'] if item['ref'] in refs
                     and not_counted(item, refs[item['ref']]))
    answered=original | set(data['no_fact'])
    reverse={a['atom_id']:ref for ref,a in refs.items()}

    def insert(item,cited):
        dim=item['dimension']; fields=item['fields']
        if dimensions and dim not in dimensions:return
        if any(ref in forbidden or ref not in answered for ref in cited):return
        existing=[]
        for x in data['facts']:
            if x['dimension']!=dim or not set(cited)&{x['ref'],*(s['ref'] for s in x['additional_sources'])}:continue
            old_name=x['fields'].get('name','')
            if ws(old_name)==ws(fields['name']):
                existing.append(x)
        if existing:
            # The same explicitly printed parenthesized result was returned
            # without its delimiters. Restore punctuation in place; this is
            # one observation, never an additional competing fact.
            if (dim=='lab_result' and len(existing)==1 and len(cited)==1 and
                    re.fullmatch(r'[（(].+[）)]',fields['result']) and
                    ws(existing[0]['fields'].get('result',''))==ws(fields['result'][1:-1])):
                existing[0]['fields']['result']=fields['result']
                existing[0]['uncertain']=True
            return
        data['facts'].append({**item,'ref':cited[0],'additional_sources':[{'ref':r} for r in cited[1:]],
            'uncertain':True,'combination_unclear':False})
        for ref in cited:
            if ref in data['no_fact']:data['no_fact'].remove(ref)
    # Prefer a complete reversible chain over its truncated first-line view.
    for group in chains(refs.values()):
        if len(group)<2:continue
        synthetic={**group[0],'text':'\n'.join(a['text'] for a in group)}
        for item in literal_items(synthetic):
            bindings=[]
            for key,value in item['fields'].items():
                if key=='name' and item['dimension']=='exam_report':
                    # The modality can reappear in a conclusion label. Bind
                    # the written dated title, never that second occurrence.
                    anchors=[a for a in group if re.search('('+DATE+r')\s*'+re.escape(value)+r'\s*[:：]',a['text'])]
                    binding={anchors[0]['atom_id']:value} if len(anchors)==1 else {}
                else:binding=pieces(value,group)
                bindings.append(binding)
            if not all(bindings) or not any(len(b)>1 for b in bindings):continue
            used={aid for b in bindings for aid in b}
            indices=[i for i,a in enumerate(group) if a['atom_id'] in used]
            insert(item,[reverse[a['atom_id']] for a in group[min(indices):max(indices)+1]])
    for ref,a in refs.items():
        if ref in forbidden or ref not in answered:continue
        for item in literal_items(a):insert(item,[ref])
    return data
