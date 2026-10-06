"""Conservative native-text table projection. Original blocks are never mutated."""
from __future__ import annotations
import math
import re

# Only an entire line of literal column labels is a header. Compound labels are
# matched longest first; spacing inside a merged header supplies column anchors.
LABELS=('异常结果提示','参考范围','参考区间','检测项目','项目名称','检测结果','检验结果',
        '测量单位','检测方法','中文名称','参考值','项目','结果','单位','提示','序号','代号','序')
LABEL_RE=re.compile('|'.join(LABELS))


def box(u):
    b=(u.get('coordinates') or {}).get('bbox')
    if (isinstance(b,(list,tuple)) and len(b)==4 and
        all(type(v) in (int,float) and math.isfinite(v) for v in b) and b[0]<b[2] and b[1]<b[3]):
        return b


def lines(units):
    result=[]
    for u in sorted(units,key=lambda u:(box(u)[1],box(u)[0],u['unit_id'])):
        b=box(u)
        # Compare against the common vertical intersection, not a transitive
        # union which can accidentally join adjacent baselines.
        matches=[r for r in result if min(r['bottom'],b[3])-max(r['top'],b[1])>=.5*min(r['bottom']-r['top'],b[3]-b[1])]
        if len(matches)==1:
            r=matches[0]; r['top']=max(r['top'],b[1]); r['bottom']=min(r['bottom'],b[3]); r['units'].append(u)
        else: result.append({'top':b[1],'bottom':b[3],'units':[u]})
    for r in result: r['units'].sort(key=lambda u:(box(u)[0],u['unit_id']))
    return sorted(result,key=lambda r:r['top'])


def header_columns(row):
    columns=[]
    def width(text): return sum(1 if ord(c)>255 else .5 for c in text)
    for u in row['units']:
        text=u['full_text']; matches=list(LABEL_RE.finditer(text))
        if not matches or LABEL_RE.sub('',text).strip(): return []
        b=box(u); total=width(text)
        for m in matches:
            left=b[0]+(b[2]-b[0])*width(text[:m.start()])/total
            right=b[0]+(b[2]-b[0])*width(text[:m.end()])/total
            columns.append({'text':m.group(),'left':left,'right':right,'block':u})
    # Sequence and code are one non-value column when their labels share a
    # block. Native PDF extraction commonly combines their body cells too.
    if len(columns)>1 and columns[0]['text'] in {'序','序号'} and columns[1]['text']=='代号' and columns[0]['block']['unit_id']==columns[1]['block']['unit_id']:
        columns=[{**columns[0],'text':'序代号','right':columns[1]['right']}]+columns[2:]
    names={c['text'] for c in columns}
    if not (names&{'项目','检测项目','项目名称','中文名称'} and names&{'结果','检测结果','检验结果'} and
            names&{'单位','测量单位','参考范围','参考区间','参考值'}): return []
    if any(a['right']>b['left'] for a,b in zip(columns,columns[1:])): return []
    return columns


def lab_parts(text, names):
    """Split literal merged lab cells only at explicit lexical boundaries.

    No character-coordinate interpolation, vocabulary guessing or value repair.
    The caller additionally requires that the block reaches the assigned axes.
    """
    number=r'[<>＜＞≤≥]?[+-]?\d+(?:\.\d+)?'
    reference=number+r'(?:--?[+-]?\d+(?:\.\d+)?)?'
    unit=r'[A-Za-zμµ°%/0-9^]+'
    if len(names)>1 and names[0]=='序代号' and names[1] in {'检测项目','项目','项目名称','中文名称'}:
        # A single code token followed by a literal name. An English name needs
        # multiple words or parentheses; code-only and fused tokens stay text.
        m=re.fullmatch(r'((?:\d+\s+)?[A-Za-z][A-Za-z0-9%#+-]*)\s+(.+)',text)
        if m and (re.search(r'[\u4e00-\u9fff]',m[2]) or
                  re.fullmatch(r'[★*]?[A-Za-z][A-Za-z0-9 +/()（）-]*',m[2]) and
                  (re.search(r'\s+[A-Za-z]',m[2]) or re.search(r'[（(]',m[2]))):
            return list(m.groups())
    if len(names)>1 and names[0] in {'结果','检测结果','检验结果'} and names[1] in {'参考范围','参考区间','参考值'}:
        value=number+r'(?:\s*[（(](?:非)?反应(?:性)?[）)])?'
        m=re.fullmatch('('+value+r')\s+([↑↓＋+－-]?\s*'+reference+r')(?:\s+('+unit+'))?',text)
        if m:
            parts=[v for v in m.groups() if v is not None]
            if len(parts)==2 or len(names)>2 and names[2] in {'单位','测量单位'}:
                return parts
    if len(names)>1 and names[0] in {'参考范围','参考区间','参考值'} and names[1] in {'单位','测量单位'}:
        # The alphabetic unit itself is a unique numeric-range boundary even
        # when native extraction omitted the whitespace before it.
        literal_unit=r'[A-Za-zμµ°%/][A-Za-zμµ°%/0-9^]*'
        m=re.fullmatch('('+reference+r')\s*('+literal_unit+r')(?:\s+(.+))?',text)
        if m:
            parts=[v for v in m.groups() if v is not None]
            if len(parts)==2 or len(names)>2 and names[2]=='检测方法':
                return parts


def place_block(u,cols,laboratory=False):
    """Left-aligned cells may extend past a midpoint, but not the next anchor.

    Split only recognized lexical boundaries in cross-column native blocks;
    cell_text is a verbatim slice, full_text remains the original evidence.
    """
    b=box(u); text=u['full_text']
    # Standalone abnormal flags may precede a right-aligned reference range.
    if re.match(r'^[↑↓]\s*',text):
        reference=[i for i,c in enumerate(cols) if c['text'] in {'参考区间','参考范围','参考值'}
                   and b[0]>=cols[i-1]['right'] and (i+1==len(cols) or b[2]<cols[i+1]['left']-3)]
        if len(reference)==1: return [(reference[0],u)]
    choices=[i for i,c in enumerate(cols) if c['left']-12<=b[0] and
             (i==len(cols)-1 or b[0]<cols[i+1]['left']-12)]
    if len(choices)!=1: return None
    i=choices[0]
    if i==len(cols)-1 or b[2]<=cols[i+1]['left']-3:
        return [(i,u)]
    names=[c['text'] for c in cols]
    parts=None
    if names[i]=='序代号' and i+1<len(cols):
        m=re.fullmatch(r'((?:\d+\s+)?[A-Za-z][A-Za-z0-9%#+ -]*?)\s+([★*\u4e00-\u9fff].*)',text)
        if m and re.search(r'[\u4e00-\u9fff]',m[2]): parts=list(m.groups())
    elif names[i] in {'检测项目','项目名称','项目','中文名称'}:
        m=re.fullmatch(r'(.+?[\u4e00-\u9fff].*?)\s+([<>≤≥]?[+-]?\d+(?:\.\d+)?)',text)
        if m and names[i+1] in {'检测结果','结果','检验结果'}: parts=list(m.groups())
    elif names[i] in {'参考区间','参考范围','参考值'}:
        m=re.fullmatch(r'([↑↓]?\s*[<>≤≥]?[+-]?\d+(?:\.\d+)?(?:--?[+-]?\d+(?:\.\d+)?)?)\s+([A-Za-zμ°%/0-9^]+)(?:\s+(.+))?',text)
        if m and names[i+1] in {'测量单位','单位'}: parts=[v for v in m.groups() if v is not None]
    elif names[i] in {'测量单位','单位'} and i+1<len(cols) and names[i+1]=='检测方法':
        m=re.fullmatch(r'([A-Za-zμ°%/0-9^]+)\s+(.+)',text)
        if m: parts=list(m.groups())
    lab_split=False
    if not parts and laboratory:
        parts=lab_parts(text,names[i:]); lab_split=bool(parts)
    if not parts or i+len(parts)>len(cols): return None
    # The block must physically reach every assigned column, without crossing
    # another one. Text-only guesses cannot assign arbitrary neighboring cells.
    last=i+len(parts)-1
    if b[2]<cols[last]['left']-12 or (last+1<len(cols) and b[2]>cols[last+1]['left']-3): return None
    return [(i+j,{**u,'cell_text':part,**({'layout_uncertain':True} if lab_split else {})}) for j,part in enumerate(parts)]


def reconstruct(units,selected_sources,owners):
    pages={}
    for u in units:
        selected=selected_sources.get(str(u['page_no']),selected_sources.get(u['page_no']))
        if selected=='text_layer' and u['unit_type']=='paragraph' and u.get('source',{}).get('method')=='text_layer' and box(u):
            doc=owners.get(u['unit_id'],{}).get('document_id')
            pages.setdefault((u['page_no'],doc),[]).append(u)
    replaced={}; consumed=set()
    for page_units in pages.values():
        laboratory=all(owners.get(u['unit_id'],{}).get('document_type')=='检验报告' for u in page_units)
        rows=lines(page_units); regions=[]
        for hi,h in enumerate(rows):
            cols=header_columns(h)
            if not cols: continue
            lab_header=False
            if laboratory:
                labels=[c['text'] for c in cols]
                axes=({'项目','检测项目','项目名称','中文名称'}, {'结果','检测结果','检验结果'},
                      {'单位','测量单位'}, {'参考范围','参考区间','参考值'})
                if any(sum(label in names for label in labels)>1 for names in axes): continue
                lab_header=all(sum(label in names for label in labels)==1 for names in axes)
            accepted=[]; considered=0; aligned=0; previous=h
            for row in rows[hi+1:]:
                height=max(box(u)[3]-box(u)[1] for u in previous['units'])
                if (row['top']-previous['bottom']>3*height or header_columns(row) or
                    laboratory and any(re.search(r'(?:报告(?:时间|日期|编号)|采样(?:时间|日期)|采集时间)[:：]|检验报告单',u['full_text']) for u in row['units'])): break
                previous=row; considered+=1; cells=[[] for _ in cols]; valid=True; placed=0
                for u in row['units']:
                    assignments=place_block(u,cols,laboratory=lab_header)
                    if assignments is None: valid=False; continue
                    for column,block in assignments: cells[column].append(block)
                    placed+=1
                name=next(i for i,c in enumerate(cols) if c['text'] in {'项目','检测项目','项目名称','中文名称'})
                value=next(i for i,c in enumerate(cols) if c['text'] in {'结果','检测结果','检验结果'})
                if placed>=.75*len(row['units']) and cells[value] and sum(bool(c) for c in cells)>=3: aligned+=1
                # Multiple blocks in a column need semantic joining; retain the
                # complete uncertain row as ordinary text, never drop its cells.
                if valid and all(len(c)<=1 or cols[i]['text']=='序代号' for i,c in enumerate(cells)) and cells[name] and cells[value]: accepted.append(cells)
            # Lab headers explicitly authorize each independently aligned row.
            # Unreadable neighbouring rows remain ordinary text; their proportion
            # cannot invalidate a row whose cells are all uniquely placed.
            if len(accepted)<(1 if lab_header else 2) or (not lab_header and aligned*2<=considered): continue
            header_sources=[[c['block']] for c in cols]
            row_sources=[header_sources]+accepted
            members={u['unit_id'] for cells in row_sources for cell in cells for u in cell}
            if members&consumed: continue
            consumed.update(members)
            first=h['units'][0]
            projected={**first,'unit_type':'table','table_ref':{'raw_structure':{'rows':[
                [c['text'] for c in cols]]+[[' '.join(b.get('cell_text',b['full_text']) for b in cell) for cell in cells] for cells in accepted]}},
                'layout_rows':row_sources,'layout_header_sources':header_sources,
                'layout_review_rows':[i+1 for i,cells in enumerate(accepted) if
                    any(b.get('layout_uncertain') for cell in cells for b in cell)],
                'structure_defect':False}
            replaced[first['unit_id']]=projected; regions.append(projected)
        # A single explicit report on the page may have timestamps in its footer.
        # Keep these blocks as ordinary input too; they are contextual provenance,
        # not additional ownership of the reconstructed row.
        if len(regions)==1 and sum(bool(header_columns(r)) for r in rows)==1:
            regions[0]['layout_context']=[u for u in page_units if u['unit_id'] not in consumed and
                re.search(r'(?:报告(?:时间|日期|编号)|采样(?:时间|日期)|采集时间)[:：]',u['full_text'])]
    return [replaced[u['unit_id']] if u['unit_id'] in replaced else u for u in units
            if u['unit_id'] not in consumed or u['unit_id'] in replaced]


def join_text_fields(units, owners):
    """Join only native form continuations or the result column of a dated exam.

    Keep the exact ordered blocks. The fact gate expands every joined field back
    into those physical blocks and rechecks the complete concatenation.
    """
    pages={}
    for u in units:
        if u['unit_type']=='paragraph' and u.get('source',{}).get('method')=='text_layer' and box(u):
            doc=owners.get(u['unit_id'],{})
            pages.setdefault((u['page_no'],doc.get('document_id')),[]).append(u)
    replacements={}; consumed=set()
    def join(group, exam=False):
        if len(group)<2 or any(u['unit_id'] in consumed for u in group):return
        text='\n'.join(u['full_text'] for u in group)
        if len(text)>4000:return
        first=group[0]; projected={**first,'full_text':text,'joined_sources':group}
        if exam:
            from app.services.patient_record_fact_text_rules import DATE
            m=re.match(r'\s*('+DATE+r')\s+(超声|磁共振|CT|MRI|心电图)\s+([\s\S]+)',text)
            if not m:return
            fields={'time':m[1],'name':m[2]}
            parts=re.split(r'(?:超声提示|影像学诊断|检查结论|诊断意见)[:：]\s*',m[3],maxsplit=1)
            fields['findings']=parts[0].strip()
            if len(parts)==2:fields['conclusion']=parts[1].strip()
            projected['literal_exam']=fields
        replacements[first['unit_id']]=projected
        consumed.update(u['unit_id'] for u in group)
    for (_,docid),page in pages.items():
        # Explicit form labels stop the horizontal field; only unlabeled short
        # administrative region fragments may extend an address.
        from app.services.patient_record_fact_text_rules import LABEL, DATE
        if any('病案首页' in owners.get(u['unit_id'],{}).get('document_type','') for u in page):
            for row in lines(page):
                group=[]
                for u in row['units']:
                    if re.match(r'\s*(出生地|籍贯|户口地址)\s',u['full_text']):
                        join(group);group=[u]
                    elif group and not LABEL.search(u['full_text']) and re.fullmatch(r'[\u4e00-\u9fff\s]{1,40}',u['full_text']) and re.search(r'[省市县区]\s*$',u['full_text']):
                        group.append(u)
                    else:join(group);group=[]
                join(group)
        # Dated three-column exam lists: continue only within the result column,
        # bounded by the next date or a section heading.
        if not any(re.search(r'检查日期\s+项\s*目\s+结\s*果',u['full_text']) for u in page):continue
        ordered=sorted(page,key=lambda u:(box(u)[1],box(u)[0]));group=[]; right=None
        for u in ordered:
            text=u['full_text'];b=box(u)
            if re.match(r'\s*'+DATE,text):
                join(group,True);group=[u];right=None;continue
            if group:
                prev=box(group[-1]);height=prev[3]-prev[1]
                if b[1]-prev[3]>2.5*height or re.match(r'\s*(初步诊断|入院诊断|出院诊断|第\s*\d+\s*页)',text):
                    join(group,True);group=[];continue
                # A separate project block may follow a date-only block.
                if len(group)==1 and re.fullmatch(r'\s*'+DATE+r'\s*',group[0]['full_text']):
                    if not re.match(r'\s*(超声|磁共振|CT|MRI|心电图)\s',text):group=[];continue
                elif right is not None and abs(b[0]-right)>24:
                    join(group,True);group=[];continue
                group.append(u)
                if right is None and not re.match(r'\s*(超声|磁共振|CT|MRI|心电图)\s',text):right=b[0]
        join(group,True)
    return [replacements.get(u['unit_id'],u) for u in units if u['unit_id'] not in consumed or u['unit_id'] in replacements]


def joined_fragments(candidate, fragments, atom, field_positions=None):
    """Expand synthetic text evidence without authorizing arbitrary composites."""
    from app.services.patient_record_facts import ws
    members=atom.get('joined_sources')
    if not members:return fragments,{}
    text='\n'.join(b['full_text'] for b in members)
    if atom['text']!=text:raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    fields=candidate['fields']; ranges=[];pos=0
    for b in members:
        ranges.append((pos,pos+len(b['full_text']),b));pos+=len(b['full_text'])+1
    output=[]
    if field_positions is not None or (len(fragments)==1 and fragments[0]['unit_id']==atom['unit_id']):
        original=fragments[0]; spans=original['field_spans']; by_block={}
        if field_positions is not None: spans=candidate['fields']
        if ws(original['excerpt']) not in ws(text):raise ValueError('EXCERPT_NOT_SUBSTRING')
        positions=[i for i,c in enumerate(text) if not c.isspace()]; compact=ws(text)
        for key,span in spans.items():
            value=fields[key]
            if field_positions is not None:
                slot=field_positions.get(key)
                if not slot or text[slot['start']:slot['end']]!=value:raise ValueError('FIELD_NOT_IN_EXCERPT')
                start,end=slot['start'],slot['end']
            else:
                begin=compact.find(ws(value))
                if not ws(value) or begin<0 or ws(span)!=ws(value):raise ValueError('FIELD_NOT_IN_EXCERPT')
                start,end=positions[begin],positions[begin+len(ws(value))-1]+1
            for lo,hi,b in ranges:
                piece=text[max(start,lo):min(end,hi)] if start<hi and end>lo else ''
                if not ws(piece):continue
                source=by_block.setdefault(b['unit_id'],{**original,'unit_id':b['unit_id'],
                    'excerpt':b['full_text'],'field_spans':{}})
                source['field_spans'][key]=piece
        # Field dictionary order changes across the worker's canonical JSON
        # boundary. Physical source order must come from the original blocks.
        output=[by_block[b['unit_id']] for b in members if b['unit_id'] in by_block]
    else:output=fragments
    # Full field coverage, physical order and membership are required on both
    # initial validation and publication. Removing/reordering any piece fails.
    composite={}
    ids=[b['unit_id'] for b in members]
    for x in output:
        if x['atom_id']!=atom['atom_id'] or x['unit_id'] not in ids:raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    order=[ids.index(x['unit_id']) for x in output]
    if order!=sorted(set(order)):raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    for key in set(k for x in output for k in x['field_spans']):
        pieces=[x['field_spans'][key] for x in output if key in x['field_spans']]
        if ws(''.join(pieces))!=ws(fields[key]):raise ValueError('FIELD_NOT_IN_EXCERPT')
        # Parts must also be a contiguous substring of the ordered original
        # text; never skip an intervening word or attach a different report.
        if ws(fields[key]) not in ws(text):raise ValueError('FIELD_NOT_IN_EXCERPT')
        if len(pieces)>1:composite[key]=True
    return output,composite
