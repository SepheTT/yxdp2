"""Deterministic HIS facts. Literal field bindings; absence never becomes a raw value."""
from __future__ import annotations
import re
from collections import defaultdict
from app.services.patient_record_fact_schema import SCHEMAS

VERSION = 'mda-structured-facts/v2'
NARRATIVE = {'ADMISSION_RECORD', 'COURSE_RECORD', 'DISCHARGE_RECORD', 'ULTRASOUND_REPORT'}
MISSING = {'', '-', '--', '未记录', '不详', 'null', 'None'}


def span(text, start, end, pointer=None):
    return dict(detail_start=start, detail_end=end, excerpt=text[start:end], raw_value=text[start:end], json_pointer=pointer)


def labelled(detail, label, *, keep_placeholders=False):
    text=detail['data_content']
    # Cover templates put several labelled columns on one line.
    ending=r'(?=\n|$)' if detail['data_source']=='LABORATORY_REPORT' else r'(?=\s+[A-Za-z\u4e00-\u9fff][^\s:：]{0,14}[:：]|\n|$)'
    pattern=r'(?:^|[\s#])'+re.escape(label)+r'\s*[:：][ \t]*([^\n]*?)'+ending
    matches=list(re.finditer(pattern,text,re.M))
    if len(matches)!=1: return None
    m=matches[0]; value=m[1].strip()
    if not value or (not keep_placeholders and value in MISSING): return None
    start=m.start(1)+len(m[1])-len(m[1].lstrip())
    return value,span(text,start,start+len(value))


def json_field(detail, key, labels=(), *, container=None, keep_placeholders=False):
    raw=detail.get('data_json') or {}; value=raw.get(key)
    if value is None or isinstance(value,(dict,list,bool)): return None
    if not str(value).strip() or (not keep_placeholders and str(value).strip() in MISSING): return None
    value=str(value); text=detail['data_content']
    # SUMMARY's body is the original JSON, including numeric weight/height.
    pattern=r'"'+re.escape(key)+r'"\s*:\s*(?:"(?P<string>[^"\n]*)"|(?P<number>-?\d+(?:\.\d+)?))'
    matches=list(re.finditer(pattern,text))
    if len(matches)==1:
        m=matches[0]; group='string' if m['string'] is not None else 'number'
        if m[group]==value:return value,span(text,m.start(group),m.end(group),'/'+key)
    for label in labels:
        found=labelled(detail,label,keep_placeholders=keep_placeholders)
        if not found:continue
        body,binding=found
        if container:
            # LAB_ITEM renders its primary name before the parenthesized raw
            # alias (often the same name with a star). That duplicate token is
            # not a second field; bind the explicit primary title prefix.
            if key=='item_name' and (body==value or body.startswith(value+' (')):
                start=binding['detail_start']
                return value,span(text,start,start+len(value),'/'+key)
            if key=='item_value' and (body==value or body.startswith(value+' ')):
                start=binding['detail_start']
                return value,span(text,start,start+len(value),'/'+key)
            if key=='item_unit':
                primary=str(raw.get('item_value') or '')+' '+value
                if body==primary or body.startswith(primary+' '):
                    start=binding['detail_start']+len(primary)-len(value)
                    return value,span(text,start,start+len(value),'/'+key)
            # Match a token in a known labelled value, never elsewhere in the detail.
            matches=list(re.finditer(r'(?<![\w.])'+re.escape(value)+r'(?![\w.])',body))
            if len(matches)==1:
                m=matches[0];start=binding['detail_start']+m.start()
                return value,span(text,start,start+len(value),'/'+key)
        elif body==value:return value,{**binding,'json_pointer':'/'+key}
    return None


def candidate(dimension, bindings, *, constants=None, required=(), extra=None):
    fields={k:v[0] for k,v in bindings.items() if v}
    fields.update(constants or {})
    missing={k:'missing' for k in required if k not in fields}
    return dict(dimension=dimension,fields=fields,bindings={k:[v[1]] for k,v in bindings.items() if v},
                missing_fields=missing,extra=extra or {})


def cover_diagnosis_bindings(text, start, end, *, keep_placeholders=False):
    value = text[start:end].strip(' #\t')
    value = re.sub(r'\s+(?:有|无|未特指|不适用|临床未确定)$', '', value)
    if not value or (not keep_placeholders and value in MISSING) or value.startswith(('疾病编码', '入院病情')):
        return {}
    code = re.search(r'\s+([A-Z]\d{2}(?:\.[A-Za-z0-9]+)?)$', value)
    name = value[:code.start()].rstrip() if code else value
    offset = text.find(name, start, end)
    if offset < 0:
        return {}
    bindings = {'name': (name, span(text, offset, offset + len(name)))}
    if code:
        bindings['code'] = (code[1], span(text, offset + code.start(1), offset + code.end(1)))
    return bindings


def map_detail(detail):
    text=detail['data_content']; source=detail['data_source']; typ=detail['data_type']; out=[]
    if source=='LABORATORY_REPORT' and typ=='LAB_ITEM':
        spec={'name':('item_name',('## 检验项目','检验项目')), 'result':('item_value',('检验结果',)),
              'unit':('item_unit',('检验结果',)), 'reference_range':('reference_range',('参考范围',)),
              'abnormal_flag':('abnormal_flag',('检验结果',)), 'report_time':('report_time',('报告时间',)),
              'sampling_time':('sampling_time',('采样时间','采集时间')), 'report_id':('order_id',('报告编号',))}
        bindings={k:json_field(detail,key,labels,container=k in {'name','result','unit','abnormal_flag'}) for k,(key,labels) in spec.items()}
        # test_time says 检验时间, not sampling time. Preserve that distinction.
        test=json_field(detail,'test_time',('检验时间',))
        item=candidate('lab_result',bindings,required=spec,extra={'test_time':test[0] if test else None,
            'test_time_source':test[1] if test else None})
        unbound={}
        raw=detail.get('data_json') or {}
        for key in item['missing_fields']:
            value=raw.get(spec[key][0])
            if isinstance(value,(str,int,float)) and str(value).strip() not in MISSING:
                item['missing_fields'][key]='source_unbound'
                unbound[key]=str(value)
        if unbound:item['extra']['unbound_fields']=unbound
        # An incomplete laboratory row is still a report item, with explicit
        # gaps. Never omit a row merely because its result cannot be bound.
        item['fields'].setdefault('name','缺')
        item['fields'].setdefault('result','缺')
        out.append(item)
    if source in ('SUMMARY','CASE_INFO') or typ=='CASE_INFO':
        for key,name in [('weight','体重'),('height','身高')]:
            value=json_field(detail,key)
            bindings={'value':value}
            item=candidate('vital_sign',bindings,constants={'name':name},required=('value','unit','time'),
                           extra={'unit_basis':'source_does_not_specify_unit'})
            if not value:item['fields']['value']='缺'
            out.append(item)
        for key,name in [('age','年龄'),('gender','性别')]:
            value=json_field(detail,key)
            if value:out.append(candidate('basic_info',{'value':value},constants={'name':name}))
        value=json_field(detail,'diagnosis')
        if value:out.append(candidate('diagnosis',{'name':value},constants={'category':'摘要诊断'}))
    if source=='CASE_COVER':
        # The ICD column may wrap away from the diagnosis label. Only bind an
        # adjacent, explicit code; never attach a remote code by global search.
        for label in ('主要诊断','其他诊断','门（急）诊诊断','病理诊断'):
            pattern=r'(?m)^[ \t#]*'+re.escape(label)+r'\s*[:：][ \t]*([^\n]*)'
            for heading in re.finditer(pattern,text):
                # Only the 其他诊断 section owns following unlabelled diagnosis rows.
                end=heading.end()
                if label=='其他诊断':
                    boundary=re.search(r'(?m)^[ \t#]*[^\n:：]{1,25}[:：]|手术及操作|疾病编码|病理号',text[end:])
                    end=end+boundary.start() if boundary else end
                for m in re.finditer(r'[^\n]+',text[heading.start(1):end]):
                    start = heading.start(1) + m.start()
                    bindings = cover_diagnosis_bindings(text, start, start + len(m[0]))
                    if bindings:
                        out.append(candidate('diagnosis', bindings, constants={'category': label}, required=('code',)))
        allergy=labelled(detail,'药物过敏'); drug=labelled(detail,'过敏药物')
        item=candidate('basic_info',{'value':allergy},constants={'name':'药物过敏'},required=('value',),
                       extra={'allergen':drug[0] if drug else None,'allergen_source':drug[1] if drug else None})
        if not allergy:item['fields']['value']='缺'
        # 有 without named allergen is explicitly incomplete. 无 is recorded absence.
        if allergy and allergy[0]=='有' and not drug:item['missing_fields']['allergen']='missing'
        out.append(item)
        out.extend(procedures(detail))
    if source in NARRATIVE:
        # Keep prose as navigable original narrative, not inferred clinical assertions.
        from app.services.patient_record_snapshots import segments
        names={'ADMISSION_RECORD':'入院记录','COURSE_RECORD':'病程记录','DISCHARGE_RECORD':'出院记录','ULTRASOUND_REPORT':'超声报告'}
        for start,end,value in segments(text):
            if value.strip():out.append(candidate('basic_info',{'value':(value,span(text,start,end,'/content'))},
                constants={'name':names[source]+' · '+typ},extra={'narrative_only':True}))
        # Explicit diagnosis headings; no inference from a symptom or differential.
        for m in re.finditer(r'(?m)^[ \t#]*(初步诊断|入院诊断|出院诊断|诊断)\s*[:：][ \t]*([^\n]*(?:\n(?![ \t#]*[^\n:：]{1,15}[:：])[^\n]+)?)',text):
            value=m[2].strip();value=re.sub(r'^[#\s]+','',value)
            if not value or value in MISSING:continue
            start=text.find(value,m.start(2),m.end(2))
            if start>=0:out.append(candidate('diagnosis',{'name':(value,span(text,start,start+len(value),'/content'))},constants={'category':m[1]}))
        for m in re.finditer(r'(体重|身高)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(kg|KG|公斤|千克|cm|CM|厘米)',text):
            out.append(candidate('vital_sign',{'value':(m[2],span(text,m.start(2),m.end(2),'/content')),
                'unit':(m[3],span(text,m.start(3),m.end(3),'/content'))},constants={'name':m[1]},required=('time',)))
    return out


def procedures(detail):
    text=detail['data_content']; lines=list(re.finditer(r'(?m)^.*$',text));out=[]
    # Require a surgery-table heading: dates elsewhere on the cover are not operations.
    headings=list(re.finditer(r'手术及操作名称',text))
    if not headings:return out
    start=headings[0].start()
    for index,line in enumerate(lines):
        if line.start()<start:continue
        m=re.match(r'[ \t#]*(20\d{2}-\d{2}-\d{2})\s+(.+?)(?=\s+\d级|$)',line[0])
        if not m:continue
        name=m[2].strip();
        if name.startswith('日期 '):name=name[3:].lstrip()
        name_start=line.start()+line[0].find(name,m.start(2))
        bindings={'date':(m[1],span(text,line.start()+m.start(1),line.start()+m.end(1))),
            'name':(name,span(text,name_start,name_start+len(name)))}
        item=candidate('procedure',bindings,constants={'assertion':'病案首页手术及操作'},required=('date','incision_class','healing_grade','anesthesia'))
        # OCR/PDF line wrap after row metadata is retained with separate literal fragments.
        for next_line in lines[index+1:index+5]:
            v=next_line[0].strip(' #\t')
            if not v:continue
            if v.endswith(' 手术') and v!='手术' and not re.search(r'\d{4}-|\d级|[:：]',v):
                continuation=v[:-3].strip();a=next_line.start()+next_line[0].find(continuation)
                item['fields']['name']+=continuation
                item['bindings']['name'].append(span(text,a,a+len(continuation)))
            break
        cut=re.search(r'(?<![A-Za-zⅠⅡⅢ])([ⅠⅡⅢIV123]+)[/／]([甲乙丙])',line[0])
        extras={}
        if cut:
            for key,g in [('incision_class',1),('healing_grade',2)]:
                extras[key]=cut[g];item['bindings'][key]=[span(text,line.start()+cut.start(g),line.start()+cut.end(g))];item['missing_fields'].pop(key,None)
            # Anesthesia is the next token after incision/healing, before staff names.
            anesthesia=re.match(r'\s*(静吸复合|吸入麻醉|全身麻醉|局部麻醉|椎管内麻醉|全麻|局麻|特殊方法|神经阻滞|其他)',line[0][cut.end():])
            if anesthesia:
                a=line.start()+cut.end()+anesthesia.start(1);extras['anesthesia']=anesthesia[1]
                item['bindings']['anesthesia']=[span(text,a,a+len(anesthesia[1]))];item['missing_fields'].pop('anesthesia',None)
        item['extra'].update(extras)
        if extras:item['fields']['details']='；'.join({'incision_class':'切口类别','healing_grade':'愈合等级','anesthesia':'麻醉方式'}[k]+'：'+v for k,v in extras.items())
        # Missing cells on an orphaned wrapped metadata line remain missing; no guess.
        out.append(item)
    return out


def emit(work, item):
    from app.services import patient_record_facts as facts
    atoms=work['atoms'];detail=work['detail'];sources=[]
    for key in ('allergen','test_time'):
        if item['extra'].get(key+'_source'):item['bindings'][key]=[item['extra'][key+'_source']]
    fields=SCHEMAS[item['dimension']].model_validate(item['fields']).model_dump(exclude_none=True)
    for a in atoms:
        loc=a['locator'];spans={};bindings={}
        for key, fragments in item['bindings'].items():
            refs=[]
            for f in fragments:
                start=max(f['detail_start'],loc['detail_start']);end=min(f['detail_end'],loc['detail_end'])
                if start>=end:continue
                refs.append({**f,'detail_start':start,'detail_end':end,'excerpt':detail['data_content'][start:end],
                    'locator':{**loc,'start':start-loc['detail_start'],'end':end-loc['detail_start'],'detail_start':start,'detail_end':end}})
            if refs:spans[key]=''.join(r['excerpt'] for r in refs);bindings[key]=refs
        if not bindings and item['bindings']:continue
        sources.append({**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no','document_id','document_type','table_id','start','end')},
            'locator':loc,'excerpt':a['text'],'field_spans':spans,'field_sources':bindings,'content_hash':facts.digest(a['text']),
            'can_highlight':True,'coordinates':{},'source_role':'narrative_mention' if item['extra'].get('narrative_only') else 'structured_record',
            'detail_no':detail['source_order']+1,'date_raw':detail.get('visit_date'),'citation_eligible':False})
        if not item['bindings']:break  # One source proves where absence was inspected.
    if not sources:return None
    return dict(fact_id=facts.digest([detail['id'],fields,item['extra']]),dimension=item['dimension'],fields=fields,
        field_columns={},normalized={},time_precision={},quality='needs_review' if item['missing_fields'] else 'confirmed',
        missing_fields=item['missing_fields'],his_metadata=item['extra'],combination_unclear=False,combination_group=None,
        atom_id=atoms[0]['atom_id'],source=sources[0],sources=sources,report_group=atoms[0]['atom_id'],his_mapping=VERSION)


def temporary_duplicates(details):
    """Exact export-row duplicates only; preserve source rows and each source locator.

    Same content AND semantic JSON AND visit date/type. A distinct order_id never
    collapses. Transport id/day_number/keywords/content do not identify an order.
    Long-term and daily rows never participate.
    """
    from app.services.patient_record_facts import digest
    seen={};duplicates={}
    for d in details:
        if d['data_source']!='TEMPORARY_ORDER' or d['data_type'] not in ('MEDICATION','TREATMENT') or d.get('decode_status')!='decoded_object':continue
        raw={k:v for k,v in d['data_json'].items() if k not in {'id','day_number','keywords','content'}}
        key=digest([d['data_type'],d.get('visit_date'),d['data_content'],raw])
        if key in seen:duplicates[d['id']]=seen[key]
        else:seen[key]=d['id']
    return duplicates
