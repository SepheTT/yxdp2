"""Literal assertion guard shared by extraction and publication.

No medical inference: ambiguous scope is review-only, never affirmative by default.
"""
import copy
import re

# Longest forms first: a substring such as 排除 cannot override 不排除.
MARKERS = re.compile(r'不建议使用|建议(?:排除|考虑|使用)|(?:尚未|不能|不|未|无)(?:考虑|排除|支持|可能|建议|使用|予以|给予|应用|接受|否认)|无需|无须|尚不能排除|不能排除|暂不能排除|暂不考虑|不支持本病|不支持|不排除|可排除|暂排除|尚未|未见|未予|未行|未用|未使用|不予|不用|停用|停止使用|否认|拒绝|疑似|可能性大|可能|考虑为|考虑|待排|排除|计划使用|计划|拟施手术|拟行|建议|入院后需|诊疗计划|康复计划|治疗计划|预防措施如下|不|无|未')
DIRECT = re.compile(r'(?:[“"：:\s]|为|有|患有|使用|给予|予以|行)*$')
CLOSING = re.compile(r'不支持本病|暂不考虑(?:该病|本病)?|不能排除|不排除|可排除|暂排除')
BOUNDARY = re.compile(r'(?:[（(]\d+[）)]|(?:^|\s)\d+[.、])|初步诊断|入院诊断|出院诊断|诊疗计划|治疗计划')


def protect(candidate, atom, lookup):
    """Attach source-backed qualifiers; ambiguous mentions remain review-only."""
    if not isinstance(candidate.get('fields'),dict):return candidate
    if candidate.get('dimension')=='exam_report':
        # A report can contain multiple assertions; never assign one polarity to
        # the whole report. Missing qualifier-bearing clauses require review.
        c=copy.deepcopy(candidate)
        body=' '.join(str(v or '') for k,v in c.get('fields',{}).items() if k in {'findings','conclusion'})
        for m in MARKERS.finditer(atom['text']):
            clause=atom['text'][m.start():].split('。')[0].split('；')[0]
            if clause.strip() and clause.strip() not in body:c['uncertain']=True
        return c
    if candidate.get('dimension') not in {'diagnosis','medication_order','procedure'}:
        return candidate
    c=copy.deepcopy(candidate);name=c.get('fields',{}).get('name')
    if not isinstance(name,str) or not name:return c
    if not isinstance(c.get('field_spans'),dict) or not isinstance(c.get('additional_sources',[]),list):return c
    # Qualifier recovery cannot legitimize an invalid supplied excerpt.
    compact=lambda value:re.sub(r'\s+','',value)
    for fragment in [c]+c.get('additional_sources',[]):
        if not isinstance(fragment,dict) or not isinstance(fragment.get('field_spans'),dict):return c
        source=lookup.get(fragment.get('atom_id'))
        excerpt=fragment.get('excerpt')
        if not source or not isinstance(excerpt,str) or not compact(excerpt) or compact(excerpt) not in compact(source.get('source_text',source['text'])):return c
    dimension=c['dimension'];text=atom['text']; hits=list(re.finditer(re.escape(name),text))
    if len(hits)!=1:
        # Whitespace-joined names and repeated occurrences cannot select a unique
        # assertion span. Do not invent which occurrence was intended.
        if MARKERS.search(text):c['uncertain']=True
        return c
    hit=hits[0];before=text[:hit.start()]
    left=max(before.rfind(x) for x in ('。','；',';','，',',') + (('\n',) if atom.get('row_no') is not None else ()))+1
    prefix=before[left:]; found=[]
    for m in MARKERS.finditer(prefix):
        if DIRECT.fullmatch(prefix[m.end():]):found.append((m.group(),atom))
    # A diagnosis may itself retain the qualifier as part of its literal name.
    m=MARKERS.match(name)
    if m and m.group() not in {'不','无','未'} and not re.match(r'无症状|不全|不良|不齐',name):found.append((m.group(),atom))
    # A labeled differential entry may end on a later physical line. Only a
    # same-document/page contiguous numbered entry, never an arbitrary paragraph.
    if dimension=='diagnosis' and re.match(r'\s*[:：]',text[hit.end():]):
        members=list(lookup.values()); index=next((i for i,a in enumerate(members) if a['atom_id']==atom['atom_id']),None)
        tail=text[hit.end():]; boundary=BOUNDARY.search(tail)
        segment=tail[:boundary.start()] if boundary else tail
        for m in CLOSING.finditer(segment):found.append((m.group(),atom))
        c['uncertain']=True
        numbered=bool(re.search(r'(?:[（(]\d+[）)]|\d+[.、])\s*$',before))
        if numbered and not boundary and index is not None:
            for a in members[index+1:index+11]:
                if a['document_id']!=atom['document_id'] or a['page_no']!=atom['page_no'] or a['row_no'] is not None:break
                t=a['text'];boundary=BOUNDARY.search(t);segment=t[:boundary.start()] if boundary else t
                for m in CLOSING.finditer(segment):found.append((m.group(),a))
                if boundary:break
    # Action plans may have a label before intervening words. Such scope cannot
    # establish administration. A document title alone is not literal evidence.
    if dimension in {'medication_order','procedure'}:
        pattern=r'计划使用|治疗计划|诊疗计划|入院后需|建议|不用|停用|拒绝'
        if dimension=='procedure':pattern=r'拟施手术|拟行|'+pattern
        for m in re.finditer(pattern,prefix):
            found.append((m.group(),atom))
        if re.search(r'同意|沟通|计划',atom.get('document_type','')):c['uncertain']=True
        if atom.get('row_no') is None:
            local_plan=re.search(r'诊疗计划|康复计划|入院后需|预防措施如下',before)
            if local_plan and not found:found.append((local_plan.group(),atom))
        if atom.get('row_no') is None and not re.search(r'目前(?:口服|使用)|已(?:行|用|予|实施|给予)',text):
            # Explicit plan heading governs its following list, including a
            # continued numbered list on the next page of the same document.
            members=list(lookup.values());index=next(i for i,a in enumerate(members) if a['atom_id']==atom['atom_id'])
            for a in reversed(members[:index]):
                if a['document_id']!=atom['document_id'] or atom['page_no']-a['page_no'] not in (0,1):break
                if re.search(r'医生签名|医师签名|诊疗经过|治疗经过|出院情况|治疗期间需注意',a['text']):break
                m=re.search(r'诊疗计划|康复计划|入院后需|预防措施如下',a['text'])
                if m:
                    if not found:found.append((m.group(),a))
                    break
    # Unknown model assertions must never be silently dropped and promoted.
    if c.get('fields',{}).get('assertion') and not found:c['uncertain']=True
    if not found:return c
    unique={(v,a['atom_id']) for v,a in found}
    if len(unique)>1:
        c['uncertain']=True
        # Do not choose between different statements of the same diagnosis.
        if len({v for v,_ in unique})>1:return c
    value,source=found[-1]
    c['fields']['assertion']=value;c['uncertain']=True
    fragments=[c]+c.get('additional_sources',[])
    for fragment in fragments:fragment['field_spans'].pop('assertion',None)
    target=next((s for s in fragments if s['atom_id']==source['atom_id'] and s['unit_id']==source['unit_id']),None)
    if target is None:
        target={k:source[k] for k in ('atom_id','unit_id','page_no','row_no')}
        target.update(excerpt=source['text'],field_spans={})
        c.setdefault('additional_sources',[]).append(target)
    target['field_spans']['assertion']=value
    # Expand to the actual unit; the regular gate checks every field and source.
    target['excerpt']=source['text']
    return c
