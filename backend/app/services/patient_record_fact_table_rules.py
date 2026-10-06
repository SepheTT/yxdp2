"""Literal table conventions; unknown columns remain semantic input."""
import re


def temperature_header(header):
    """Finite printed labels, never a fuzzy match or a bare English axis."""
    label = re.sub(r'\s+', '', header)
    match = re.fullmatch(
        r'(?:生命体征)?体温(?:T|\(T\)|（T）)?'
        r'(?:(℃|°C|℉|°F)|\((℃|°C|℉|°F)\)|（(℃|°C|℉|°F)）)?', label)
    if match is None:
        return None
    return next((unit for unit in match.groups() if unit), '')


def nursing_temperature_column(header, document_type):
    if document_type != '护理记录':
        return None
    # A second site/axis, even one we cannot map, defeats unique ownership.
    axes = [i for i, h in enumerate(header) if re.search(r'体温|口温|腋温|肛温', h)
            or re.fullmatch(r'T(?:[（(]?(?:℃|°C|℉|°F)[）)]?)?', re.sub(r'\s+', '', h))]
    times = [i for i, h in enumerate(header) if re.sub(r'\s+', '', h) in
             {'日期时间', '时间', '年月日时分'}]
    if len(axes) != 1 or len(times) != 1 or temperature_header(header[axes[0]]) is None:
        return None
    return axes[0]


def temperature_cell(value, header):
    """One raw number; a unit must be in this cell or this column's label."""
    match = re.fullmatch(r'\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(℃|°\s*C|℉|°\s*F)?\s*', value)
    if match is None:
        return None
    raw, unit = match.groups()
    printed = temperature_header(header)
    if unit and printed and re.sub(r'\s+', '', unit).replace('℃', '°C').replace('℉', '°F') != printed.replace('℃', '°C').replace('℉', '°F'):
        return None
    return {'value': raw, **({'unit': unit or printed} if unit or printed else {})}


def composite_homepage(header, document_type):
    labels=[re.sub(r'\s+', '', h) for h in header]
    return ('病案首页' in document_type and labels ==
            ['疾出院诊断编', '病入院码病情', '出院诊断', '疾病编码', '入院病情'])


def literal_mapping(header,document_type=""):
    labels=[re.sub(r'\s+','',h) for h in header]
    if composite_homepage(header, document_type):
        # First diagnosis/code heading was interleaved with the condition label.
        # Do not guess a disease code. A sole printed condition selector in
        # column 1 can be copied; compound values fall back to semantic input.
        return {'series':[
            {'dimension':'diagnosis','columns':{'name':0},'constants':{'category':'出院'}},
            {'dimension':'basic_info','columns':{'value':1},'constants':{'name':'入院病情'}},
            {'dimension':'diagnosis','columns':{'name':2,'code':3},'constants':{'category':'出院'}},
            {'dimension':'basic_info','columns':{'value':4},'constants':{'name':'入院病情'}}],
            'ignored_columns':[], 'semantic_columns':[]}
    # Known lab axes need no model mapping. Unknown columns stay semantic;
    # duplicated name/result axes are ambiguous and must use the normal gate.
    lab_labels={'name':{'项目','项目名称','检测项目','检验项目','中文名称'},
                'result':{'结果','检验结果','检测结果'},'unit':{'单位','测量单位'},
                'reference_range':{'参考范围','参考区间','参考值'},
                'abnormal_flag':{'提示','异常结果提示'}}
    found={k:[i for i,h in enumerate(labels) if h in names] for k,names in lab_labels.items()}
    if (re.search(r'检验|化验',document_type) and len(found['name'])==len(found['result'])==1
            and all(len(v)<=1 for v in found.values())):
        columns={k:v[0] for k,v in found.items() if v}; used=set(columns.values())
        ignored=[i for i,h in enumerate(labels) if h in {'序','序号','序代号','代号','检测方法'}]
        return {'series':[{'dimension':'lab_result','columns':columns,'constants':{}}],
                'ignored_columns':ignored,
                'semantic_columns':[i for i in range(len(header)) if i not in used|set(ignored)]}
    # A repeated parent diagnosis label can be joined to the column's child
    # label by build_work. Recognize only this exact composite structure.
    if '病案首页' in document_type:
        labels=[re.sub(r'^出院诊断(?=(?:出院诊断|疾病编码|入院病情)$)', '', h)
                if h != '出院诊断' else h for h in labels]
    # Repeated discharge-diagnosis groups: disease code and admission-condition
    # code are separate facts even when both literal values are "1".
    conditions=[i for i,h in enumerate(labels) if h=='入院病情']
    if conditions and all(i>=2 and labels[i-1]=='疾病编码' and labels[i-2]=='出院诊断' for i in conditions):
        series=[];used=set()
        for i in conditions:
            series += [{'dimension':'diagnosis','columns':{'name':i-2,'code':i-1},'constants':{'category':'出院'}},
                       {'dimension':'basic_info','columns':{'value':i},'constants':{'name':'入院病情'}}]
            used.update((i-2,i-1,i))
        ignored=[i for i,h in enumerate(labels) if i not in used and h=='出院诊断']
        return {'series':series,'ignored_columns':ignored,
                'semantic_columns':[i for i in range(len(header)) if i not in used|set(ignored)]}
    if '费用' in document_type and '项目名称' in labels and '数量' in labels and '金额（元）' in labels:
        mapping={'name':'项目名称','quantity':'数量','amount':'金额（元）','unit':'规格','code':'医疗编码'}
        columns={k:labels.index(v) for k,v in mapping.items() if labels.count(v)==1}
        used=set(columns.values())
        ignored=[i for i,h in enumerate(labels) if i not in used and h in {'自付比例','国标编码'}]
        return {'series':[{'dimension':'billing','columns':columns,'constants':{}}],
                'ignored_columns':ignored,'semantic_columns':[i for i in range(len(header)) if i not in used|set(ignored)]}
    order=[i for i,h in enumerate(labels) if h in {'医嘱','医嘱内容','起始医嘱内容'}]
    times=[i for i,h in enumerate(labels) if h in {'年月日时分','起始年月日时分','开始时间','起始时间'}]
    if 1<=len(order)<=2 and len(times)==1 and order==list(range(order[0],order[-1]+1)):
        columns={'name':order[0],'start_time':times[0]}
        if len(order)==2: columns['route']=order[1]
        stops=[i for i,h in enumerate(labels) if h in {'停止年月日时分','停止时间'}]
        if len(stops)==1: columns['stop_time']=stops[0]
        used=set(order+times+stops)
        ignored=[i for i,h in enumerate(labels) if i not in used and ('签名' in h or h=='执行时间')]
        order_type=next((v for v in ('长期','临时','出院带药') if v in document_type),None)
        return {'series':[{'dimension':'medication_order','columns':columns,
                           'constants':{'order_type':order_type} if order_type else {}}],
                'ignored_columns':ignored,'semantic_columns':[i for i in range(len(header)) if i not in used|set(ignored)]}
    times=[i for i,h in enumerate(labels) if h in {'日期时间','时间','年月日时分'}]
    patterns=r'(意识|体温|心率/脉搏|心率|脉搏|呼吸|血压|血氧饱和度|入量|出量)(°C|℃|次/分|mmHg|%|ml|mL)?'
    matches=[(i,re.fullmatch(patterns,h)) for i,h in enumerate(labels)]
    matches=[(i,m) for i,m in matches if m]
    temperature=nursing_temperature_column(header,document_type)
    if document_type=='护理记录':
        matches=[(i,m) for i,m in matches if m[1]!='体温']
    if len(times)!=1 or (len(matches)<2 and temperature is None): return None
    series=[]; used=set(times)
    if temperature is not None:
        constants={'name':'体温'}
        unit=temperature_header(header[temperature])
        if unit: constants['unit']=unit
        series.append({'dimension':'vital_sign','columns':{'value':temperature,'time':times[0]},'constants':constants})
        used.add(temperature)
    for i,m in matches:
        name,unit=m.groups()
        # Intake/output must identify a volume column, never the fluid name.
        if name in {'入量','出量'} and not unit: continue
        constants={'name':name}
        if unit: constants['unit']=unit
        series.append({'dimension':'vital_sign','columns':{'value':i,'time':times[0]},'constants':constants})
        used.add(i)
    for i,h in enumerate(labels):
        oxygen=re.fullmatch(r'氧疗[（(](L/min)[）)](鼻导管|面罩)',h)
        if oxygen:
            series.append({'dimension':'vital_sign','columns':{'value':i,'time':times[0]},
                           'constants':{'name':oxygen[2],'unit':oxygen[1]}})
            used.add(i)
    ignored=[i for i,h in enumerate(labels) if i not in used and ('签名' in h or not h or h in {'入量名称','出量名称','出量颜色性状'})]
    return {'series':series,'ignored_columns':ignored,
            'semantic_columns':[i for i in range(len(header)) if i not in used|set(ignored)]}


def body_grid(rows,header_end,width):
    """Reserve HTML rowspans without copying a value to another measurement."""
    occupied={}; output={}
    for r in range(header_end+1,len(rows)):
        expanded=[{'text':'','col_span':1,'row_span':1} for _ in range(width)]
        col=0; valid=True
        for cell in rows[r]:
            while occupied.get(col,-1)>=r: col+=1
            span=cell.get('col_span',1); depth=cell.get('row_span',1)
            if col+span>width: valid=False; break
            expanded[col]={**cell,'col_span':1}
            if span>1: expanded[col]['unrecognized']=True
            for c in range(col,col+span):
                if depth>1: occupied[c]=r+depth-1
            col+=span
        if valid and all(occupied.get(c,-1)>=r for c in range(col,width)):
            output[r]=expanded
    return output


def mark_continuations(atoms,header,terminology_snapshot=None):
    mapping=literal_mapping(header)
    if not mapping or len(mapping['series'])!=1 or mapping['series'][0]['dimension']!='medication_order': return
    columns=mapping['series'][0]['columns']
    names=[columns['name']]+([columns['route']] if 'route' in columns else [])
    time=columns['start_time']
    stop=columns.get('stop_time'); previous=None
    for atom in atoms:
        cells=atom['cells']
        if not atom.get('rule_aligned') or atom.get('header_no_fact'):
            previous=None; continue
        text=' '.join(cells[i] for i in names if cells[i])
        # No new timestamp or name: only a combination mark / administration
        # suffix, optionally a previously empty stop column, continues a row.
        suffix=re.fullmatch(r'[┐┘┌└│¬|↓]*\s*(?:(?:qd|bid|tid|qid|qod|qn|prn|st|q\d+h)\s*)?'
                            r'(?:(?:iv\s*drip|iv|im|po|ih|sc|静滴|口服)\s*)?',text,re.I)
        if terminology_snapshot is not None:
            from app.services.patient_record_terminology import patterns
            route,frequency=patterns(terminology_snapshot)
            suffix=re.fullmatch(r'[┐┘┌└│¬|↓]*\s*(?:'+frequency+r'\s*)?(?:'+route+r'\s*)?',text,re.I)
        allowed=set(names)|({stop} if stop is not None else set())
        if (previous and not cells[time] and text and suffix and
                not any(v for i,v in enumerate(cells) if i not in allowed) and
                not previous.get('continuation_ids') and
                all(not cells[i] or not previous['cells'][i] for i in allowed-set(names))):
            atom['continuation_of']=previous['atom_id']
            previous['continuation_ids']=[atom['atom_id']]
            previous=None
        else:
            previous=atom if cells[time] and any(cells[i] for i in names) else None
