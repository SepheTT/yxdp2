"""Atomic children of already accepted aggregates; never infer missing model facts.

No clinical item dictionary: names and temporal column labels come from the
source. Qualitative predicates are a closed literal grammar, not normalization.
"""
import re


def compact(text):
    return re.sub(r'\s+', '', text)


def matrix_bindings(atom, name):
    """A row label followed by distinct temporal count columns, possibly repeated.

    Other columns may be blank (e.g. intra-event additions). Every populated
    value must be an integer with a unique temporal heading; no zero filling.
    """
    cells=atom.get('cells',[]);headers=atom.get('header_columns',[])
    if atom.get('row_no') is None or len(cells)!=len(headers) or not cells:
        return []
    positions=[i for i,value in enumerate(cells) if compact(value)==compact(name)]
    if len(positions)!=1:return []
    start=positions[0]
    # Repeated row-label header bounds side-by-side matrices. A single matrix
    # is valid too; unrelated text/numbers make the entire group ineligible.
    end=next((i for i in range(start+1,len(headers)) if compact(headers[i])==compact(headers[start])),len(headers))
    bindings=[];seen=set()
    for col in range(start+1,end):
        value=cells[col].strip();heading=compact(headers[col])
        if not value:continue
        if (not re.fullmatch(r'\d+',value) or not re.fullmatch(r'[^\d:：]{1,18}(?:前|后)',heading)
                or heading in seen):return []
        seen.add(heading);bindings.append((start,col,heading,value))
    return bindings if len(bindings)>=2 else []


def validate_matrix(candidate, atom):
    """Additional strict binding for generated labels, including publication replay.

    `phase` is provenance into the header, not a measured field or inferred date.
    Equal numeric values in different phases cannot substitute for each other.
    """
    columns=candidate.get('field_columns',{})
    if not isinstance(columns,dict) or 'phase' not in columns:return
    try:
        if candidate['dimension']!='basic_info':raise ValueError
        start,=columns['name'];col,=columns['value'];phase,=columns['phase']
        if type(start) is not int or type(col) is not int or type(phase) is not int or start<0 or col!=phase:raise ValueError
        name=atom['cells'][start]
        expected=next((h,v) for i,j,h,v in matrix_bindings(atom,name) if i==start and j==col)
        heading,value=expected
        if candidate['fields']!={'name':compact(name)+'（'+heading+'）','value':value}:raise ValueError
    except (KeyError,IndexError,TypeError,ValueError,StopIteration) as exc:
        raise ValueError('SOURCE_MEMBERSHIP_INVALID') from exc


def _shared_fields(parent,atom):
    fields=parent['fields'];name=compact(fields['name']);raw=atom['text'];text=compact(raw)
    # Ignore physical whitespace only, just as the existing source validator
    # does. Keep an index back to every original character for exact citations.
    positions=[i for i,c in enumerate(raw) if not c.isspace()]
    parts=name.split('、')
    if len(parts)<2 or any(not p or len(p)>60 for p in parts) or len(set(parts))!=len(parts):return []
    hits=list(re.finditer(re.escape(name),text))
    if len(hits)!=1:return []
    hit=hits[0]
    left=max(text.rfind(mark,0,hit.start()) for mark in ('。','；',';'))+1
    if re.search(r'不|未|无|否|疑|可能|考虑|待|拟|计划|建议|部分|分别',text[left:hit.start()]):return []
    match=re.match(r'[:：]?均(正常|阴性|阳性|未见异常)(?=[。；;，,（(]|$)',text[hit.end():])
    if not match:return []
    # Do not distribute a proposition that explicitly has exceptions.
    tail=re.split(r'[。；;]',text[hit.end()+match.end():],maxsplit=1)[0]
    if re.search(r'但|除|部分|疑|可能|待|未复查',tail):return []
    result=match[1]
    if compact(fields['result']) not in {result,'均'+result}:return []
    metadata={k:v for k,v in fields.items() if k in {'report_id','report_time','sampling_time'}}
    def span(start,end):return positions[start],positions[end-1]+1
    result_span=span(hit.end()+match.start(1),hit.end()+match.end(1))
    output=[];offset=hit.start()
    for part in parts:
        output.append(({**metadata,'name':part,'result':result},
                       {'name':span(offset,offset+len(part)),'result':result_span}))
        offset+=len(part)+1
    return output


def _lab_fragments(parent,atom,fields,spans):
    # Only expand inside the parent's own physical paragraph/window. Metadata
    # uses the already validated parent spans, never a nearby matching date.
    if any(s['atom_id']!=atom['atom_id'] for s in parent['sources']):return []
    members=atom.get('joined_sources') or [{'unit_id':atom['unit_id'],'full_text':atom['text']}]
    metadata={s['unit_id']:{k:v for k,v in s['field_spans'].items() if k in fields and k not in {'name','result'}} for s in parent['sources']}
    fragments=[];lo=0
    for block in members:
        text=block['full_text'];hi=lo+len(text);values=dict(metadata.get(block['unit_id'],{}))
        for key,(start,end) in spans.items():
            if start<hi and end>lo:
                piece=atom['text'][max(start,lo):min(end,hi)]
                if compact(piece):values[key]=piece
        if values:
            fragments.append({**{k:atom[k] for k in ('atom_id','page_no','row_no')},
                              'unit_id':block['unit_id'],'excerpt':text,'field_spans':values})
        lo=hi+1
    return fragments


def candidates(parent,atom):
    if parent['dimension']=='basic_info':
        bindings=matrix_bindings(atom,parent['fields']['name'])
        if not bindings:return []
        if compact(parent['fields']['value'])!=''.join(v for _,_,_,v in bindings):return []
        return [{**{k:atom[k] for k in ('atom_id','unit_id','page_no','row_no')},
                 'dimension':'basic_info','fields':{'name':compact(parent['fields']['name'])+'（'+heading+'）','value':value},
                 'excerpt':atom.get('source_text',atom['text']),'field_spans':{'value':value},
                 'field_columns':{'name':[start],'value':[col],'phase':[col]},
                 # The compound name is a display label made from two literal
                 # cells, not a verbatim contiguous measurement. Keep review.
                 'uncertain':True,'combination_unclear':parent.get('combination_unclear',False)}
                for start,col,heading,value in bindings]
    if parent['dimension']!='lab_result' or atom.get('row_no') is not None:return []
    output=[]
    for fields,spans in _shared_fields(parent,atom):
        fragments=_lab_fragments(parent,atom,fields,spans)
        if not fragments:continue
        output.append({**fragments[0],'dimension':'lab_result','fields':fields,
                       'additional_sources':fragments[1:],'uncertain':parent['quality']=='needs_review',
                       'combination_unclear':parent.get('combination_unclear',False)})
    return output


def expand(facts,lookup):
    """Run only after model coverage and evidence gates accepted the parent.

    The parent is untouched. Each child must pass the same source validator and
    countability policy; a failed child cannot degrade its already valid parent.
    """
    from app.services.patient_record_facts import validate_fact,not_counted
    output=list(facts);seen={f['fact_id'] for f in facts}
    for parent in facts:
        atom=lookup[parent['atom_id']]
        for candidate in candidates(parent,atom):
            try:child=validate_fact(candidate,atom,lookup)
            except ValueError:continue
            if not_counted(child,atom) or child['fact_id'] in seen:continue
            if parent['quality']=='needs_review':child['quality']='needs_review'
            output.append(child);seen.add(child['fact_id'])
    return output
