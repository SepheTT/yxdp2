"""Bounded whole-record extraction, row ownership and deterministic provenance gates."""
from __future__ import annotations
from app.llm.provider_quota import find_quota_error
import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pydantic import ValidationError
from app.services.patient_record_fact_schema import SCHEMAS, FactCandidate, Extraction, TableMap, TableMapResponse
from app.services.patient_record_models import validate_meta, FACT_MAP_TASK, FACT_EXTRACT_TASK, FACT_GROUPS
from app.services.patient_record_search import _Cells

RULESET = 'patient_record_facts/34'
TEXT_CHARS, ROW_WINDOW = 4000, 40
TERMINAL = {'extracted','no_fact','needs_review','failed'}
REASONS = {
    'HIS_FIELDS_NEED_REVIEW':'院内字段缺失、冲突或无法在原文定位，请核对原始明细',
    'NARRATIVE_DEFERRED':'当前版本仅可查阅，未授权叙述模型抽取',
    'ITEM_OMITTED':'来源清单中的项目未返回有效事实，请逐项核对',
    'REPLAY_MISSING':'该单元缺少模型录制，未重放',
    'NOT_COUNTED_BY_RULE':'按事实粒度规则不计入',
    'REPEATED_PAGE_HEADER':'相同页面装饰已在首次出现时整理',
    'SOURCE_MEMBERSHIP_INVALID':'来源单元、页号或行号不匹配，或合并来源之间夹有其他原文行，请核对原页',
    'EXCERPT_NOT_SUBSTRING':'摘录与来源原文不一致',
    'FIELD_NOT_IN_EXCERPT':'字段原值不在摘录中',
    'NORMALIZATION_INVALID':'标准化值不能从原值推出',
    'FACT_SCHEMA_INVALID':'事实字段不符合约定',
    'LAB_ITEMS_MERGED':'多个检验项目被合为一条事实',
    'COVERAGE_MISSING':'模型未明确说明该段是否包含事实',
    'COVERAGE_INVALID':'处理清单重复或与输入不一致',
    'TABLE_MAPPING_INVALID':'表头字段对应无效',
    'TABLE_ROW_UNMAPPED':'该行无法按表头可靠对应',
    'MODEL_MOCK_REJECTED':'模型返回了模拟结果',
    'MODEL_FALLBACK_REJECTED':'模型返回了回退结果',
    'PATIENT_RECORD_MODEL_MISMATCH':'模型不是指定的病历模型',
    'MODEL_NOT_AUTHORIZED':'未授权模型处理',
    'FACT_STEP_FAILED':'该工作项未能完成整理',
    'MODEL_DECLARED_UNREADABLE':'原文难以辨认，请查看原页',
    'WRONG_DIMENSION':'事实维度与本组或文书类型不符，请核对原页',
    'MODEL_OUTPUT_TRUNCATED':'模型输出达到长度上限或结构化参数不完整',
    'MODEL_OUTPUT_MALFORMED':'模型返回的结构格式错误',
    'FACT_WORKER_INTERRUPTED':'整理进程中断',
    'HIS_SUPPLEMENT_ENVIRONMENT_FAILED':'文书补充遇到配置或传输故障，保留当前事实并有限重试',
    'HIS_SUPPLEMENT_RETRY_EXHAUSTED':'文书补充配置或传输故障已达重试上限，请检查运行配置或网络',
    'HIS_SUPPLEMENT_BUDGET_EXHAUSTED':'文书补充已达累计调用或处理时间上限',
    'PAGE_PARSE_FAILED':'来源页未能完成识别',
    'SOURCE_UNREADABLE':'来源区域没有可用文字',
    'FORBIDDEN_MODEL_CONFIGURATION':'模型配置命中禁用规则',
    'PATIENT_RECORD_QWEN_NOT_REGISTERED':'病历模型尚未配置',
    'PATIENT_RECORD_QWEN_AMBIGUOUS':'病历模型路由不明确',
}

# Configuration problems stop the whole generation: publishing would only replace
# the previous batch with gaps. Everything else is retried per work item first.
CONFIG_ERRORS = {'MODEL_MOCK_REJECTED','MODEL_NOT_AUTHORIZED','PATIENT_RECORD_MODEL_MISMATCH',
                 'FORBIDDEN_MODEL_CONFIGURATION','PATIENT_RECORD_QWEN_NOT_REGISTERED','PATIENT_RECORD_QWEN_AMBIGUOUS'}

def encode(value): return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value): return hashlib.sha256(encode(value).encode()).hexdigest()
def ws(value): return re.sub(r'\s+','',value)

def shortest_excerpt(text, values):
    """Shortest original-character interval covering all whitespace-normalized values.

    Consider every occurrence, including overlapping ones. For each possible left
    boundary the earliest occurrence of each value has the smallest right edge.
    Ties choose the first interval in the source. Never synthesize source text.
    """
    from bisect import bisect_left
    positions=[i for i,c in enumerate(text) if not c.isspace()]
    normalized=''.join(text[i] for i in positions)
    values=sorted({ws(v) for v in values if ws(v)})
    if not values: return text.strip()
    occurrences=[]
    for value in values:
        starts=[]; start=normalized.find(value)
        while start>=0:
            starts.append(start); start=normalized.find(value,start+1)
        if not starts: raise ValueError('FIELD_NOT_IN_EXCERPT')
        occurrences.append((value,starts))
    best=None
    for left in sorted({i for _,starts in occurrences for i in starts}):
        right=left
        for value,starts in occurrences:
            index=bisect_left(starts,left)
            if index==len(starts): break
            right=max(right,starts[index]+len(value))
        else:
            begin,end=positions[left],positions[right-1]+1
            candidate=(end-begin,begin,end)
            if best is None or candidate<best: best=candidate
    return text[best[1]:best[2]]

def rows_for(u):
    # Read every row, unlike the UI's bounded display. Never take OCR values in
    # place of the selected electronic text layer.
    raw=(u.get('table_ref') or {}).get('raw_structure') or {}
    if raw.get('html'):
        p=_Cells(); p.feed(raw['html']); return p.rows
    if raw.get('rows'):
        return [[{'text':v or '', 'col_span':1,'row_span':1,'unrecognized':v is None} for v in row] for row in raw['rows']]
    return u.get('table_rows') or []

def _atom(u,doc,text,row=None,start=0,end=None):
    return {'atom_id':digest([u['unit_id'],row,start,end]),'unit_id':u['unit_id'],
            'page_no':u['page_no'],'row_no':row,'start':start,'end':end,'text':text,
            'document_id':doc['document_id'],'document_type':doc['document_type'],
            'quality':u.get('quality',{}),'method':u.get('source',{}).get('method'),
            'structure_defect':bool(u.get('structure_defect')),
            **{k:u[k] for k in ('joined_sources','literal_exam','narrative_window') if k in u},
            **({'owned_unit_ids':[b['unit_id'] for b in u['joined_sources']]} if u.get('joined_sources') else {}),
            'coordinates':u.get('coordinates') or {},'table_id':u['unit_id'] if u['unit_type']=='table' else None}

REPORT_PATTERNS={
    'report_id':r'(?:编号|报告(?:编号|标识|号)|标本号|样本号|单据号|申请单号)[:：]\s*([^\s，,；;]+)',
    'report_time':r'(?:报告(?:时间|日期))[:：]\s*(\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?(?:\s+\d{1,2}[:：]\d{2}(?::\d{2})?)?)',
    'sampling_time':r'(?:采样(?:时间|日期)|采集时间)[:：]\s*(\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?(?:\s+\d{1,2}[:：]\d{2}(?::\d{2})?)?)',
}

def report_values(text):
    return {key:match.group(1) for key,pattern in REPORT_PATTERNS.items() if (match:=re.search(pattern,text))}

def combination_groups(atoms):
    opened=None
    for i,a in enumerate(atoms):
        if any(c in a['text'] for c in '┐┌'):
            opened=i
        if any(c in a['text'] for c in '┘└') and opened is not None:
            group=digest([a['unit_id'],atoms[opened]['row_no'],a['row_no']])
            for member in atoms[opened:i+1]: member['combination_group']=group
            opened=None

def build_work(snapshot):
    if snapshot.get('narrative_supplement'):
        from app.services.patient_record_his_supplement import build_work as supplement_work
        return supplement_work(snapshot)
    if snapshot.get('source_kind')=='mda_medcase':
        from app.services.patient_record_his_mapping import build_work as build_his_work
        return build_his_work(snapshot)
    docs=snapshot['documents']; owners={}
    for doc in docs:
        for uid in doc['unit_ids']:
            if uid in owners: raise ValueError('COVERAGE_INVALID')
            owners[uid]=doc
    from app.services.patient_record_fact_layout import reconstruct, join_text_fields
    selected=snapshot.get('selected_sources',{})
    # Furniture has no M3 document membership; assign its containing document
    # before layout grouping, exactly as for ordinary text work.
    for u in snapshot['units']:
        owners.setdefault(u['unit_id'],next((d for d in docs if d['start_page']<=u['page_no']<=d['end_page']),
            {'document_id':None,'document_type':'未识别'}))
    units=join_text_fields(reconstruct(snapshot['units'],selected,owners),owners)
    from app.services.patient_record_fact_narrative import lab_windows
    units=lab_windows(units,owners)
    from app.services.patient_record_fact_text_rules import table_report_context
    external_reports=table_report_context(units,owners)
    roles=snapshot.get('roles',{}); seen_furniture=set()
    jobs=[]; pending=[]; size=0
    def flush():
        nonlocal pending,size
        if pending: jobs.append({'kind':'text','atoms':pending}); pending=[]; size=0
    for u in units:
        doc=owners.get(u['unit_id'])
        role=roles.get(u['unit_id'],{}).get('role')
        if role in {'header','footer','page_header','page_footer'}:
            identity_header=any(name in ws(u['full_text']) for name in IDENTITY_NAMES)
            if u['full_text'] in seen_furniture and not identity_header:
                flush(); a=_atom(u,doc,u['full_text'],end=len(u['full_text']))
                a['no_fact_reason']='REPEATED_PAGE_HEADER'
                jobs.append({'kind':'no_fact','atoms':[a]}); continue
            seen_furniture.add(u['full_text'])
        rows=rows_for(u) if u['unit_type']=='table' else []
        raw=(u.get('table_ref') or {}).get('raw_structure') or {}
        authoritative=bool(raw.get('html') or raw.get('rows')) or not (u.get('table_ref') or {}).get('ocr_structure_reference')
        if rows and authoritative:
            flush()
            texts=[' '.join(c['text'] for c in row) for row in rows]
            from app.services.patient_record_fact_horizontal import cells as horizontal_cells
            horizontal = horizontal_cells(rows)
            if horizontal is not None:
                atoms = []
                for cell in horizontal:
                    a = _atom(u, doc, cell['text'], cell['row'])
                    a.update(atom_id=digest([u['unit_id'], 'cell', cell['row'], cell['index']]),
                             cell_index=cell['index'], cells=[cell['text']],
                             horizontal_fields=cell['fields'], horizontal_review=cell['review'],
                             time_parts=cell['time_parts'], header_text=cell.get('label', ''),
                             source_text='\n'.join(texts))
                    atoms.append(a)
                jobs.append({'kind': 'horizontal', 'atoms': atoms})
                continue
            labels={'项目','项目名称','检测项目','中文名称','结果','检验结果','检测结果','异常结果提示',
                    '单位','测量单位','参考范围','参考区间','参考值','医嘱','医嘱内容','剂量','频次','途径',
                    '体温','体温(°C)','脉搏','心率','心率/脉搏','呼吸','血压','血氧饱和度',
                    '诊断','出院诊断','入院诊断','编码','疾病编码','日期','日期时间','时间','年月日','年月日时分','组合',
                    '项目名称','收费项目','数量','单价','金额','费用金额'}
            # Only literal labels qualify: a cell such as 出院诊断：肺炎 is data.
            def score(row):
                from app.services.patient_record_fact_table_rules import temperature_header
                return sum(ws(c['text']) in labels or
                    (doc['document_type']=='护理记录' and temperature_header(c['text']) is not None) or bool(re.fullmatch(
                    r'(?:体温|心率/脉搏|心率|脉搏|呼吸|血压|血氧饱和度)\s*(?:°C|℃|次/分|mmHg|%)',c['text'])) for c in row)
            header_index=max(range(min(5,len(rows))),key=lambda i:score(rows[i]))
            header=rows[header_index]
            has_header=score(header)>=2
            # Expand colspan labels, never propagate body values through merged cells.
            header_columns=[c['text'] for c in header for _ in range(c.get('col_span',1))]
            header_text=texts[header_index]
            reliable=has_header and not u.get('structure_defect')
            header_end=header_index
            depth=max(c.get('row_span',1) for c in header)
            if depth>1 and header_index+depth<=len(rows):
                grid={}; width=len(header_columns)
                for r in range(header_index,header_index+depth):
                    col=0
                    for cell in rows[r]:
                        while (r,col) in grid: col+=1
                        for dr in range(cell.get('row_span',1)):
                            for dc in range(cell.get('col_span',1)): grid[r+dr,col+dc]=cell['text']
                        col+=cell.get('col_span',1)
                    if col>width: reliable=False
                header_columns=[' '.join(dict.fromkeys(grid.get((r,col),'') for r in range(header_index,header_index+depth))) for col in range(width)]
                header_end=header_index+depth-1
                header_text='\n'.join(texts[header_index:header_end+1])
            if header_index and reliable:
                parent=[c['text'] for c in rows[header_index-1] for _ in range(c.get('col_span',1))]
                if len(parent)==len(header_columns) and all(len(x)<30 for x in parent): header_columns=[x+' '+y for x,y in zip(parent,header_columns)]
            from app.services.patient_record_fact_table_rules import body_grid
            projected_rows=body_grid(rows,header_end,len(header_columns)) if reliable else {}
            atoms=[]; report={}; segment_start=0; report_start=None
            for i,row in enumerate(rows):
                row=projected_rows.get(i,row)
                text=texts[i]
                markers=report_values(text)
                new_report=bool(re.search(r'检验项(?:目)?[:：]',text) and report)
                if new_report or (markers and (set(markers)&set(report))):
                    report={}; segment_start=i; report_start=i
                if markers:
                    if report_start is None: report_start=i; segment_start=i
                    report.update(markers)
                a=_atom(u,doc,text,i)
                a.update(cells=[c['text'] for c in row],header_text=header_text,header_index=header_index,
                         header_columns=header_columns,header_no_fact=has_header and header_index<=i<=header_end,
                         source_text='\n'.join(texts),context_text='\n'.join(texts[segment_start:i+1]),
                         report_fields=dict(report),report_group=digest([u['unit_id'],report_start]),
                         rule_aligned=len(row)==len(header_columns) and all(
                             c.get('col_span',1)==1 and not c.get('unrecognized') for c in row),
                         merged_columns=[j for j,c in enumerate(row) if c.get('row_span',1)!=1],
                         irregular=any(c.get('col_span',1)!=1 or c.get('row_span',1)!=1 or c.get('unrecognized') for c in row))
                if not reliable or a['irregular']: a['structure_defect']=True
                if u.get('layout_rows'):
                    a['cell_sources']=u['layout_rows'][i]
                    a['layout_review']=i in u.get('layout_review_rows',[])
                    a['header_sources']=u['layout_header_sources']
                    a['context_sources']=u.get('layout_context',[])
                    a['owned_unit_ids']=sorted({b['unit_id'] for cell in a['cell_sources'] for b in cell})
                atoms.append(a)
            # A report's timestamp is often in its footer. Resolve metadata over
            # the complete explicitly delimited report, including later rows.
            report_sections={}
            for a in atoms: report_sections.setdefault(a['report_group'],[]).append(a)
            for section in report_sections.values():
                metadata=section[-1]['report_fields']
                context='\n'.join(texts[section[0]['row_no']:section[-1]['row_no']+1])
                for a in section:
                    a['report_fields']=metadata; a['context_text']=context
            if u.get('layout_rows'):
                metadata={}
                for b in u.get('layout_context',[]):
                    for key,value in report_values(b['full_text']).items():
                        metadata.setdefault(key,set()).add(value)
                for a in atoms:
                    a['report_fields']={k:next(iter(v)) for k,v in metadata.items() if len(v)==1}
                    a['context_text']=a['text']+'\n'+'\n'.join(b['full_text'] for b in a['context_sources'])
                    a['source_text']=a['context_text']
            if u['unit_id'] in external_reports:
                sources,metadata=external_reports[u['unit_id']]
                for a in atoms:
                    a['external_report_sources']=sources; a['report_fields']=metadata
                    a['context_text']=a['text']+'\n'+'\n'.join(b['full_text'] for b in sources)
            combination_groups(atoms)
            from app.services.patient_record_fact_table_rules import mark_continuations
            if reliable:
                from app.services.patient_record_terminology import restore
                mark_continuations(atoms,header_columns,restore(snapshot.get('terminology_context')))
            jobs.append({'kind':'table' if reliable else 'text','atoms':atoms,
                         'header':header_columns, 'signature':digest([doc['document_type'],header_columns])})
        else:
            text=u['full_text']
            if u['unit_type']=='table':
                u={**u,'structure_defect':True}
                # An empty OCR table is serialized metadata, not patient prose.
                # Surface its upstream gap without asking a model to invent cells.
                if raw and not any(raw.get(k) for k in ('html','rows','text')):
                    try: empty_artifact=json.loads(text)==raw
                    except (ValueError,TypeError): empty_artifact=not text.strip()
                    if empty_artifact:
                        flush(); a=_atom(u,doc,text,end=len(text))
                        jobs.append({'kind':'unreadable','atoms':[a]}); continue
            if u.get('narrative_window'):
                flush()
                jobs.append({'kind':'text','atoms':[_atom(u,doc,text,end=len(text))], 'narrative_window':True})
                continue
            for start in range(0,max(1,len(text)),TEXT_CHARS):
                part=text[start:start+TEXT_CHARS]
                if pending and (size+len(part)>TEXT_CHARS or pending[-1]['document_id']!=doc['document_id']): flush()
                pending.append(_atom(u,doc,part,start=start,end=start+len(part))); size+=len(part)
    flush()
    from app.services.patient_record_fact_text_rules import annotate_sections
    annotate_sections(jobs)
    # Pack fragments of the same document/template across pages. Header context
    # is carried per atom, ownership never overlaps, and both bounds still apply.
    groups={}
    for job in jobs:
        key=(job['atoms'][0]['document_id'],job['kind'],job.get('signature') if job['kind']=='table' else job['atoms'][0]['atom_id'] if job.get('narrative_window') else None)
        groups.setdefault(key,[]).append(job)
    packed=[]
    for fragments in groups.values():
        current=None; size=0
        for job in fragments:
            lookup={a['atom_id']:a for a in job['atoms']}
            for atom in job['atoms']:
                if atom.get('continuation_of'): continue
                bundle=[atom]+[lookup[aid] for aid in atom.get('continuation_ids',[])]
                length=sum(len(a['text']) for a in bundle)
                if current is None or size+length>TEXT_CHARS or len(current['atoms'])+len(bundle)>ROW_WINDOW:
                    current={k:v for k,v in job.items() if k!='atoms'}; current['atoms']=[]; packed.append(current); size=0
                current['atoms'].extend(bundle); size+=length
    jobs=packed
    if snapshot.get('terminology_context') is not None:
        from app.services.patient_record_terminology import restore
        restore(snapshot['terminology_context'])
        for job in jobs:
            for atom in job['atoms']:
                atom['terminology_context']=snapshot['terminology_context']
                # Captured before any cell/name/route split. Not evidence by itself.
                atom['raw_cells']=[{'raw_text':text,'column':i,
                    **{k:atom[k] for k in ('atom_id','unit_id','page_no','row_no')},
                    'source_refs':atom.get('cell_sources',[])[i] if i<len(atom.get('cell_sources',[])) else []}
                    for i,text in enumerate(atom.get('cells',[atom['text']]))]
    for i,job in enumerate(jobs): job.update(work_index=i,input_hash=digest(job))
    ids=[a['atom_id'] for j in jobs for a in j['atoms']]
    if len(ids)!=len(set(ids)): raise ValueError('COVERAGE_INVALID')
    return jobs

SPLIT_ERRORS={'MODEL_OUTPUT_TRUNCATED','MODEL_OUTPUT_MALFORMED'}
LABEL_FIELDS={'basic_info':{'name'},'exam_report':{'name'},'procedure':{'name'},'vital_sign':{'name'}}
CORE_FIELDS={'basic_info':{'value'},'diagnosis':{'name'},'medication_order':{'name'},
             'lab_result':{'name','result'},'vital_sign':{'value'},
             'billing':{'name','quantity','amount'}}
# A candidate whose value is empty (e.g. a blank 姓名： line) states nothing.
PLACEHOLDER_KEYS={'basic_info':('value',),'lab_result':('result',),'vital_sign':('value',),
                  'exam_report':('findings','conclusion'),'medication_order':('name',),'procedure':('name',),
                  'diagnosis':('name',),'billing':('name',)}
# Classifications are chosen from a fixed list, not transcribed (e.g. 出院诊断 -> 出院).
DIAGNOSIS_CATEGORIES=('入院','出院','门诊','术前','术后','其他')
ORDER_TYPES=('出院带药','长期','临时','其他')
CLASSIFICATIONS={'diagnosis':('category',DIAGNOSIS_CATEGORIES),'medication_order':('order_type',ORDER_TYPES)}

def constant_ok(dimension,key,value,header):
    """Header constants are verbatim header text; a classification (长期, 出院) is chosen
    from its fixed list instead, because the table header need not print it."""
    if not value: return False
    key_choices=CLASSIFICATIONS.get(dimension)
    if key_choices and key_choices[0]==key: return any(v in value for v in key_choices[1])
    return any(ws(value) in ws(h) for h in header)

def is_placeholder(value,dimension=None):
    """Blank-cell markers state nothing. 无 (e.g. 过敏史：无) is a real negative and is kept;
    in lab results a lone "-" means negative, so only blank or "/" is empty there."""
    import unicodedata
    value=(value or '').strip()
    if dimension=='lab_result': return value in {'','/','／'}
    if value in {'(-)','（-）','(－)','（－）','+','±'}: return False
    return not value or all(unicodedata.category(c).startswith('P') or c in '-/—－' or c.isspace() for c in value)

DATE_FIELDS={'date','time','start_time','stop_time','report_time','sampling_time'}
NUMERIC_FIELDS={'dose','result','value'}

def normalize(fields):
    normalized={}; precision={}
    for key,value in fields.items():
        if not value: continue
        raw=value.strip()
        if key in NUMERIC_FIELDS and re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)',raw):
            normalized[key]=str(Decimal(raw))
        elif key=='value' and re.fullmatch(r'\d+(?:\.\d+)?/\d+(?:\.\d+)?',raw):
            normalized[key]='/'.join(str(Decimal(part)) for part in raw.split('/'))
        if key=='unit': normalized[key]=value
        if key in DATE_FIELDS:
            precision[key]='unknown'
            converted=re.sub(r'[年/月.]','-',raw).replace('日','').replace('：',':')
            for fmt,level in (('%Y-%m-%d %H:%M:%S','datetime'),('%Y-%m-%d %H:%M','datetime'),('%Y-%m-%d','date'),('%Y-%m','month')):
                try:
                    dt=datetime.strptime(converted,fmt)
                    normalized[key]=dt.strftime('%Y-%m-%dT%H:%M:%S' if level=='datetime' and fmt.endswith('%S') else
                        '%Y-%m-%dT%H:%M' if level=='datetime' else '%Y-%m-%d' if level=='date' else '%Y-%m')
                    precision[key]=level; break
                except ValueError: pass
    return normalized,precision

def repair_header_constants(data,header):
    """Repair only literal header strings, before the strict TableMap parser."""
    import copy
    data=copy.deepcopy(data)
    if not isinstance(data,dict) or not isinstance(data.get('series'),list): return data
    for series in data['series']:
        if not isinstance(series,dict) or not isinstance(series.get('columns'),dict): continue
        for key,value in list(series['columns'].items()):
            literal=value if isinstance(value,str) else value[0] if isinstance(value,list) and len(value)==1 and isinstance(value[0],str) else None
            if literal and any(literal in h for h in header):
                constants=series.setdefault('constants',{})
                if not isinstance(constants,dict) or (key in constants and constants[key]!=literal): continue
                constants[key]=literal; del series['columns'][key]
    return data


def expand_layout_sources(fragments,candidate,fields,lookup):
    """Expand row citations and recheck persisted block citations with one gate.

    atom_id is the coverage owner (row); unit_id always becomes the real block.
    field_columns freezes the table mapping, so publication cannot substitute a
    different column which happens to contain the same numeric string.
    """
    output=[]
    primary=lookup.get(candidate['atom_id'],{})
    for fragment in fragments:
        a=lookup.get(fragment['atom_id'])
        if (primary.get('cell_sources') or (a or {}).get('cell_sources')) and fragment['atom_id']!=candidate['atom_id']:
            raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        if not a or not a.get('cell_sources'):
            output.append(fragment); continue
        def allowed(key):
            columns=candidate['field_columns'].get(key)
            if columns is None and key in {'dose','route','frequency','unit'} and candidate['dimension']=='medication_order':
                columns=candidate['field_columns'].get('name')
            if columns is not None:
                if not columns or any(type(i) is not int or i<0 or i>=len(a['cell_sources']) for i in columns):
                    raise ValueError('SOURCE_MEMBERSHIP_INVALID')
                return [b for i in columns for b in a['cell_sources'][i]]
            if key in {'report_id','report_time','sampling_time'}:
                return [b for b in a['context_sources'] if report_values(b['full_text']).get(key)==fields[key]]
            return [b for cell in a['cell_sources']+(a['header_sources'] if key in {'name','unit'} else []) for b in cell]
        if fragment['page_no']!=a['page_no'] or fragment['row_no']!=a['row_no']:
            raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        if fragment['unit_id']==a['unit_id']:
            if fragment['excerpt'] not in a.get('source_text',a['text']): raise ValueError('EXCERPT_NOT_SUBSTRING')
            by_block={}
            for key,span in fragment['field_spans'].items():
                if span not in fragment['excerpt'] or fields[key] not in span: raise ValueError('FIELD_NOT_IN_EXCERPT')
                blocks=[b for b in allowed(key) if span in b.get('cell_text',b['full_text'])]
                if len(blocks)!=1: raise ValueError('FIELD_NOT_IN_EXCERPT')
                b=blocks[0]
                source=by_block.setdefault(b['unit_id'],{**fragment,'unit_id':b['unit_id'],
                    'excerpt':b['full_text'],'field_spans':{}})
                source['field_spans'][key]=span
            if not by_block: raise ValueError('FIELD_NOT_IN_EXCERPT')
            output.extend(by_block.values())
        else:
            for key in fragment['field_spans']:
                if fragment['unit_id'] not in {b['unit_id'] for b in allowed(key)
                        if fragment['field_spans'][key] in b.get('cell_text',b['full_text'])}:
                    raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            output.append(fragment)
    return output


IDENTITY_NAMES={'姓名','性别','年龄','病案号','住院号','床号','科室','科别','病房','住院日期','入院日期','入院时间','出生日期','身份证号'}


def merge_identity_facts(entries):
    """Publication only: inputs have each passed their original document gate.

    Keep the first occurrence's ID and raw fields, and every independently
    validated source. No cross-document candidate validation is introduced.
    """
    output=[]; seen={}
    for occurrence,fact in entries:
        fields=fact['fields']; key=None
        name=ws(fields['name'].strip(' \t\r\n:：'))
        if fact['dimension']=='basic_info' and name in IDENTITY_NAMES:
            key=('basic_info',name,ws(unicodedata.normalize('NFKC',fields['value'])))
        if fact['dimension']=='billing' and name in {'费用合计','费用总计','总费用'} and fields.get('amount') is not None:
            key=('billing',name,ws(unicodedata.normalize('NFKC',fields['amount'])))
        if key is not None and key in seen:
            target=seen[key]
            target['sources'].extend(fact['sources'])
            if fact['quality']=='needs_review': target['quality']='needs_review'
        else:
            fact={**fact,'sources':list(fact['sources'])}
            output.append((occurrence,fact))
            if key is not None: seen[key]=fact
    return output


def not_counted(fact,atom):
    name=ws(fact['fields'].get('name',''))
    from app.services.patient_record_fact_text_rules import SIGNATURE
    from app.services.patient_record_fact_items import ADMIN_LABELS, discharge_advice
    if discharge_advice(fact, atom): return True
    if fact['dimension']=='basic_info' and SIGNATURE.fullmatch(name): return True
    if fact['dimension']=='basic_info' and re.fullmatch(r'.*记录(?:时间|日期)',name): return True
    if fact['dimension'] not in {'basic_info','vital_sign'}: return False
    value=fact['fields'].get('value','')
    if fact['dimension']=='basic_info' and (
            (name in {'主要症状','入院情况','现病史'} and len(ws(value))>=20) or
            (len(ws(value))>=80 and re.search(r'[，。；;]',value))):
        return True
    # A selected option is not a measurement. Require a visible mark adjacent
    # to this value so other facts in the same paragraph survive.
    if value and (any(mark in value for mark in '□☐☑☒✓✔√■▣') or
                  re.search(r'[□☐☑☒✓✔√■▣]\s*'+re.escape(value),atom.get('text',''))):
        return True
    # Explicit scale labels/documents only; orders for assessments still count.
    scale_document=bool(re.search(r'评估量表|评分表',atom.get('document_type') or ''))
    return bool(re.fullmatch(r'.*(?:评分|量表总分|量表得分)',name) or
                (scale_document and fact['dimension']=='basic_info' and name not in IDENTITY_NAMES|MEASUREMENT_NAMES|ADMIN_LABELS))


def revalidate_stored_fact(fact,atoms):
    source=fact['source']; atom=atoms[fact['atom_id']]
    if atom.get('locator'):
        for saved in fact['sources']:
            original=atoms.get(saved['atom_id'])
            if not original or saved.get('locator')!=original.get('locator'):
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    if 'cell_index' in atom and source.get('cell_index') != atom['cell_index']:
        raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    # Coverage ownership and physical source identity are deliberately separate.
    candidate={k:fact[k] for k in ('dimension','fields','normalized')}
    candidate.update({k:source[k] for k in ('atom_id','unit_id','page_no','row_no','excerpt','field_spans')})
    candidate.update(field_columns=fact.get('field_columns',{}),uncertain=fact['quality']=='needs_review',
        combination_unclear=fact['combination_unclear'],additional_sources=[
            {k:x[k] for k in ('atom_id','unit_id','page_no','row_no','excerpt','field_spans')} for x in fact['sources'][1:]])
    host_binding=fact.get('prose_lab_binding')
    if host_binding is not None:
        from app.services.patient_record_fact_prose_labs import binding
        if (fact['dimension']!='lab_result' or fact['quality']!='needs_review' or
                binding(fact['fields'],atom)!=host_binding):
            raise ValueError('FIELD_NOT_IN_EXCERPT')
    checked=validate_fact(candidate,atom,atoms,host_binding=host_binding) if host_binding is not None else validate_fact(candidate,atom,atoms)
    if not_counted(checked,atom): raise ValueError('NOT_COUNTED_BY_RULE')
    if checked['fact_id']!=fact['fact_id']: raise ValueError('COVERAGE_INVALID')
    if 'prose_lab_binding' in fact:
        if checked['sources']!=fact['sources'] or checked['source']!=fact['source']:
            raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        checked['prose_lab_binding']=fact['prose_lab_binding']
    return checked


def revalidate_result(work,result):
    if work.get('kind') in ('his_mapping','his_deferred'):
        from app.services.patient_record_his_mapping import revalidate_result as revalidate_his
        return revalidate_his(work,result)
    """Drop only invalid persisted facts; retain explicit unit/item review receipts.

    All publication/replay entrypoints use this boundary and the original work's
    complete source universe. Occurrence indexes refer to the incoming list.
    """
    atoms={a['atom_id']:a for a in work['atoms']}; entries=[]; failures=[]
    for index,fact in enumerate(result['facts']):
        try:
            checked=revalidate_stored_fact(fact,atoms)
            if fact.get('item_id'): checked['item_id']=fact['item_id']
            entries.append((f"{work['work_index']}:{index}",checked))
        except (ValueError,KeyError,TypeError) as exc:
            code=safe_error(exc)
            if isinstance(exc,(KeyError,TypeError)): code='FACT_SCHEMA_INVALID'
            source_ids={s.get('atom_id') for s in fact.get('sources',[]) if isinstance(s,dict)}
            source_ids.add(fact.get('atom_id'))
            source_ids.discard(None)
            failures.append({'fact_id':fact.get('fact_id'),'atom_ids':sorted(source_ids),
                             'item_id':fact.get('item_id'),'reason_code':code})
            for outcome in result['outcomes']:
                if outcome['atom_id'] in source_ids:
                    outcome.update(status='needs_review',reason_code=code)
                    if 'dimension_gaps' in outcome:
                        gap={'dimensions':[fact['dimension']],'reason_code':code}
                        if gap not in outcome['dimension_gaps']: outcome['dimension_gaps'].append(gap)
            for item in result.get('item_outcomes',[]):
                linked=(item['item_id']==fact['item_id']) if fact.get('item_id') else (
                    fact.get('fact_id') in item.get('fact_ids',[item.get('fact_id')]) and
                    item['source']['atom_id'] in source_ids and item['dimension']==fact.get('dimension'))
                if linked:
                    item.update(status='needs_review',reason_code=code)
                    item.pop('fact_id',None)
                    item['fact_ids']=[fid for fid in item.get('fact_ids',[]) if fid!=fact.get('fact_id')]
    result['facts']=[fact for _,fact in entries]
    if failures:
        result.setdefault('revalidation_failures',[]).extend(failures)
        result['status']='failed' if any(o['status']=='failed' for o in result['outcomes']) else 'complete'
    return entries


MEASUREMENT_NAMES={'意识','入量','出量','体温','脉搏','呼吸','血压','心率','血氧','血氧饱和度'}
BILLING_FIELDS={'name','code','quantity','unit','unit_price','amount','date'}

def redirect_dimension(candidate,atom):
    """Correct only source-proven dimension errors; never discard an unmatched charge."""
    dimension=candidate.get('dimension')
    fields=candidate.get('fields',{})
    if dimension=='basic_info' and isinstance(fields,dict):
        name=ws(fields.get('name') or '')
        name=re.sub(r'[（(][^()（）]*[)）]$','',name)
        if name in MEASUREMENT_NAMES and (name=='意识' or re.search(r'\d',fields.get('value') or '')):
            rename={'date':'time'}
            return {**candidate,'dimension':'vital_sign',
                'fields':{rename.get(k,k):v for k,v in fields.items()},
                'field_spans':{rename.get(k,k):v for k,v in candidate.get('field_spans',{}).items()},
                'field_columns':{rename.get(k,k):v for k,v in candidate.get('field_columns',{}).items()},
                'additional_sources':[{**s,'field_spans':{rename.get(k,k):v for k,v in s['field_spans'].items()}}
                                      for s in candidate.get('additional_sources',[])]}
    if '费用' not in (atom.get('document_type') or '') or dimension not in {'medication_order','procedure'}:
        return candidate
    if not isinstance(fields,dict): raise ValueError('WRONG_DIMENSION')
    columns=candidate.get('field_columns',{})
    header=atom.get('header_columns',[])
    rename={}
    for key in fields:
        if key in BILLING_FIELDS: continue
        places=columns.get(key,[])
        labels=[header[i] for i in places if type(i) is int and 0<=i<len(header)]
        if key=='dose' and labels and all('数量' in label for label in labels): rename[key]='quantity'
        elif key=='start_time' and labels and all('日期' in label for label in labels): rename[key]='date'
        elif fields[key] is not None: raise ValueError('WRONG_DIMENSION')
    converted={rename.get(k,k):v for k,v in fields.items() if v is not None}
    if not converted.get('name') or not (converted.get('quantity') or converted.get('amount')):
        raise ValueError('WRONG_DIMENSION')
    def remap(mapping): return {rename.get(k,k):v for k,v in mapping.items() if k in fields and fields[k] is not None}
    return {**candidate,'dimension':'billing','fields':converted,
        'field_spans':remap(candidate.get('field_spans',{})),
        'field_columns':remap(columns),
        'additional_sources':[{**s,'field_spans':remap(s['field_spans'])}
                              for s in candidate.get('additional_sources',[])]}


def validate_fact(candidate,atom,lookup=None,*,host_binding=None):
    if atom['page_no'] is None:
        from app.services.patient_record_his_mapping import validate_atom_locator
        loc=validate_atom_locator(atom)
        if candidate.get('locator') is not None and candidate['locator']!=loc:
            raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        candidate={**candidate,'locator':loc}
        fragments=[]
        for fragment in candidate.get('additional_sources',[]):
            other=(lookup or {}).get(fragment['atom_id'])
            if not other or validate_atom_locator(other)['detail_id']!=loc['detail_id']:
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            if any(other['locator'][k]!=loc[k] for k in ('version_id','parse_run_id','snapshot_sha256','manifest_sha256','record_document_id')):
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            if fragment.get('locator') is not None and fragment['locator']!=other['locator']:
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            fragments.append({**fragment,'locator':other['locator']})
        candidate['additional_sources']=fragments
    elif atom['page_no']<1 or atom.get('locator'):
        raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    from app.services.patient_record_fact_aggregates import validate_matrix
    validate_matrix(candidate,atom)
    candidate=redirect_dimension(candidate,atom)
    from app.services.patient_record_fact_assembly import protect_split_assertion
    candidate=protect_split_assertion(candidate,lookup or {atom['atom_id']:atom})
    from app.services.patient_record_fact_assertions import protect
    candidate=protect(candidate,atom,lookup or {atom['atom_id']:atom})
    try:
        c=FactCandidate.model_validate(candidate).model_dump()
        fields=SCHEMAS[c['dimension']].model_validate(c['fields']).model_dump(exclude_none=True)
        if c['atom_id']!=atom['atom_id']: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        if not fields.get('name') or any(v=='' for v in fields.values()): raise ValueError('empty')
        if c['dimension']=='billing' and (is_placeholder(fields['name'],'billing') or
                all(is_placeholder(fields.get(k),'billing') for k in ('quantity','amount'))):
            raise ValueError('missing billing quantity or amount')
    except (ValidationError,KeyError,ValueError) as exc: raise ValueError('FACT_SCHEMA_INVALID') from exc
    if c['dimension']=='medication_order' and atom.get('row_no') is not None and '出院带药' in fields.get('order_type',''):
        from app.services.patient_record_fact_items import discharge_drug
        if not discharge_drug({'fields':fields},atom):
            fields['order_type']='其他'; c['uncertain']=True
    if c['dimension']=='lab_result' and len(re.findall(
            r'(?<![\w])[一-鿿][一-鿿A-Za-z*+（）()·-]{1,23}\s*[<>≤≥]?\d+(?:\.\d+)?',
            fields['result']))>=2:
        raise ValueError('LAB_ITEMS_MERGED')
    if c['dimension']=='medication_order' and re.fullmatch(
            r'[┐┘┌└│¬|↓]*\s*(?:(?:qd|bid|tid|qid|qod|qn|prn|st|q\d+h)\s*)?'
            r'(?:(?:iv\s*drip|iv|im|po|ih|sc)\s*)?',fields['name'],re.I):
        raise ValueError('TABLE_ROW_UNMAPPED')
    if c['dimension']=='medication_order' and atom.get('terminology_context') is not None:
        from app.services.patient_record_terminology import restore, patterns
        route,frequency=patterns(restore(atom['terminology_context']))
        if re.fullmatch(r'[┐┘┌└│¬|↓]*\s*(?:'+frequency+r'\s*)?(?:'+route+r'\s*)?',fields['name'],re.I):
            raise ValueError('TABLE_ROW_UNMAPPED')
    if 'horizontal_fields' in atom:
        from app.services.patient_record_fact_horizontal import validate as validate_horizontal
        validate_horizontal(c, atom)
    lookup=lookup or {atom['atom_id']:atom}
    fragments=[{k:c[k] for k in ('atom_id','unit_id','page_no','row_no','excerpt','field_spans')}]+c['additional_sources']
    sources=[]; covered=set(); review=c['uncertain'] or c['combination_unclear'] or atom.get('horizontal_review', False)
    classification=CLASSIFICATIONS.get(c['dimension'])
    classified={classification[0]} if classification else set()
    if classification and classification[0] in fields:
        key,choices=classification
        canon=next((v for v in choices if v in fields[key]),None)
        if canon: fields[key]=canon
        else: del fields[key]; review=True
    if 'assertion' in fields:
        from app.services.patient_record_fact_assertions import MARKERS
        if not MARKERS.match(fields['assertion']):
            del fields['assertion']; review=True
    fragments=[{**x,'field_spans':{k:v for k,v in x['field_spans'].items() if k in fields and k not in classified}}
               for x in fragments]
    from app.services.patient_record_fact_layout import joined_fragments
    fragments,joined_keys=joined_fragments({**c,'fields':fields},fragments,atom,host_binding)
    from app.services.patient_record_fact_assembly import validate_composites, validate_axes
    axis_keys=validate_axes({**c,'fields':fields},lookup)
    joined_keys.update(axis_keys)
    joined_keys.update(validate_composites({k:v for k,v in fields.items() if k not in axis_keys},fragments,lookup))
    fragments=expand_layout_sources(fragments,c,fields,lookup)
    from app.services.patient_record_fact_text_rules import expand_report_sources
    fragments=expand_report_sources({**c,'fields':fields},fragments,atom)
    for fragment in fragments:
        a=lookup.get(fragment['atom_id'])
        if a and a.get('external_report_sources') and fragment['unit_id']!=a['unit_id']:
            block=next((b for b in a['external_report_sources'] if b['unit_id']==fragment['unit_id']),None)
            if not block or any(k not in a['report_fields'] or fields[k]!=a['report_fields'][k] or
                fields[k] not in block['full_text'] for k in fragment['field_spans']):
                raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            a={**a,'unit_id':block['unit_id'],'text':block['full_text'],'source_text':block['full_text'],
                'coordinates':block['coordinates'],'quality':block.get('quality',{}),'start':0,'end':len(block['full_text'])}
        if a and a.get('joined_sources'):
            block=next((b for b in a['joined_sources'] if b['unit_id']==fragment['unit_id']),None)
            if not block: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            a={**a,'unit_id':block['unit_id'],'text':block['full_text'],'source_text':block['full_text'],
               'coordinates':block['coordinates'],'quality':block.get('quality',{}),'start':0,'end':len(block['full_text'])}
        if a and a.get('cell_sources'):
            blocks=[b for cell in a['cell_sources']+a['header_sources'] for b in cell]+a['context_sources']
            block=next((b for b in blocks if b['unit_id']==fragment['unit_id']),None)
            if not block: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
            a={**a,'unit_id':block['unit_id'],'text':block['full_text'],'source_text':block['full_text'],
               'coordinates':block['coordinates'],'quality':block.get('quality',{}),'start':0,'end':len(block['full_text'])}
            for key,span in fragment['field_spans'].items():
                if span not in block['full_text'] or fields[key] not in span: raise ValueError('FIELD_NOT_IN_EXCERPT')
        if not a or any(fragment[k]!=a[k] for k in ('unit_id','page_no','row_no')) or not a.get('document_id'):
            raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        if a['document_id']!=atom['document_id']: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        excerpt=ws(fragment['excerpt'])
        if not excerpt or excerpt not in ws(a.get('source_text',a['text'])): raise ValueError('EXCERPT_NOT_SUBSTRING')
        for key,span in fragment['field_spans'].items():
            composite_time = key in {'time','date'} and 'horizontal_fields' in atom
            if key not in fields or not ws(span) or ws(span) not in excerpt or (not composite_time and key not in joined_keys and ws(fields[key]) not in ws(span)):
                raise ValueError('FIELD_NOT_IN_EXCERPT')
            if a['row_no'] is not None and not composite_time:
                allowed=a['text']
                if key in {'name','unit'}: allowed+=' '+a.get('header_text','')
                if key in {'report_id','report_time','sampling_time'}: allowed+=' '+a.get('report_fields',{}).get(key,'')
                if ws(fields[key]) not in ws(allowed): raise ValueError('FIELD_NOT_IN_EXCERPT')
            covered.add(key)
        review=review or a.get('structure_defect') or (a['method'] not in ('text_layer','snapshot_text') and a['quality'].get('page_grade')!='较可靠')
        source={k:a[k] for k in ('unit_id','page_no','row_no','document_id','document_type','table_id','start','end','atom_id')}
        if 'cell_index' in a: source['cell_index'] = a['cell_index']
        source.update(excerpt=fragment['excerpt'],field_spans=fragment['field_spans'],content_hash=digest(a.get('source_text',a['text'])),
                      can_highlight=bool(a['coordinates'].get('can_highlight')),coordinates=a['coordinates'])
        if a.get('locator'): source.update(locator=a['locator'],source_role='narrative_mention',citation_eligible=False,can_highlight=True,
            detail_no=a.get('detail_no'),date_raw=a.get('date_raw'))
        sources.append(source)
    uncovered=set(fields)-covered-classified
    labels=LABEL_FIELDS.get(c['dimension'],set())
    for key in sorted(uncovered-labels):
        # A core value the source cannot confirm rejects the fact; an unconfirmed
        # secondary field (e.g. a date inferred from context) is dropped for review.
        if key in CORE_FIELDS.get(c['dimension'],set()): raise ValueError('FIELD_NOT_IN_EXCERPT')
        del fields[key]; review=True
    for key in uncovered&labels:
        # Names here are labels or section headings (病案号, 超声, 查体): electronic text
        # keeps them on another line, and some have no printed label at all.
        label=fields[key]
        nearby=[x for x in lookup.values() if x.get('document_id')==atom['document_id']]
        if any(ws(label) in ws(x.get('source_text',x['text'])) for x in nearby): continue
        if len(label)>20 or re.search(r'\d|表头|行|列|字段',label): raise ValueError('FIELD_NOT_IN_EXCERPT')
        review=True
    normalized,precision=normalize(fields)
    if any(normalized.get(k)!=v for k,v in c['normalized'].items()): raise ValueError('NORMALIZATION_INVALID')
    # Reports with different explicit identities can never be joined as one fact.
    report_ids={a.get('report_fields',{}).get('report_id') or report_values(a['text']).get('report_id')
                for a in (lookup[x['atom_id']] for x in fragments)}-{None}
    if len(report_ids)>1: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    if c['dimension']=='lab_result':
        table_groups={}
        for x in fragments:
            a=lookup[x['atom_id']]
            if a.get('table_id'): table_groups.setdefault(a['table_id'],set()).add(a.get('report_group'))
        if any(len(groups)>1 for groups in table_groups.values()): raise ValueError('SOURCE_MEMBERSHIP_INVALID')
    fact={'fact_id':digest([c['dimension'],atom['unit_id'],atom['row_no'],fields] + ([atom['cell_index']] if 'cell_index' in atom else []) + ([c['field_columns']] if c['dimension']=='basic_info' and atom['row_no'] is not None else [])),'dimension':c['dimension'],
            'fields':fields,'field_columns':c['field_columns'],'normalized':normalized,'time_precision':precision,
            'quality':'needs_review' if review else 'confirmed','combination_unclear':c['combination_unclear'],
            'combination_group':atom.get('combination_group'),
            'source':sources[0],'sources':sources,'atom_id':atom['atom_id'],
            'report_group':digest([atom['unit_id'],fields.get('report_id'),fields.get('report_time')])
                if fields.get('report_id') or fields.get('report_time') else atom.get('report_group',atom['atom_id'])}
    from app.services.patient_record_terminology import restore, annotate, require_single_cell
    vocabulary=restore(atom.get('terminology_context'))
    if c['dimension']=='medication_order' and vocabulary is not None:
        field_sources={key:[s for s in sources if key in s['field_spans']] for key in ('route','frequency')}
        fact['terminology']=annotate(fields,vocabulary,field_sources)
        if (fields.get('frequency') and fields.get('route') and
                fields['frequency'] in fields['route'] and fact['terminology']['route']['status']=='unknown'):
            # Frequency split from an unresolved mixed cell is not a successful
            # semantic substring (it may carry a condition in the retained tail).
            fact['terminology']['frequency']=annotate(
                {**fields,'frequency_raw':fields['route']},vocabulary,field_sources)['frequency']
        fact['terminology_ref']=vocabulary.ref
        fact['raw_cells']=[cell for fragment in fragments for cell in lookup[fragment['atom_id']].get('raw_cells',[])]
        for match in fact['terminology'].values():
            require_single_cell(match,[c['raw_text'] for c in fact['raw_cells']],vocabulary)
    return fact

def safe_error(exc):
    from app.core.forbidden_models import ForbiddenModelError
    if isinstance(exc,ForbiddenModelError): return 'FORBIDDEN_MODEL_CONFIGURATION'
    return str(exc) if str(exc) in REASONS else 'FACT_STEP_FAILED'

def _model(task,context,schema,version,policy,call,audits):
    try:
        data,meta=call(task,context,TableMapResponse if schema is TableMap else schema,version,policy)
    except json.JSONDecodeError as exc:
        raise ValueError('MODEL_OUTPUT_TRUNCATED') from exc
    except ValidationError as exc:
        # Structurally broken output (e.g. a list sent as unparseable JSON text).
        raise ValueError('MODEL_OUTPUT_MALFORMED') from exc
    validate_meta(meta)
    # Explicitly cover all fallback flags, including third-party test adapters.
    if any(meta.get(k) for k in ('fallback_used','schema_fallback','fallback','schema_fallback_used')):
        raise ValueError('MODEL_FALLBACK_REJECTED')
    audits.append(meta)
    max_tokens=meta.get('max_tokens') or (meta.get('llm_generation_params') or {}).get('max_tokens')
    if meta.get('finish_reason')=='length' or (meta.get('finish_reason') is None and
            isinstance(meta.get('completion_tokens'),int) and isinstance(max_tokens,int) and
            meta['completion_tokens']>=max_tokens):
        raise ValueError('MODEL_OUTPUT_TRUNCATED')
    if schema is TableMap:
        data=repair_header_constants(data,context['header'])
    try: return schema.model_validate(data).model_dump()
    except ValidationError as exc: raise ValueError('MODEL_OUTPUT_MALFORMED') from exc

CORRECTION_INSTRUCTIONS = {
    'COVERAGE_INVALID':'同一 ref 的覆盖结论矛盾或来源未完整覆盖。facts.ref 和 additional_sources.ref 均表示 extracted；实际供给字段的 ref 不得同时列入 no_fact、needs_review、failed。只作标题上下文且不供给字段的 ref 不要引用。',
    'COVERAGE_MISSING':'该 ref 未返回覆盖结论或其候选因相关来源冲突被丢弃。逐项返回本组事实及实际供给字段的全部 refs；确无本组事实才写 no_fact，无法判断写 needs_review，不得漏答。',
    'WRONG_DIMENSION':'候选维度不属于本组或不符合文书类型。只返回 allowed_dimensions 内的事实，费用项目只能是 billing；仅有其他组事实才写 no_fact。',
    'FACT_SCHEMA_INVALID':'字段不符合该维度合同，请按原约定字段返回，不得补造字段值。',
    'FIELD_NOT_IN_EXCERPT':'候选字段原值未在所引用原文中找到。逐字抄录，删除无依据字段；来自另一单元的原值必须声明 additional_sources。',
    'EXCERPT_NOT_SUBSTRING':'候选摘录不是来源原文片段。逐字抄录原值，不能改写或自由拼接。',
    'SOURCE_MEMBERSHIP_INVALID':'来源单元、页号、行号或连续性不符。只使用本次真实来源，不跨页、跨文书、跨报告借值。',
}


def correction_feedback(refs,corrections,dimensions):
    """Translate host rejection identities into this call's short refs."""
    by_id={a['atom_id']:ref for ref,a in refs.items()}
    return {'allowed_dimensions':list(dimensions or SCHEMAS),
            'instruction':'这是一次宿主校验后的纠正。重新返回本次全部 units 的完整 Extraction JSON；不放宽原文、来源、维度或覆盖约定。',
            'rejected_units':[{'ref':ref,'reason_code':corrections[a['atom_id']]['reason_code'],
                'instruction':CORRECTION_INSTRUCTIONS[corrections[a['atom_id']]['reason_code']],
                'related_refs':[by_id[aid] for aid in corrections[a['atom_id']].get('recovery_atom_ids',[]) if aid in by_id]}
                for ref,a in refs.items() if a['atom_id'] in corrections]}


def _extract(atoms,version,policy,call,audits,task=FACT_EXTRACT_TASK,*,corrections=None):
    refs={'u'+str(i):a for i,a in enumerate(atoms,1)}
    from app.services.patient_record_fact_items import enumerate_items
    dimensions=dict(FACT_GROUPS).get(task)
    selected=atoms[0].get('narrative_dimensions') if atoms else None
    if selected is not None:
        dimensions=tuple(d for d in dimensions or SCHEMAS if d in selected)
    from app.services.patient_record_fact_assembly import source_groups
    data=_model(task,{**({'allowed_dimensions':list(dimensions)} if selected is not None else {}),
        'source_groups':source_groups(refs),'units':[{'ref':ref,'text':a['text'],
        'document_type':a['document_type'],'header':a.get('header_columns',[]),
        'report_fields':a.get('report_fields',{}),
        'source_items':[{'dimension':i['dimension'],'fields':i['fields'],
                         'excerpt':i['excerpt']} for i in enumerate_items(a,dimensions)]}
        for ref,a in refs.items()],
        **({'correction_feedback':correction_feedback(refs,corrections,dimensions)} if corrections else {})},
        Extraction,version,policy,call,audits)
    from app.services.patient_record_fact_text_rules import repair_items
    # Out-of-group candidates cannot enter this group's fact gate.
    wrong_dimension=set()
    if dimensions:
        rejected={x['ref'] for x in data['facts'] if x['dimension'] not in dimensions}
        data['facts']=[x for x in data['facts'] if x['dimension'] in dimensions]
        accounted={x['ref'] for x in data['facts']} | set(data['no_fact']+data['needs_review']+data['failed'])
        wrong_dimension=rejected-accounted
        data['failed'] += sorted(wrong_dimension)
    from app.services.patient_record_fact_assembly import repair_references, repair_splits
    repair_references(data,refs)
    from app.services.patient_record_fact_prose_labs import confirm_delivered
    host_candidates,host_bindings=confirm_delivered(data,refs,dimensions)
    data=repair_items(data,refs,dimensions)
    data=repair_splits(data,refs,dimensions)
    from app.services.patient_record_fact_literal_recovery import recover
    data=recover(data,refs,dimensions)
    # A contradiction fails only the contradicted unit; facts citing unknown refs
    # have no source and are dropped. Repeats within one list are harmless.
    used={}; conflicts=set()
    def mark(ref,status):
        if ref in used and used[ref]!=status: conflicts.add(ref)
        used.setdefault(ref,status)
    def placeholder(item):
        keys=PLACEHOLDER_KEYS.get(item['dimension'])
        if item['dimension']=='billing' and any(not is_placeholder(item['fields'].get(k),'billing')
                for k in ('quantity','amount')): return False
        return bool(keys) and all(is_placeholder(item['fields'].get(k),item['dimension']) for k in keys)
    blanks={item['ref'] for item in data['facts'] if placeholder(item)}
    items=[item for item in data['facts'] if not placeholder(item)
           and all(ref in refs for ref in [item['ref']]+[s['ref'] for s in item['additional_sources']])]
    for item in items:
        # A model sometimes cites a no-fact report heading even though every
        # value is on the primary row. Such a ref is context, not evidence.
        # Keep all refs needed for any field; their coverage conflicts still fail.
        primary=refs[item['ref']]
        classification=CLASSIFICATIONS.get(item['dimension'])
        context_keys={classification[0]} if classification else set()
        # Classification is selected from a fixed vocabulary, not a literal
        # value whose heading must be cited. All actual values still need the
        # primary source before a no_fact context reference can be removed.
        values={ws(v) for k,v in item['fields'].items() if k not in context_keys and v and ws(v)}
        primary_text=ws(primary.get('source_text',primary['text']))
        if values and all(v in primary_text for v in values):
            item['additional_sources']=[s for s in item['additional_sources'] if s['ref'] not in data['no_fact']]
    for item in items:
        for ref in [item['ref']]+[s['ref'] for s in item['additional_sources']]: mark(ref,'extracted')
    for status in ('no_fact','needs_review','failed'):
        for ref in dict.fromkeys(data[status]):
            if ref in refs: mark(ref,status)
    for ref in blanks:
        if ref in refs and ref not in used: used[ref]='no_fact'
    recovery_sources={}
    for item in items:
        cited=[item['ref']]+[s['ref'] for s in item['additional_sources']]
        if any(ref in conflicts for ref in cited):
            for ref in cited:
                recovery_sources.setdefault(ref,set()).update(refs[r]['atom_id'] for r in cited)
    items=[item for item in items if not conflicts&{item['ref'],*(s['ref'] for s in item['additional_sources'])}]
    output=[]
    for item in items:
        if item['dimension']=='lab_result':
            from app.services.patient_record_fact_text_rules import restore_lab_qualifier
            restore_lab_qualifier(item['fields'],refs[item['ref']]['text'])
        from app.services.patient_record_terminology import restore
        if enrich_cells(item['dimension'],item['fields'],restore(refs[item['ref']].get('terminology_context'))): item['uncertain']=True
        sources=[{'ref':item['ref']}]+item['additional_sources']
        from app.services.patient_record_fact_assembly import native, pieces
        if all(native(refs[s['ref']]) for s in sources):
            ordered=sorted(sources,key=lambda s:(refs[s['ref']]['coordinates']['bbox'][1],
                                                  refs[s['ref']]['coordinates']['bbox'][0]))
            if any(v and len(pieces(v,[refs[s['ref']] for s in ordered]))>1 for v in item['fields'].values()):
                sources=ordered; item['ref']=sources[0]['ref']
        spans=[{} for _ in sources]
        from app.services.patient_record_fact_assembly import binding_text, pieces, column_items
        axis_row=next((r for r in column_items(refs.values()) if item.get('_field_columns')==r['axes'] and
                       any(a['atom_id']==refs[item['ref']]['atom_id'] for a in r['sources']) and
                       all(ws(v)==ws(r['fields'].get(k,'')) for k,v in item['fields'].items() if k in item['_field_columns'])),None) if item.get('_field_columns') else None
        for key,value in item['fields'].items():
            if value is None: continue
            for index,source in enumerate(sources):
                if ws(value) and ws(value) in ws(binding_text(refs[source['ref']],key)):
                    spans[index][key]=value; break
            else:
                if axis_row:
                    blocks=axis_row['bindings'].get(key,[])
                    for index,source in enumerate(sources):
                        block=next((b for b in blocks if b['atom_id']==refs[source['ref']]['atom_id']),None)
                        if block: spans[index][key]=block.get('cell_text',block['text']).strip()
                else:
                    bound=pieces(value,[refs[s['ref']] for s in sources])
                    for index,source in enumerate(sources):
                        if refs[source['ref']]['atom_id'] in bound: spans[index][key]=bound[refs[source['ref']]['atom_id']]
                    if not bound:
                        for index,source in enumerate(sources):
                            a=refs[source['ref']]
                            if ws(value) and ws(value) in ws(a.get('source_text',a['text'])):
                                spans[index][key]=value; break
        for index,source in enumerate(sources):
            a=refs[source['ref']]
            source['excerpt']=shortest_excerpt(a.get('source_text',a['text']),spans[index].values())
        primary=refs[item['ref']]
        output.append({**{k:primary[k] for k in ('atom_id','unit_id','page_no','row_no')},
            'dimension':item['dimension'],'excerpt':sources[0]['excerpt'],'fields':item['fields'],
            'field_spans':spans[0],'field_columns':item.get('_field_columns',{}),'uncertain':item['uncertain'],
            'combination_unclear':item['combination_unclear'],
            'additional_sources':[{**{k:refs[source['ref']][k] for k in ('atom_id','unit_id','page_no','row_no')},
                'excerpt':source['excerpt'],'field_spans':spans[index]} for index,source in enumerate(sources[1:],1)]})
    host_refs={c['atom_id'] for c in host_candidates}
    result = {'facts':output+host_candidates,'host_prose_labs':host_bindings,
        'outcomes':[{'atom_id':a['atom_id'],'status':'needs_review' if a['atom_id'] in host_refs else 'failed','reason_code':'COVERAGE_INVALID'}
        | {'recovery_atom_ids':sorted(recovery_sources.get(ref,()))}
        if ref in conflicts else {'atom_id':a['atom_id'],'status':used[ref],
            **({'reason_code':'WRONG_DIMENSION' if ref in wrong_dimension else 'MODEL_DECLARED_UNREADABLE'} if used[ref]=='failed' else {}),
            **({'out_of_group':True} if ref in wrong_dimension else {}),
            **({'recovery_atom_ids':sorted(recovery_sources[ref])} if ref in recovery_sources else {})}
        for ref,a in refs.items() if ref in used]}
    from app.services.patient_record_fact_admin_rules import repair
    return repair(result, refs, dimensions)

def _extract_bounded(atoms,version,policy,call,audits,task=FACT_EXTRACT_TASK,*,corrections=None):
    try:
        return _extract(atoms,version,policy,call,audits,task,corrections=corrections)
    except ValueError as exc:
        # Long or malformed output: smaller calls are shorter and less error-prone.
        if str(exc) not in SPLIT_ERRORS | {'REPLAY_MISSING'}: raise
        if str(exc) in SPLIT_ERRORS and len(atoms)>1:
            middle=len(atoms)//2
            left=_extract_bounded(atoms[:middle],version,policy,call,audits,task,corrections=corrections)
            right=_extract_bounded(atoms[middle:],version,policy,call,audits,task,corrections=corrections)
            return {'facts':left['facts']+right['facts'],'outcomes':left['outcomes']+right['outcomes'],
                    'host_prose_labs':{**left.get('host_prose_labs',{}),**right.get('host_prose_labs',{})}}
        # A failed subcall must not erase the already answered sibling units.
        return {'facts':[],'outcomes':[{'atom_id':a['atom_id'],'status':'failed',
            'reason_code':safe_error(exc)} for a in atoms]}

def _extract_adaptive(atoms,version,policy,call,audits,task=FACT_EXTRACT_TASK,*,corrections=None):
    result=_extract_bounded(atoms,version,policy,call,audits,task,corrections=corrections)
    answered={o['atom_id'] for o in result['outcomes']}
    missing=[a for a in atoms if a['atom_id'] not in answered]
    if missing and not corrections:
        extra=_extract_bounded(missing,version,policy,call,audits,task,
            corrections={a['atom_id']:{'reason_code':'COVERAGE_MISSING'} for a in missing})
        result={'facts':result['facts']+extra['facts'],'outcomes':result['outcomes']+extra['outcomes'],
                'corrected_atom_ids':[a['atom_id'] for a in missing],
                'host_prose_labs':{**result.get('host_prose_labs',{}),**extra.get('host_prose_labs',{})}}
    return result

def split_order_dose(fields,terminology_snapshot=None):
    """Parse a complete administration suffix in the mapped name cell only."""
    name=fields.get('name','').strip()
    glyph=r'[┐┘┌└┓┛┏┗│┃¬|↓]+'
    frequency=r'qd|bid|tid|qid|qod|qn|prn|st|q\d+h|术中|术前|必要时'
    if terminology_snapshot is not None:
        from app.services.patient_record_terminology import patterns
        _,frequency=patterns(terminology_snapshot)
    match=re.fullmatch(r'(.+?)\s+([0-9]+(?:\.[0-9]+)?)\s*(mg|g|ml|μg|ug|IU|U|毫克|微克|毫升|克|升)(.*)',name,re.I|re.S)
    if not match:
        # Non-drug orders can have an explicit frequency without any dose.
        suffix=re.fullmatch(r'(.+?)\s+('+frequency+r')(?:\s+('+glyph+r'))?',name,re.I|re.S)
        if suffix:
            drug,freq,combination=suffix.groups()
            parsed={'frequency':freq,**({'combination':combination} if combination else {})}
            if all(k not in fields or ws(fields[k])==ws(v) for k,v in parsed.items()):
                fields['name']=drug; fields.update(parsed)
        return False
    drug,dose,unit,tail=match.groups()
    route=(r'iv\s*(?:'+glyph+r'\s*)?drip|iv|im|po|ih|sc|静脉输液\(泵入|'
           r'皮内注射|静脉滴注|皮下注射|瘤体内注射|经皮注射|管路冲洗|喷口腔|'
           r'造影用|静注|口服|静滴|外用|肛塞|灌肠|穴位注\s*射|涂患处')
    if terminology_snapshot is not None:
        from app.services.patient_record_terminology import patterns
        new_route,_=patterns(terminology_snapshot)
        route=r'(?:iv\s*'+glyph+r'\s*drip|'+new_route+'|(?:'+route+r')(?![A-Za-z0-9_]))'
    token=re.compile(r'(?P<route>'+route+r')|(?P<frequency>'+frequency+r')|(?P<combination>'+glyph+r')',re.I)
    parsed={'dose':dose,'unit':unit}; unclear=False
    rest=tail.strip()
    while rest:
        part=token.match(rest)
        if not part: return False
        key,value=part.lastgroup,part.group()
        # A glyph interrupting "iv drip" is literal combination evidence;
        # joining the two route fragments would invent an unquoted value.
        if key=='route' and re.search(glyph,value):
            key,value='combination',re.search(glyph,value).group(); unclear=True
        if key in parsed: return False
        parsed[key]=value
        rest=rest[part.end():].strip()
    if any(k in fields and ws(fields[k])!=ws(v) for k,v in parsed.items()): return False
    fields['name']=drug
    fields.update(parsed)
    return unclear


def enrich_cells(dimension,fields,terminology_snapshot=None):
    """Split explicit lexical components; flag unparsed administration adjuncts."""
    unclear=False
    # Model output may carry explicit nulls; they state nothing and would block setdefault.
    for key in [k for k,v in fields.items() if v is None]: del fields[key]
    # An empty optional value states no fact, just like null. Keep unknown and
    # required fields for the strict schema gate; never remove a nonempty value
    # merely because its evidence is invalid.
    schema_fields=SCHEMAS[dimension].model_fields
    for key in [k for k,v in fields.items() if v=='' and k in schema_fields
                and not schema_fields[k].is_required()]:
        del fields[key]
    if dimension in LABEL_FIELDS and 'name' in fields:
        # Trimming only drops boundary punctuation; the remaining label is still
        # checked against the source by the ordinary provenance gate.
        fields['name']=fields['name'].strip(' \t\r\n:：')
    if dimension in {'lab_result','vital_sign'}:
        key='result' if dimension=='lab_result' else 'value'
        raw=fields.get(key,'')
        number=r'[<>≤≥]?[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:/\d+(?:\.\d*)?)?'
        units=(r'℃|°C|mmHg|次/分钟|次/分|次/秒|g/L|mg/L|mmol/L|'
               r'μmol/L|umol/L|U/L|IU/L|ng/mL|pg/mL|10\^\d+/L|'
               r'×10\^\d+/L|%|mL|ml|L|g|mg|pg')
        match=re.fullmatch(r'('+number+r')\s*('+units+r')',raw)
        if match and ('unit' not in fields or fields['unit']==match.group(2)):
            fields[key],fields['unit']=match.groups()
    if dimension=='billing':
        for key in ('code','quantity','unit','unit_price','amount','date'):
            if key in fields and is_placeholder(fields[key],dimension): del fields[key]
    if dimension=='medication_order':
        dose=re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*(mg|g|ml|mL|μg|ug|IU|U|毫克|微克|毫升|克|升)',fields.get('dose',''),re.I)
        if dose and ('unit' not in fields or fields['unit']==dose.group(2)):
            fields['dose'],fields['unit']=dose.groups()
        unclear=split_order_dose(fields,terminology_snapshot) or unclear
        name=fields.get('name','').strip()
        # Split only complete lexical suffixes. Symbols stay as combination evidence.
        route=r'(?:iv\s*drip|iv|im|po|ih|sc|静脉输液\(泵入|皮内注射|静脉滴注|皮下注射|瘤体内注射|经皮注射|管路冲洗|喷口腔|造影用|静注|口服|静滴|外用|肛塞|灌肠|穴位注\s*射|涂患处)'
        frequency=r'(?:qd|bid|tid|qid|qod|qn|prn|st|q\d+h|术中|术前|必要时)'
        if terminology_snapshot is not None:
            from app.services.patient_record_terminology import patterns
            new_route,frequency=patterns(terminology_snapshot)
            route=r'(?:'+new_route+'|'+route+r'(?![A-Za-z0-9_]))'
        reverse=re.search(r'\s+('+route+r')\s+('+frequency+r')$',name,re.I)
        if reverse:
            name=name[:reverse.start()]
            fields.setdefault('route',reverse.group(1)); fields.setdefault('frequency',reverse.group(2))
        match=re.search(r'\s+([┐┘┌└│¬|↓]+)?\s*('+frequency+r')?\s*('+route+r')$',name,re.I)
        if match and (match.group(1) or match.group(2) or match.group(3)):
            name=name[:match.start()]
            for key,value in zip(('combination','frequency','route'),match.groups()):
                if value: fields.setdefault(key,value)
        symbol=re.search(r'\s+([┐┘┌└│¬|↓]+)$',name)
        if symbol: fields.setdefault('combination',symbol.group(1)); name=name[:symbol.start()]
        match=re.fullmatch(r'(.+?)\s+([0-9]+(?:\.[0-9]+)?)\s*(mg|g|ml|mL|μg|ug|IU|U)',name,re.I)
        if match:
            name=match.group(1); fields.setdefault('dose',match.group(2)); fields.setdefault('unit',match.group(3))
        fields['name']=name
        combined=fields.pop('route','').strip()
        if combined:
            rest=combined
            symbol=re.match(r'[┐┘┌└│¬|↓]+',rest)
            if symbol: fields.setdefault('combination',symbol.group()); rest=rest[symbol.end():].strip()
            freq=re.match('('+frequency+r')(?:\s+|$)',rest,re.I)
            if freq: fields.setdefault('frequency',freq.group(1)); rest=rest[freq.end():].strip()
            administration=re.search('('+route+r')$',rest,re.I)
            if administration:
                fields['route']=administration.group(1); rest=rest[:administration.start()].strip()
            if rest:
                unclear=True
                if terminology_snapshot is not None:
                    # Keep unexplained adjuncts as raw route, never first-match semantics.
                    fields['route']=combined

    if dimension=='lab_result':
        if 'abnormal_flag' in fields and fields['abnormal_flag'].strip() not in {'↑','↓','H','L','高','低','偏高','偏低','阳性','阴性','+','-','阳性(+)','阴性(-)'}:
            # OCR t/f/1 are not unambiguous arrows. Do not turn a raw glyph
            # into a clinical high/low assertion, or guess its intended value.
            del fields['abnormal_flag']; unclear=True
        for key in ('result','reference_range'):
            raw=fields.get(key,'')
            match=re.search(r'[↑↓]|(?<![A-Za-z/])[HL](?![A-Za-z/])',raw)
            if match:
                if fields.get('abnormal_flag',match.group())!=match.group():
                    unclear=True; continue
                fields['abnormal_flag']=match.group()
                # Only edge flags can be removed without joining unrelated text.
                if not raw[:match.start()].strip(): fields[key]=raw[match.end():].strip()
                elif not raw[match.end():].strip(): fields[key]=raw[:match.start()].strip()
    return unclear

def indices(column): return column if isinstance(column,list) else [column]

def _mapping_valid(mapping,header):
    size=len(header)
    ignored=mapping['ignored_columns']; semantic=mapping['semantic_columns']
    if any(type(i) is not int or i<0 or i>=size for i in ignored+semantic): return False
    if len(set(ignored))!=len(ignored) or len(set(semantic))!=len(semantic) or set(ignored)&set(semantic): return False
    used=set()
    for series in mapping['series']:
        fields=SCHEMAS[series['dimension']].model_fields
        if not series['columns'] or any(k not in fields or not constant_ok(series['dimension'],k,v,header)
                                        for k,v in series['constants'].items()): return False
        for key,column in series['columns'].items():
            places=indices(column)
            if (key not in fields or not places or any(type(i) is not int or i<0 or i>=size for i in places)
                or len(set(places))!=len(places) or places!=list(range(places[0],places[0]+len(places)))):
                return False
            used.update(places)
    declared=used|set(ignored)|set(semantic)
    return not mapping['series'] or (declared==set(range(size)) and not used&(set(ignored)|set(semantic)))

def _table(work,cache,version,policy,call,audits):
    sig=work['signature']; header=work['header']
    from app.services.patient_record_fact_table_rules import literal_mapping, nursing_temperature_column, temperature_cell, temperature_header
    deterministic=literal_mapping(header,work['atoms'][0]['document_type'])
    temperature=nursing_temperature_column(header,work['atoms'][0]['document_type'])
    if deterministic is not None and _mapping_valid(deterministic,header): cache[sig]=deterministic
    if sig not in cache:
        try:
            mapping=_model(FACT_MAP_TASK,{'header':header,'document_type':work['atoms'][0]['document_type']},TableMap,version,policy,call,audits)
        except ValueError as exc:
            if str(exc)=='MODEL_OUTPUT_MALFORMED': mapping=None
            elif str(exc)=='MODEL_OUTPUT_TRUNCATED': mapping={'truncated':True}
            else: raise
        if mapping is not None and mapping.get('series'):
            # An identical series listed twice would emit every row twice.
            mapping['series']=list({encode(x):x for x in mapping['series']}.values())
        if mapping is None or not mapping.get('truncated'):
            cache[sig]=mapping if mapping is not None and _mapping_valid(mapping,header) else {'invalid':True}
    mapping=cache[sig] if sig in cache else mapping
    facts=[]; outcomes=[]; semantic=[]; supplemental=set()
    temperature_fallback=set(); temperature_owned=set(); declined_temperature_columns={}
    invalid=mapping.get('invalid',False)
    truncated=mapping.get('truncated',False)
    atoms={a['atom_id']:a for a in work['atoms']}
    for a in work['atoms']:
        if a.get('continuation_of'): continue
        parts=[a]+[atoms[aid] for aid in a.get('continuation_ids',[])]
        cells=[' '.join(p['cells'][i] for p in parts if p['cells'][i]) for i in range(len(a['cells']))]
        if a.get('header_no_fact') or cells==header:
            outcomes.append({'atom_id':a['atom_id'],'status':'no_fact'}); continue
        if not any(cells):
            outcomes.append({'atom_id':a['atom_id'],'status':'no_fact'}); continue
        if invalid or truncated or not a.get('rule_aligned',False) or not mapping['series'] or re.search(r'(报告(?:编号|时间|日期)|标本号|采样时间)[:：]',a['text']):
            if temperature is not None and not a.get('rule_aligned',False):
                temperature_fallback.add(a['atom_id'])
            semantic.append(a); continue
        produced=False; empty_series=0
        for series in mapping['series']:
            fields={k:' '.join(cells[i] for i in indices(col) if cells[i]) for k,col in series['columns'].items() if any(cells[i] for i in indices(col))}
            keys=PLACEHOLDER_KEYS.get(series['dimension'],())
            if keys and all(is_placeholder(fields.get(k),series['dimension']) for k in keys):
                empty_series+=1; continue
            fields={k:v for k,v in fields.items() if not is_placeholder(v,series['dimension'])}
            fields.update(series['constants'])
            if (a['document_type']=='护理记录' and temperature is None and
                    series['dimension']=='vital_sign' and
                    temperature_header(series['constants'].get('name','')) is not None):
                # A model-proposed wide axis cannot resolve duplicate labels,
                # missing time axes or site ambiguity into host ownership.
                temperature_fallback.add(a['atom_id'])
                declined_temperature_columns.setdefault(a['atom_id'],set()).update(
                    i for col in series['columns'].values() for i in indices(col))
                continue
            direct_temperature=(temperature is not None and series['dimension']=='vital_sign'
                and series['constants'].get('name')=='体温' and series['columns'].get('value')==temperature)
            if direct_temperature:
                measurement=temperature_cell(cells[temperature],header[temperature])
                if (measurement is None or temperature in a.get('merged_columns',[]) or
                        series['columns']['time'] in a.get('merged_columns',[])):
                    temperature_fallback.add(a['atom_id'])
                    continue
                fields.update(measurement)
            from app.services.patient_record_fact_table_rules import composite_homepage
            if (series['dimension']=='diagnosis' and series['columns']=={'name':0}
                    and composite_homepage(header,a['document_type'])):
                fields['name']=re.sub(r'^(?:主要诊断|其他诊断)\s*[:：]\s*','',fields.get('name',''))
                if is_placeholder(fields['name'],'diagnosis'):
                    empty_series+=1; continue
            composite_condition=(series['dimension']=='basic_info' and series['columns']=={'value':1}
                and composite_homepage(header,a['document_type']))
            if composite_condition and fields.get('value') and not re.fullmatch(r'[12349]',fields['value']):
                semantic.append(a); break
            if series['dimension']=='lab_result':
                from app.services.patient_record_fact_text_rules import restore_lab_qualifier
                restore_lab_qualifier(fields,a['text'])
            from app.services.patient_record_terminology import restore
            lexical_unclear=enrich_cells(series['dimension'],fields,restore(a.get('terminology_context')))
            if direct_temperature:
                lexical_unclear=lexical_unclear or not fields.get('unit') or not fields.get('time') or normalize(fields)[1].get('time')=='unknown'
            if series['dimension']=='lab_result':
                for key,value in a.get('report_fields',{}).items(): fields.setdefault(key,value)
            required={k for k,v in SCHEMAS[series['dimension']].model_fields.items() if v.is_required()}
            if not required.issubset(fields) or (series['dimension']=='billing' and
                    not (fields.get('quantity') or fields.get('amount'))):
                if series['dimension']=='vital_sign' and not fields.get('value'): continue
                semantic.append(a); break
            facts.append({'atom_id':a['atom_id'],'unit_id':a['unit_id'],'page_no':a['page_no'],'row_no':a['row_no'],
                'dimension':series['dimension'],'uncertain':lexical_unclear or a.get('layout_review',False),'field_columns':{k:indices(v) for k,v in series['columns'].items()},'excerpt':a.get('context_text',a['text']) if series['constants'] or a.get('report_fields') else a['text'],'fields':fields,'field_spans':fields,
                'combination_unclear':series['dimension']=='medication_order' and
                    bool(fields.get('combination') or any(symbol in part['text'] for part in parts for symbol in '┐┘┌└│¬')) and not a.get('combination_group')})
            if composite_condition:
                # The name is a label proven by the exact composite header,
                # not a contiguous value span. Use the existing label gate;
                # the value remains bound to this physical row and column.
                facts[-1]['field_spans']={k:v for k,v in fields.items() if k!='name'}
                facts[-1]['uncertain']=True
            if direct_temperature:
                temperature_owned.add(a['atom_id'])
                facts[-1]['field_columns']['name']=[temperature]
                if fields.get('unit'): facts[-1]['field_columns']['unit']=[temperature]
            if len(parts)>1:
                candidate=facts[-1]
                spans=[{} for _ in parts]
                for key,value in fields.items():
                    for i,part in enumerate(parts):
                        allowed=part['text']+(' '+part.get('header_text','') if key in {'name','unit'} else '')
                        if ws(value) in ws(allowed): spans[i][key]=value; break
                candidate['field_spans']=spans[0]
                candidate['additional_sources']=[{**{k:part[k] for k in ('atom_id','unit_id','page_no','row_no')},
                    'excerpt':part['text'],'field_spans':spans[i]} for i,part in enumerate(parts[1:],1)]
            produced=True
        else:
            if produced:
                if any(cells[i] for i in mapping['semantic_columns']) or a['atom_id'] in temperature_fallback:
                    semantic.append(a); supplemental.add(a['atom_id'])
                else: outcomes.append({'atom_id':a['atom_id'],'status':'extracted'})
            elif empty_series==len(mapping['series']) and not any(not is_placeholder(cells[i]) for i in mapping['semantic_columns']) and a['atom_id'] not in temperature_fallback:
                outcomes.append({'atom_id':a['atom_id'],'status':'no_fact'})
            else: semantic.append(a)
        if len(parts)>1:
            outcomes.extend({'atom_id':p['atom_id'],'status':'extracted' if produced else 'needs_review'} for p in parts[1:])
    if invalid:
        for a in semantic:
            result=_extract_adaptive([a],version,policy,call,audits)
            facts+=result['facts']; outcomes+=result['outcomes']
        return {'facts':facts,'outcomes':outcomes,'mapping_invalid':True}
    if truncated:
        if semantic:
            result=_extract_adaptive(semantic,version,policy,call,audits)
            facts+=result['facts']; outcomes+=result['outcomes']
        return {'facts':facts,'outcomes':outcomes,'mapping_truncated':True}
    if semantic:
        unique={a['atom_id']:a for a in semantic}
        inputs=[{**a,'text':' '.join(a['cells'][i] for i in sorted(set(mapping['semantic_columns'])|
                    ({temperature} if aid in temperature_fallback and temperature is not None else set())|
                    declined_temperature_columns.get(aid,set())))} if aid in supplemental else a for aid,a in unique.items()]
        result=_extract_adaptive(inputs,version,policy,call,audits)
        kept=[]; rejected=set()
        for c in result['facts']:
            if (c['atom_id'] in temperature_owned and c['dimension']=='vital_sign'
                    and temperature_header(c['fields'].get('name') or '') is not None):
                rejected.add(c['atom_id']); continue
            if c['atom_id'] in supplemental:
                # A supplement may only use the semantic columns; drop just that fact
                # (never the row's rule-copied values) and flag the row for review.
                allowed=next(a['text'] for a in inputs if a['atom_id']==c['atom_id'])
                if any(v and ws(v) not in ws(allowed) for v in c['fields'].values()):
                    rejected.add(c['atom_id']); continue
            else: c['uncertain']=True
            kept.append(c)
        facts=[c for c in facts if c['atom_id'] not in unique or c['atom_id'] in supplemental]+kept
        outcomes += [{**o,'status':'needs_review'} if o['atom_id'] in rejected or
                        (o['atom_id'] in temperature_owned and o['status']=='failed') or
                        (o['atom_id'] in temperature_fallback and o['status'] in {'no_fact','extracted'})
                     else {**o,'status':'extracted'} if o['atom_id'] in supplemental and o['status']=='no_fact' else o
                     for o in result['outcomes']]
    return {'facts':facts,'outcomes':outcomes}

def _grouped(work,cache,version,policy,call):
    groups=[(task,tuple(d for d in dimensions if d in work.get('narrative_dimensions',dimensions)))
            for task,dimensions in FACT_GROUPS]
    results=[]
    for task,dimensions in groups:
        if not dimensions:continue
        saved=work.get('_narrative_group_results',{})
        result=saved.get(task)
        if result is None:
            result=advance(work,cache,version,policy,call,_task=task)
            checkpoint=work.get('_narrative_group_checkpoint')
            if checkpoint:checkpoint(task,result)
        results.append((dimensions,result))
    outcomes=[]
    for index,a in enumerate(work['atoms']):
        receipts=[(dims,result['outcomes'][index]) for dims,result in results]
        gaps=[{'dimensions':list(dims),'reason_code':o['reason_code'] or 'COVERAGE_MISSING'}
              for dims,o in receipts if o['status']=='failed' or (o['status']=='needs_review' and o['reason_code'])]
        states={o['status'] for _,o in receipts}
        has_fact=any(any(src['atom_id']==a['atom_id'] for src in fact['sources'])
                     for _,r in results for fact in r['facts'])
        status=('needs_review' if gaps or 'needs_review' in states else 'extracted') if has_fact else (
            'no_fact' if states=={'no_fact'} else 'needs_review' if 'needs_review' in states else 'failed')
        outcomes.append({**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},
            'status':status,'reason_code':gaps[0]['reason_code'] if gaps else next((o['reason_code'] for _,o in receipts if o['reason_code']),None),'dimension_gaps':gaps})
    return {'status':'failed' if any(o['status']=='failed' for o in outcomes) else 'complete',
            'facts':[fact for _,r in results for fact in r['facts']], 'outcomes':outcomes,
            'audits':[audit for _,r in results for audit in r['audits']],
            'excluded_facts':[x for _,r in results for x in r.get('excluded_facts',[])],
            'recovery_attempts':[{'dimensions':list(dims),**attempt}
                for dims,r in results for attempt in r.get('recovery_attempts',[])],
            'item_outcomes':[item for _,r in results for item in r.get('item_outcomes',[])],
            # Do not overwrite another group's verified facts with a later
            # whole-work retry. Publish its explicit dimension gaps instead.
            'retryable':not any(r['facts'] for _,r in results) and any(r.get('retryable',False) for _,r in results)}


# Missing coverage already gets one targeted follow-up in _extract_adaptive.
RECOVERY_ERRORS = {'COVERAGE_INVALID','FACT_SCHEMA_INVALID','WRONG_DIMENSION',
                   'FIELD_NOT_IN_EXCERPT','EXCERPT_NOT_SUBSTRING','SOURCE_MEMBERSHIP_INVALID'}
RECOVERY_WINDOW = 10


def advance(work,cache,version,policy,call,*,_task=None):
    if work.get('kind') in ('his_mapping','his_deferred'):
        from app.services.patient_record_his_mapping import advance as advance_his
        return advance_his(work)
    # Model retries may narrow atoms, but evidence checks never narrow their
    # source universe. This is runtime-only context, not part of model input.
    work={**work,'_source_atoms':work.get('_source_atoms',work['atoms'])}
    result=_advance_with_recovery(work,cache,version,policy,call,_task=_task)
    if work['kind'] in {'text','table'} and not (work['kind']=='text' and _task is None):
        from app.services.patient_record_fact_items import check_items
        dimensions=dict(FACT_GROUPS).get(_task)
        if dimensions and 'narrative_dimensions' in work:
            dimensions=tuple(d for d in dimensions if d in work['narrative_dimensions'])
        result=check_items(work,result,dimensions)
    return result


def _advance_with_recovery(work,cache,version,policy,call,*,_task=None):
    if work['kind']=='text' and _task is None:
        return _grouped(work,cache,version,policy,call)
    result=_advance_once(work,cache,version,policy,call,_task=_task)
    if work['kind'] not in {'text','table'}:
        return result
    failed={o['atom_id'] for o in result['outcomes'] if not o.get('correction_attempted') and
            (o['reason_code'] in RECOVERY_ERRORS or
             (o['reason_code']=='COVERAGE_MISSING' and o.get('recovery_atom_ids')))}
    if not failed:
        return result
    # Retry only windows touching a rejected unit, once (at most four windows for
    # a normal 40-unit work item). Neighbours provide names/header context.
    # Successful original candidates are never replaced by a later response.
    receipts={o['atom_id']:o for o in result['outcomes']}
    from app.services.patient_record_fact_table_rules import nursing_temperature_column, temperature_header
    atoms_by_id={a['atom_id']:a for a in work['atoms']}
    temperature_owners={c['atom_id'] for c in result['facts'] if work['kind']=='table' and
        c['dimension']=='vital_sign' and c['fields']['name']=='体温' and
        c.get('field_columns',{}).get('value')==[nursing_temperature_column(
            atoms_by_id[c['atom_id']].get('header_columns',[]),atoms_by_id[c['atom_id']]['document_type'])]}
    attempts=[]
    for start in range(0,len(work['atoms']),RECOVERY_WINDOW):
        atoms=work['atoms'][start:start+RECOVERY_WINDOW]
        target=failed & {a['atom_id'] for a in atoms}
        if not target: continue
        needed={aid for target_id in target for aid in receipts[target_id].get('recovery_atom_ids',[])}
        if needed:
            # Include the candidate's actual source set even across the old
            # arbitrary ten-atom boundary. Never borrow a neighbouring report.
            primaries=[a for a in atoms if a['atom_id'] in target]
            extra=[a for a in work['atoms'] if a['atom_id'] in needed and any(
                a['document_id']==p['document_id'] and a['page_no']==p['page_no'] and
                (not p.get('table_id') or (a.get('table_id')==p['table_id'] and a.get('report_group')==p.get('report_group')))
                for p in primaries)]
            selected={a['atom_id'] for a in atoms+extra}
            atoms=[a for a in work['atoms'] if a['atom_id'] in selected]
        smaller={**work,'kind':'text','atoms':atoms,
                 '_corrections':{aid:receipts[aid] for aid in target},
                 '_source_atoms':work.get('_source_atoms',work['atoms'])}
        retry=_advance_once(smaller,cache,version,policy,call,_task=_task or FACT_EXTRACT_TASK)
        result['audits']+=retry['audits']
        attempts.append({'atom_ids':sorted(target),'input_atom_ids':[a['atom_id'] for a in atoms],
                         'original_reasons':{aid:receipts[aid]['reason_code'] for aid in sorted(target)},
                         'outcomes':retry['outcomes']})
        # Keep multiplicity already present in either validated response, while
        # avoiding duplicates introduced by re-reading a successful neighbour.
        def key(c): return encode([c['fact_id'],c['sources']])
        existing=Counter(key(c) for c in result['facts']); seen=Counter()
        host_owners=[c for c in result['facts'] if 'prose_lab_binding' in c]
        from app.services.patient_record_fact_prose_labs import retry_owned
        for fact in retry['facts']:
            if fact['atom_id'] not in target: continue
            if retry_owned(fact,host_owners,atoms_by_id): continue
            if (fact['atom_id'] in temperature_owners and fact['dimension']=='vital_sign'
                    and temperature_header(fact['fields']['name']) is not None):
                continue
            k=key(fact); seen[k]+=1
            if seen[k]>existing[k]: result['facts'].append(fact)
        for o in retry['outcomes']:
            aid=o['atom_id']
            if aid not in target: continue
            old=receipts[aid]
            if any(c['atom_id']==aid for c in host_owners):
                # The contradictory model receipt remains a visible gap even
                # when its retry says extracted/no_fact. Other facts stay local.
                receipts[aid]={**old,'status':'needs_review','reason_code':'COVERAGE_INVALID'}
                continue
            # A no_fact retry cannot retract an earlier rejected candidate and
            # pretend the gap was resolved. Unreadable stays explicitly failed.
            if o['status'] in {'extracted','needs_review'}:
                receipts[aid]=o
            elif o['status']=='no_fact' and old.get('out_of_group'):
                # Only a proven out-of-group candidate can be retracted as
                # no_fact for this group. Evidence/coverage failures cannot.
                receipts[aid]=o
            elif o['reason_code']=='REPLAY_MISSING':
                receipts[aid]={**old,'reason_code':'REPLAY_MISSING'}
        supported={s['atom_id'] for c in result['facts'] for s in c['sources']}
        for aid,o in receipts.items():
            if aid in supported and o['status'] not in {'extracted','needs_review'}:
                receipts[aid]={**o,'status':'needs_review'}
    result['outcomes']=list(receipts.values())
    result['status']='failed' if any(o['status']=='failed' for o in result['outcomes']) else 'complete'
    result['recovery_attempts']=attempts
    return result


def _advance_once(work,cache,version,policy,call,*,_task=None):
    if work['kind']=='text' and _task is None:
        return _grouped(work,cache,version,policy,call)
    audits=[]
    try:
        if work['kind']=='unreadable':
            return {'status':'complete','facts':[],'audits':[], 'outcomes':[
                {**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},'status':'needs_review',
                 'reason_code':'SOURCE_UNREADABLE'} for a in work['atoms']]}
        if work['kind']=='no_fact':
            return {'status':'complete','facts':[],'audits':[], 'outcomes':[
                {**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},'status':'no_fact',
                 'reason_code':a['no_fact_reason']} for a in work['atoms']]}
        if work['kind'] == 'horizontal':
            from app.services.patient_record_fact_horizontal import candidates
            data = candidates(work)
        else:
            data=_table(work,cache,version,policy,call,audits) if work['kind']=='table' else _extract_adaptive(work['atoms'],version,policy,call,audits,_task or FACT_EXTRACT_TASK,corrections=work.get('_corrections'))
        lookup={a['atom_id']:a for a in work['atoms']}
        source_lookup={a['atom_id']:a for a in work.get('_source_atoms',work['atoms'])}
        # Deterministic assertion evidence can live on a line the model called
        # no_fact (no standalone diagnosis there). Bind it before coverage checks;
        # an explicit failed/unreadable receipt is never promoted.
        from app.services.patient_record_fact_assertions import protect
        data['facts']=[protect(c,lookup[c['atom_id']],source_lookup) if c['atom_id'] in lookup else c for c in data['facts']]
        assertion_sources={x['atom_id'] for c in data['facts'] for x in c.get('additional_sources',[])
                           if x.get('field_spans',{}).get('assertion')==c['fields'].get('assertion')
                           and x.get('field_spans',{}).get('assertion')}
        for o in data['outcomes']:
            if o['atom_id'] in assertion_sources and o['status']=='no_fact':o['status']='extracted'
        counts=Counter(o['atom_id'] for o in data['outcomes'])
        if any(k not in lookup or v!=1 for k,v in counts.items()) or any(c['atom_id'] not in lookup for c in data['facts']): raise ValueError('COVERAGE_INVALID')
        receipts={o['atom_id']:o for o in data['outcomes']}
        statuses={aid:o['status'] for aid,o in receipts.items()}; facts=[]; outcomes=[]
        validated={}; errors={}; out_of_group=set()
        for index,c in enumerate(data['facts']):
            try:
                host_binding=data.get('host_prose_labs',{}).get(digest([c['atom_id'],c['fields']]))
                validated[index]=validate_fact(c,lookup[c['atom_id']],source_lookup,host_binding=host_binding) if host_binding else validate_fact(c,lookup[c['atom_id']],source_lookup)
                if host_binding:
                    validated[index]['prose_lab_binding']=host_binding
                if _task in dict(FACT_GROUPS) and validated[index]['dimension'] not in dict(FACT_GROUPS)[_task]:
                    out_of_group.add(index)
                    raise ValueError('WRONG_DIMENSION')
            except ValueError as exc: errors[index]=safe_error(exc)
        excluded={i for i,c in validated.items() if not_counted(c,lookup[c['atom_id']])}
        for aid,a in lookup.items():
            indices=[i for i,c in enumerate(data['facts']) if c['atom_id']==aid or any(x['atom_id']==aid for x in c.get('additional_sources',[]))]
            candidates=[data['facts'][i] for i in indices]; accepted=[]; code=None; partial=None
            try:
                if aid not in statuses: raise ValueError('COVERAGE_MISSING')
                if statuses[aid]=='no_fact' and candidates: raise ValueError('COVERAGE_INVALID')
                if statuses[aid]=='extracted' and not candidates: raise ValueError('COVERAGE_MISSING')
                if statuses[aid]=='failed': raise ValueError(receipts[aid].get('reason_code') or 'FACT_STEP_FAILED')
                # Drop only the facts that fail the gate; the unit's verified facts stay,
                # flagged for review. A unit whose every candidate fails is a failure.
                if indices and all(i in errors or i in excluded for i in indices) and any(i in errors for i in indices):
                    raise ValueError(next(errors[i] for i in indices if i in errors))
                partial=next((errors[i] for i in indices if i in errors),None)
                valid=[i for i in indices if i not in errors and i not in excluded]
                if any(statuses.get(x['atom_id']) not in {'extracted','needs_review'} for i in valid for x in validated[i]['sources']):
                    raise ValueError('COVERAGE_INVALID')
                accepted=[validated[i] for i in valid]
                if partial:
                    for f in accepted: f['quality']='needs_review'
                if any(statuses.get(x['atom_id'])=='needs_review' for f in accepted for x in f['sources']):
                    for f in accepted: f['quality']='needs_review'
                if statuses[aid]=='needs_review':
                    for c in accepted: c['quality']='needs_review'
            except ValueError as exc: code=safe_error(exc); accepted=[]
            if (data.get('mapping_invalid') or data.get('mapping_truncated')) and a['row_no'] is not None and not a.get('header_no_fact'):
                for c in accepted: c['quality']='needs_review'
                if code is None: code='TABLE_MAPPING_INVALID' if data.get('mapping_invalid') else 'MODEL_OUTPUT_TRUNCATED'
            status='needs_review' if code in {'WRONG_DIMENSION','TABLE_ROW_UNMAPPED'} else 'failed' if code else 'needs_review' if any(c['quality']=='needs_review' for c in accepted) else statuses[aid]
            if not code and receipts.get(aid,{}).get('reason_code')=='COVERAGE_INVALID':
                code='COVERAGE_INVALID'
            if not code and partial: code=partial
            if not code and not accepted and indices and all(i in excluded for i in indices):
                status='no_fact'; code='NOT_COUNTED_BY_RULE'
            if code in {'TABLE_MAPPING_INVALID','MODEL_OUTPUT_TRUNCATED'} and statuses[aid]!='failed':
                status='needs_review' if accepted or statuses[aid]=='needs_review' else statuses[aid]
            if not a['text'].strip() and not ('cells' in a and not any(a['cells'])):
                status='needs_review'; code='SOURCE_UNREADABLE'
            outcomes.append({'atom_id':aid,'status':status,'reason_code':code,'unit_id':a['unit_id'],'page_no':a['page_no'],'row_no':a['row_no'],
                **({'correction_attempted':True} if aid in data.get('corrected_atom_ids',[]) else {}),
                **({'out_of_group':True} if code=='WRONG_DIMENSION' and
                   (receipts.get(aid,{}).get('out_of_group') or (indices and all(i in out_of_group for i in indices))) else {}),
                **({'recovery_atom_ids':receipts[aid]['recovery_atom_ids']} if receipts.get(aid,{}).get('recovery_atom_ids') else {})})
            facts += [f for f in accepted if f['atom_id']==aid]
        final_status={o['atom_id']:o['status'] for o in outcomes}
        facts=[c for c in facts if all(final_status[x['atom_id']] in {'extracted','needs_review'} for x in c['sources'])]
        from app.services.patient_record_fact_aggregates import expand
        facts=expand(facts,source_lookup)
        supported={x['atom_id'] for c in facts for x in c['sources']}
        for o in outcomes:
            if o['status']=='extracted' and o['atom_id'] not in supported:
                o.update(status='failed',reason_code='SOURCE_MEMBERSHIP_INVALID')
        return {'status':'failed' if any(o['status']=='failed' for o in outcomes) else 'complete','facts':facts,'outcomes':outcomes,'audits':audits,
                'excluded_facts':[{'atom_id':validated[i]['atom_id'],'dimension':validated[i]['dimension'],
                    'fields':validated[i]['fields'],'status':'no_fact','reason_code':'NOT_COUNTED_BY_RULE'}
                    for i in sorted(excluded)]}
    except Exception as exc:
        if find_quota_error(exc): raise find_quota_error(exc)
        code=safe_error(exc)
        if code in CONFIG_ERRORS: raise ValueError(code) from exc
        return {'status':'failed','retryable':code in {'FACT_STEP_FAILED','MODEL_FALLBACK_REJECTED'},
            'facts':[],'audits':audits,'outcomes':[
            {**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},'status':'failed','reason_code':code} for a in work['atoms']]}

def coverage(work,results):
    expected=[a['atom_id'] for w in work for a in w['atoms']]
    actual=[o['atom_id'] for r in results for o in r['outcomes']]
    if len(set(expected))!=len(expected) or Counter(expected)!=Counter(actual) or any(
            o['status'] not in TERMINAL for r in results for o in r['outcomes']): raise ValueError('COVERAGE_INVALID')
    counts=Counter(o['status'] for r in results for o in r['outcomes'])
    units={}
    rank={'no_fact':0,'extracted':1,'needs_review':2,'failed':3}
    atoms={a['atom_id']:a for w in work for a in w['atoms']}
    for r in results:
        for o in r['outcomes']:
            for uid in atoms[o['atom_id']].get('owned_unit_ids',[o['unit_id']]):
                old=units.get(uid,'no_fact')
                units[uid]=max((old,o['status']),key=rank.get)
    return {'total':len(expected),'accounted':len(actual),'uncovered':0,'units':units,**dict(counts)}
