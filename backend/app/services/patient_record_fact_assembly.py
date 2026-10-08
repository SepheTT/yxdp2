"""Reversible physical-line assembly, independent of model coverage claims.

Keep the model's input/refs stable. Every recovered value still passes the same
fact gate, including publication; whitespace is the only removable character.
"""
import re
from app.services.patient_record_fact_layout import box, lines, header_columns, place_block

SECTION = re.compile(r'^\s*(?:[一二三四五六七八九十]+[、.]\s*)?(?:初步诊断|入院诊断|出院诊断|诊断依据|鉴别诊断|诊疗计划|治疗计划|医师|签名)')
EXAM = r'(?:[\u4e00-\u9fff、]{0,12})?(?:超声|磁共振|MRI|CT|B超|心电图|脑电图|病理(?:会诊)?(?:报告单)?)'


def native(a):
    return a.get('method') == 'text_layer' and a.get('row_no') is None and box(a) and not a.get('joined_sources')


def adjacent(left, right):
    if (left.get('locator') or right.get('locator')) and (left.get('locator',{}).get('detail_id')!=right.get('locator',{}).get('detail_id')):
        return False
    if not native(left) or not native(right):
        return False
    if (left['document_id'], left['page_no']) != (right['document_id'], right['page_no']):
        return False
    a, b = box(left), box(right)
    # One physical baseline only: a missing/intervening line cannot be skipped.
    if not (-2 <= b[1]-a[3] <= .9*min(a[3]-a[1], b[3]-b[1])):
        return False
    # A wrapped wide line may continue at the result-column indent. A short
    # cell cannot absorb a neighbouring column or unrelated paragraph.
    if b[0] < a[0]-30 or b[0] > a[2]-20:
        return False
    if (SECTION.search(right['text']) or re.match(r'\s*'+EXAM+r'[:：]',right['text'])
            or re.search(r'(?:检验|检查)报告单',re.sub(r'\s+','',right['text']))):
        return False
    from app.services.patient_record_facts import report_values
    ids = [report_values(x['text']).get('report_id') for x in (left, right)]
    if ids[1] and ids[1] != ids[0]:
        return False
    from app.services.patient_record_fact_text_rules import DATE
    # A new dated item/report starts a new body; a date split inside a line is
    # still bindable when it does not introduce a separate item.
    if re.search(DATE+r'\s*'+EXAM, right['text']) or re.match(r'\s*'+DATE, right['text']):
        return False
    return True


def chains(atoms):
    groups = {}
    for a in atoms:
        if native(a):
            groups.setdefault((a['document_id'], a['page_no']), []).append(a)
    result = []
    for values in groups.values():
        group = []
        for a in sorted(values, key=lambda x:(box(x)[1], box(x)[0], x['atom_id'])):
            if group and (not adjacent(group[-1], a) or sum(len(x['text']) for x in group)+len(a['text']) > 4000):
                result.append(group); group = []
            group.append(a)
        if group: result.append(group)
    return result


def pieces(value, sources):
    """Locate a unique contiguous value in an ordered physical chain."""
    from app.services.patient_record_facts import ws
    if len(sources) < 2 or not all(adjacent(a,b) for a,b in zip(sources,sources[1:])):
        return {}
    compact = ''.join(ws(a['text']) for a in sources); needle = ws(value)
    if not needle or compact.count(needle) != 1:
        return {}
    start = compact.index(needle); end = start+len(needle); pos = 0; result = {}
    for a in sources:
        positions = [i for i,c in enumerate(a['text']) if not c.isspace()]
        lo, hi = max(start,pos)-pos, min(end,pos+len(positions))-pos
        if lo < hi:
            result[a['atom_id']] = a['text'][positions[lo]:positions[hi-1]+1]
        pos += len(positions)
    return result


def binding_text(a, key):
    if a.get('row_no') is None:
        return a.get('source_text', a['text'])
    text = a['text']
    if key in {'name','unit'}: text += '\n'+a.get('header_text','')
    if key in {'report_id','report_time','sampling_time'}:
        text += '\n'+a.get('report_fields',{}).get(key,'')
    return text


def validate_composites(fields, fragments, lookup):
    """Recheck physical order and complete spans, including persisted candidates."""
    from app.services.patient_record_facts import ws
    composite = {}
    for key,value in fields.items():
        used = [x for x in fragments if key in x['field_spans']]
        if len(used) < 2: continue
        if any(lookup[x['atom_id']].get('joined_sources') for x in used): continue
        sources = [lookup[x['atom_id']] for x in used]
        expected = pieces(value,sources)
        if (len(expected) != len(used) or any(ws(expected.get(x['atom_id'],'')) != ws(x['field_spans'][key]) for x in used)):
            raise ValueError('FIELD_NOT_IN_EXCERPT')
        # Even a short intervening line is evidence, not removable whitespace.
        for a,b in zip(sources,sources[1:]):
            if any(native(other) and other['page_no']==a['page_no'] and other['document_id']==a['document_id']
                   and box(a)[1] < box(other)[1] < box(b)[1] for other in lookup.values()):
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        composite[key] = True
    return composite


def repair_references(data, refs):
    """An unused no_fact heading is context; an actual conflicting value is not."""
    from app.services.patient_record_facts import ws, CLASSIFICATIONS
    for item in data['facts']:
        cited = [item['ref']] + [s['ref'] for s in item['additional_sources']]
        if not all(ref in refs for ref in cited): continue
        from app.services.patient_record_facts import report_values
        atoms=[refs[r] for r in cited]
        if any(a.get('locator') for a in atoms) and len({a.get('locator',{}).get('detail_id') for a in atoms})!=1: continue
        if len({(a['document_id'],a['page_no']) for a in atoms})!=1: continue
        identities={a.get('report_fields',{}).get('report_id') or report_values(a['text']).get('report_id') for a in atoms}-{None}
        if len(identities)>1: continue
        table_groups={(a.get('table_id'),a.get('report_group')) for a in atoms if a.get('table_id')}
        if len(table_groups)>1: continue
        classified = CLASSIFICATIONS.get(item['dimension'], ('',))[0]
        values = {k:v for k,v in item['fields'].items() if v and k != classified}
        complete = [ref for ref in dict.fromkeys(cited) if values and
                    all(ws(v) in ws(binding_text(refs[ref],k)) for k,v in values.items())]
        if len(complete)==1 and item['ref'] in data['no_fact'] and complete[0] != item['ref']:
            old = item['ref']; item['ref'] = complete[0]
            item['additional_sources'] = [{'ref':r} for r in dict.fromkeys(cited) if r != item['ref'] and r != old]


def repair_splits(data, refs, dimensions):
    """Recover only explicit fields broken across physical lines/columns.

    Model failed/ambiguous/missing/contradictory refs remain rejected. Rules may
    replace an answered no_fact with a literal assembled item, never a conflict.
    """
    from app.services.patient_record_facts import ws, PLACEHOLDER_KEYS, is_placeholder
    from app.services.patient_record_fact_items import enumerate_items, NUMBER, LAB_NAME, LAB_UNIT
    from app.services.patient_record_fact_text_rules import DATE
    # A label-only/empty-core candidate is not a competing fact assertion.
    meaningful=[x for x in data['facts'] if not all(is_placeholder(x['fields'].get(k),x['dimension'])
                for k in PLACEHOLDER_KEYS.get(x['dimension'],('name',)))]
    original = {r for x in meaningful for r in [x['ref']]+[s['ref'] for s in x['additional_sources']]}
    all_refs={r for x in data['facts'] for r in [x['ref']]+[s['ref'] for s in x['additional_sources']]}
    forbidden = set(data['failed']+data['needs_review']) | (original & set(data['no_fact']))
    answered = all_refs | set(data['no_fact'])
    reverse = {a['atom_id']:ref for ref,a in refs.items()}

    def add(dimension, fields, sources, replace=None, axes=None):
        if dimensions and dimension not in dimensions: return
        cited = [reverse[a['atom_id']] for a in sources]
        if any(r in forbidden or r not in answered for r in cited): return
        if replace is None and any(x['dimension']==dimension and ws(x['fields'].get('name',''))==ws(fields['name'])
                and x['ref'] in cited and all(ws(x['fields'].get(k,''))==ws(v) for k,v in fields.items()) for x in data['facts']):
            return
        candidate = {'ref':cited[0], 'dimension':dimension, 'fields':fields,
                     'additional_sources':[{'ref':r} for r in cited[1:]], 'uncertain':True,'combination_unclear':False}
        if axes: candidate['_field_columns']=axes
        if replace is not None: data['facts'].remove(replace)
        data['facts'].append(candidate)
        for r in cited:
            if r in data['no_fact']: data['no_fact'].remove(r)

    if not dimensions or 'lab_result' in dimensions:
        for row in column_items(refs.values()):
            existing=[x for x in data['facts'] if x['dimension']=='lab_result' and
                      ws(x['fields'].get('name',''))==ws(row['fields']['name']) and
                      x['ref'] in [reverse[a['atom_id']] for a in row['sources']]]
            if len(existing)==1 and not any(r in forbidden for r in [existing[0]['ref']]+[s['ref'] for s in existing[0]['additional_sources']]):
                old=existing[0]; ids={a['atom_id'] for a in row['sources']}
                sources=row['sources']+[refs[s['ref']] for s in old['additional_sources'] if s['ref'] in refs and refs[s['ref']]['atom_id'] not in ids]
                add('lab_result',{**old['fields'],**row['fields']},sources,replace=old,axes=row['axes'])
            else:
                add('lab_result',row['fields'],row['sources'],axes=row['axes'])

    for group in chains(refs.values()):
        if len(group)<2: continue
        text = '\n'.join(a['text'] for a in group); compact = ws(text)
        synthetic = {**group[0], 'text':compact, 'narrative_window':True}
        items = [x for x in enumerate_items(synthetic, dimensions) if x['dimension']=='lab_result']
        if re.search(r'检验|血常规|血生化|免疫组化|肝功|肾功|抗体',text+group[0]['document_type']):
            pattern = re.compile(r'(?<![A-Za-z\u4e00-\u9fff0-9])('+LAB_NAME+r'(?:[（(][A-Za-z0-9%#]+[）)])?)[:：]('+NUMBER+r')('+LAB_UNIT+r')?')
            items += [{'dimension':'lab_result','fields':{'name':m[1],'result':m[2],**({'unit':m[3]} if m[3] else {})}} for m in pattern.finditer(compact)]
        for item in items:
            bindings = [pieces(v,group) for v in item['fields'].values()]
            ids = {aid for binding in bindings for aid in binding}
            # This round repairs splits, not the unrelated single-block inventory.
            if any(len(binding)>1 for binding in bindings) and all(bindings):
                indexes=[i for i,a in enumerate(group) if a['atom_id'] in ids]
                add(item['dimension'],item['fields'],group[min(indexes):max(indexes)+1])
        for item in list(data['facts']):
            if item['dimension']!='procedure' or item['ref'] not in [reverse[a['atom_id']] for a in group]: continue
            name=item['fields'].get('name','')
            matches=[m for m in re.finditer(r'行[“\"]([^”\"。；;]+)[”\"]',compact)
                     if name and ws(m[1]).startswith(ws(name)) and len(pieces(m[1],group))>1]
            if len(matches)==1:
                add('procedure',{**item['fields'],'name':matches[0][1]},group,replace=item)
        # Rebuild a model report's complete body only under its literal dated
        # name; a second report/date or section terminates the body.
        for item in list(data['facts']):
            if item['dimension']!='exam_report' or item['ref'] not in [reverse[a['atom_id']] for a in group]: continue
            name = item['fields'].get('name','')
            anchors = list(re.finditer('('+DATE+r')\s*'+re.escape(name)+r'\s*[:：]?\s*',text)) if name else []
            if len(anchors)!=1: continue
            anchor=anchors[0]; tail=text[anchor.end():]
            stop=re.search(DATE+r'|辅助检查符合本诊断|\n\s*(?:[一二三四五六七八九十]+[、.]|医师|签名|\d+[.、].*?依据[:：])',tail)
            body=tail[:stop.start() if stop else len(tail)].strip()
            old=item['fields'].get('findings') or item['fields'].get('conclusion')
            if old and ws(old) not in ws(body): continue
            if not body: continue
            fields={**item['fields'],'time':anchor[1]}
            parts=re.split(r'(?:超声提示|影像学诊断|检查结论|诊断意见)[:：]\s*',body,maxsplit=1)
            if len(parts)==2:
                fields['findings']=parts[0].strip(); fields['conclusion']=parts[1].strip()
            elif item['fields'].get('findings'):
                fields['findings']=body
            else:
                fields['conclusion']=body
            if any(v and len(pieces(v,group))>1 for v in fields.values()):
                add('exam_report',fields,group,replace=item)
    return data


def column_items(atoms):
    """Literal electronic lab axes; ambiguity leaves the entire row untouched."""
    groups={}; result=[]
    for a in atoms:
        if native(a):
            groups.setdefault((a['document_id'],a['page_no']),[]).append({**a,'full_text':a['text']})
    labels={'name':{'项目','项目名称','检测项目','中文名称'},
            'result':{'结果','检验结果','检测结果'},'unit':{'单位','测量单位'},
            'reference_range':{'参考区间','参考范围','参考值'}}
    for page in groups.values():
        rows=lines(page)
        for i,head in enumerate(rows):
            cols=header_columns(head)
            positions={k:[j for j,c in enumerate(cols) if c['text'] in names] for k,names in labels.items()}
            if any(len(positions[k])!=1 for k in ('name','result')): continue
            previous=head
            for row in rows[i+1:]:
                from app.services.patient_record_facts import report_values
                if any(report_values(u['text']) or re.search(r'(?:检验|检查)报告单',re.sub(r'\s+','',u['text'])) for u in row['units']): break
                height=min(box(u)[3]-box(u)[1] for u in previous['units'])
                if row['top']-previous['bottom']>2*height or header_columns(row): break
                previous=row; cells=[[] for _ in cols]; valid=True
                for u in row['units']:
                    assignments=place_block(u,cols)
                    if assignments is None: valid=False; break
                    for j,b in assignments: cells[j].append(b)
                if not valid: continue
                fields={}; bindings={}; axes={}
                for key,indices in positions.items():
                    if len(indices)!=1: continue
                    j=indices[0]; blocks=cells[j]
                    if not blocks: continue
                    if any(box(a)[2]>box(b)[0] for a,b in zip(blocks,blocks[1:])):
                        valid=False; break
                    value=' '.join(b.get('cell_text',b['text']) for b in blocks).strip()
                    if key=='reference_range':
                        value=re.sub(r'^[↑↓]\s*','',value)
                    fields[key]=value; bindings[key]=blocks; axes[key]=[j]
                if not valid or not fields.get('name') or not fields.get('result'): continue
                # Results may be qualitative, but must occupy the result axis.
                if not re.fullmatch(r'[<>≤≥]?[+-]?\d+(?:\.\d+)?(?:\s*[（(](?:非)?反应(?:性)?[）)])?|阴性|阳性|正常|[+-]+',fields['result']): continue
                members={b['atom_id'] for blocks in bindings.values() for b in blocks}
                sources=[u for u in row['units'] if u['atom_id'] in members]
                if not sources: continue
                result.append({'fields':fields,'sources':sources,'bindings':bindings,'axes':axes})
    return result


def validate_axes(candidate, lookup):
    """The stored mapping must reconstruct from the same physical header/row."""
    if not candidate.get('field_columns') or not native(lookup[candidate['atom_id']]): return {}
    from app.services.patient_record_facts import ws
    rows=[r for r in column_items(lookup.values()) if any(a['atom_id']==candidate['atom_id'] for a in r['sources'])]
    rows=[r for r in rows if {'name','result'}<=set(candidate['field_columns'])
          and set(candidate['field_columns'])<=set(r['axes'])
          and all(candidate['field_columns'].get(k)==r['axes'].get(k)
                               and ws(v)==ws(r['fields'].get(k,'')) for k,v in candidate['fields'].items() if k in candidate['field_columns'])]
    if len(rows)!=1: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    row=rows[0]; fragments=[candidate]+candidate.get('additional_sources',[]); composite={}
    for key,blocks in row['bindings'].items():
        spans=[x for x in fragments if key in x['field_spans']]
        allowed={b['atom_id']:ws(b.get('cell_text',b['text'])) for b in blocks}
        if any(x['atom_id'] not in allowed or ws(x['field_spans'][key]) not in allowed[x['atom_id']] for x in spans):
            raise ValueError('FIELD_NOT_IN_EXCERPT')
        if ws(''.join(x['field_spans'][key] for x in spans))!=ws(candidate['fields'][key]):
            raise ValueError('FIELD_NOT_IN_EXCERPT')
        if len(spans)>1: composite[key]=True
    return composite


def source_groups(refs):
    """Expose complete source views while preserving every original physical ref."""
    reverse={a['atom_id']:ref for ref,a in refs.items()}
    output=[]
    for group in chains(refs.values()):
        if len(group)>1:
            output.append({'kind':'consecutive_lines','refs':[reverse[a['atom_id']] for a in group],
                           'text':'\n'.join(a['text'] for a in group)})
    for row in column_items(refs.values()):
        output.append({'kind':'lab_axes','fields':row['fields'],'field_columns':row['axes'],
                       'field_refs':{k:[reverse[b['atom_id']] for b in blocks] for k,blocks in row['bindings'].items()}})
    return output


def protect_split_assertion(candidate, lookup):
    """A wrapped name cannot detach its literal plan/negation prefix."""
    import copy
    from app.services.patient_record_facts import ws
    from app.services.patient_record_fact_assertions import MARKERS, DIRECT
    if candidate.get('dimension') not in {'diagnosis','procedure','medication_order'}: return candidate
    fields=candidate.get('fields');name=fields.get('name') if isinstance(fields,dict) else None
    if not isinstance(name,str) or not name: return candidate
    additional=candidate.get('additional_sources',[])
    if not isinstance(additional,list) or any(not isinstance(x,dict) for x in additional): return candidate
    fragments=[candidate]+additional
    if any(not isinstance(x.get('field_spans'),dict) for x in fragments): return candidate
    if any(x.get('atom_id') not in lookup for x in fragments): return candidate
    sources=[lookup[x['atom_id']] for x in fragments]
    binding=pieces(name,sources)
    if len(binding)<2: return candidate
    text=''.join(ws(a['text']) for a in sources);begin=text.index(ws(name))
    prefix=text[max(text.rfind(mark,0,begin) for mark in ('。','；',';','，',','))+1:begin]
    markers=[m.group() for m in MARKERS.finditer(prefix) if DIRECT.fullmatch(prefix[m.end():])]
    if len(markers)!=1: return candidate
    literal=markers[0];bound=pieces(literal,sources)
    if len(bound)!=1: return candidate
    owner=next(a for a in sources if a['atom_id'] in bound)
    c=copy.deepcopy(candidate);c['fields']['assertion']=literal;c['uncertain']=True
    for x in [c]+c.get('additional_sources',[]): x['field_spans'].pop('assertion',None)
    target=next(x for x in [c]+c.get('additional_sources',[]) if x['atom_id']==owner['atom_id'])
    target['excerpt']=owner['text'];target['field_spans']['assertion']=bound[owner['atom_id']]
    return c
