"""Literal form fields and locally bounded narrative context. No gold/sample keys."""
import re

DATE = r'\d{4}[-年/.]\d{1,2}[-月/.]\d{1,2}日?(?:\s+\d{1,2}[:：]\d{2}(?::\d{2})?)?'
FORM_LABELS = ('是否有出院31天内再住院计划','是否有出院31天内再入院计划','是否为日间手术',
    '组织机构代码','医疗付费方式','新生儿出生体重','新生儿入院体重','身份证件类型','工作单位及地址',
    '门(急)诊诊断','门（急）诊诊断','疾病编码','转科科别','有创呼吸机使用时间','死亡患者尸检','联系人姓名','入院科别','出院科别','入院时间','出院时间','实际住院',
    '出生日期','户口地址','药物过敏','过敏药物','病案质量','入院途径','入径情况','完成情况','变异情况',
    '离院方式','医疗机构','机构代码','健康卡号','身份证号','出生地','现住址','籍贯','民族','职业',
    '性别','年龄','国籍','婚姻','门诊号','病案号','病房','电话','邮编','关系','地址','血型','Rh','RH','最高诊断依据')
LABEL = re.compile('|'.join(map(re.escape, sorted(FORM_LABELS,key=len,reverse=True))))
CODE_LABELS={'性别','婚姻','药物过敏','死亡患者尸检','病案质量','血型','Rh','RH','入院途径',
             '入径情况','完成情况','变异情况','离院方式','是否为日间手术','是否有出院31天内再入院计划','是否有出院31天内再住院计划'}
SIGNATURE = re.compile(r'^(?:.*签[名字]|签字时间|签署时间|质控日期|科主任|医疗组长|(?:主任\(副主任\)|主任（副主任）|主治|治|住院|进修|实习|质控|麻醉)医师|责任护士|质控护士|编码员)$')


def form_fields(text):
    admission=re.search(r'(?:入院时间|出院时间)[:：]?\s*\d',text)
    matches=[m for m in LABEL.finditer(text) if m.start()==0 or text[m.start()-1].isspace() or text[m.start()-1] in ':：（(' or
             (m.group() in CODE_LABELS and re.match(r'\s*[:：]',text[m.end():])) or
             (admission and m.start()>=admission.start() and m.group() in {'入院科别','出院科别','出院时间','实际住院','病房','转科科别','门(急)诊诊断','门（急）诊诊断','疾病编码'})]; result=[]
    for i,m in enumerate(matches):
        name=m.group()
        if name in {'门(急)诊诊断','门（急）诊诊断','疾病编码'}: continue
        if name=='医疗机构' and text[:m.start()].strip(): continue
        raw=text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)]
        raw=raw.lstrip(' :：').strip()
        if name not in {'出生地','籍贯','户口地址'}: raw=raw.split('\n')[0].strip()
        if m.start() and text[m.start()-1] in '（(' and name!='组织机构代码': continue
        # Parenthetical organization codes and subsequent signatures are boundaries.
        raw=re.split(r'(?:质控医师|科主任|签名)[:：]',raw)[0].strip().rstrip('（(').strip()
        if name=='组织机构代码':raw=raw.rstrip('）)')
        raw=re.split(r'第\s*\d+\s*次(?:住院|入院)',raw)[0].strip()
        if name in CODE_LABELS:
            # Explanations start at a numbered option, sometimes with no space:
            # 入径情况21.是2.否 -> literal selection 2, never option 1.
            option=re.search(r'[1-9][.．、]\s*[^\d]',raw)
            if option: raw=raw[:option.start()].strip()
            selected=re.match(r'^([0-9])(?:\s|$)',raw)
            if selected: raw=selected[1]
            if not raw or re.fullmatch(r'[-/—－\s]+',raw): continue
        if name=='实际住院' and not re.fullmatch(r'\d+\s*天',raw): continue
        if raw and not re.fullmatch(r'[-/—－\s]+(?:克)?',raw):
            result.append({'name':name,'value':raw})
    if '护理级别' in text:
        for m in re.finditer(r'(?<![IVⅠⅡⅢ])((?:特|III|II|I|Ⅲ|Ⅱ|Ⅰ)级护理)\s*(\d+\s*天)',text):
            result.append({'name':m[1],'value':m[2]})
    return result


def restore_lab_qualifier(fields, text):
    """Restore a misplaced suffix from one local literal lab pair, never join values."""
    name = fields.get('name'); result = fields.get('result'); flag = fields.get('abnormal_flag')
    if not all(isinstance(v, str) and v for v in (name, result, flag)):
        return
    if not re.fullmatch(r'[（(]?(?:非)?反应(?:性)?[）)]?', flag.strip()):
        return
    pattern = re.compile(re.escape(name) + r'\s*[:：]?\s*(' + re.escape(result) +
                         r'\s*[（(](?:非)?反应(?:性)?[）)]?)')
    matches = list(pattern.finditer(text))
    if len(matches) != 1 or flag.strip('()（）') not in matches[0][1]:
        return
    fields['result'] = matches[0][1]
    del fields['abnormal_flag']


def annotate_sections(jobs):
    """Only explicit diagnosis headings and numbered continuation lists carry scope."""
    state={}; advice={}
    for job in jobs:
        for a in job['atoms']:
            key=(a['document_id'],a['page_no']); text=a['text']
            heading=re.search(r'出院医嘱|出院建议',text)
            if heading and a.get('row_no') is None:
                advice[key]=True
                a['discharge_advice_section']=True
                a['discharge_advice_start']=heading.end()
            elif advice.get(key) and re.match(r'^\s*\d+[.、]',text) and a.get('row_no') is None:
                a['discharge_advice_section']=True
            elif text.strip():advice.pop(key,None)
            m=re.search(r'(入院诊断|初步诊断|出院诊断|门诊诊断|术前诊断|术后诊断)\s*[:：]',text)
            if m:
                state[key]='入院' if m[1]=='初步诊断' else m[1][:2]
                a['diagnosis_category']=state[key]
                a['diagnosis_section_start']=m.end()
            elif key in state and re.match(r'^\s*\d+[.、]',text):
                a['diagnosis_category']=state[key]
            elif text.strip(): state.pop(key,None)


def enrich_narrative(item, atom):
    fields=item['fields']; dimension=item['dimension'];text=atom['text']
    if (dimension=='medication_order' and atom.get('row_no') is None and
        '费用' not in atom.get('document_type','')):
        # A one-off treatment in prose does not establish a 临时医嘱 class.
        # Preserve only a printed order classification, otherwise use 其他.
        explicit=next((v for v in ('出院带药','长期','临时') if v in atom.get('document_type','')),None)
        if explicit:fields['order_type']=explicit
        elif (fields.get('order_type') in {'长期','临时','出院带药','长期医嘱','临时医嘱','出院带药医嘱'} and
              re.search(r'给予|予以|治疗|化疗',text) and not re.search(r'(长期|临时)医嘱|出院带药',text)):
            fields['order_type']='其他'
    if dimension=='exam_report' and fields.get('name') and fields.get('findings'):
        anchors=list(re.finditer('('+DATE+r')\s*'+re.escape(fields['name'])+r'\s*[:：]\s*',text))
        if len(anchors)==1:
            anchor=anchors[0];tail=text[anchor.end():]
            end=re.search(r'[（(][^()（）]*医院[^()（）]*[）)]',tail)
            if end and not re.search(DATE,tail[:end.start()]):
                body=tail[:end.start()].strip()
                current=re.sub(r'\s+','',fields['findings'])
                if current and (re.sub(r'\s+','',body).startswith(current) or
                                re.sub(r'\s+','',fields['findings']).startswith(re.sub(r'\s+','',body))):
                    fields['findings']=body
                    fields.setdefault('time',anchor[1])
                    report=re.search(r'检查编号[:：]\s*([^\s，,；;）)]+)',end.group())
                    if report:fields.setdefault('report_id',report[1])
    if dimension=='diagnosis':
        # Restrict to the diagnostic list, not diagnoses mentioned earlier in a history.
        if atom.get('diagnosis_category') and fields.get('name') and fields['name'] in text[atom.get('diagnosis_section_start',0):]:
            fields['category']=atom['diagnosis_category']
        name=fields.get('name',''); positions=[m.start() for m in re.finditer(re.escape(name),text)] if name else []
        if len(positions)==1:
            prefix=text[max(0,positions[0]-12):positions[0]]
            assertion=re.search(r'(疑似|考虑|可能|待排|排除|否认)[“"：:\s]*$',prefix)
            if assertion: fields['assertion']=assertion[1]
    if atom.get('row_no') is not None or dimension not in {'lab_result','medication_order'}: return
    name=fields.get('name',''); locations=list(re.finditer(re.escape(name),text)) if name else []
    if len(locations)!=1:return
    start=locations[0].start()
    # Never inherit a separate document timestamp. A date must be in the same
    # sentence, before the item, with a lexical examination/treatment anchor.
    left=max(text.rfind('。',0,start),text.rfind('\n',0,start))+1
    prefix=text[left:start]; dates=list(re.finditer(DATE,prefix))
    if len(dates)!=1:return
    date=dates[0]; tail=prefix[date.end():]
    if dimension=='lab_result' and re.search(r'(分析|检验|检查|肝功|肾功|血常规).*[:：]',tail):
        fields.setdefault('report_time',date.group())
    elif dimension=='medication_order' and re.search(r'(给予|予以|予|使用|口服|注射)',tail):
        fields.setdefault('start_time',date.group())


def repair_items(data, refs, dimensions=None):
    """Add/replace only deterministic labeled fields; preserve semantic candidates."""
    for item in data['facts']:
        if item['ref'] in refs: enrich_narrative(item,refs[item['ref']])
    expanded=[]
    for item in data['facts']:
        name=item['fields'].get('name') or ''
        atom=refs.get(item['ref'],{})
        if (item['dimension']=='medication_order' and atom.get('row_no') is None and
            '+' in name and name in atom.get('text','') and
            all(re.fullmatch(r'[\u4e00-\u9fff]{2,30}',part) for part in name.split('+'))):
            # Dose/route for a combined phrase cannot be assigned to each drug.
            # Only the literal members, combination and shared time/class survive.
            for part in name.split('+'):
                fields={k:v for k,v in item['fields'].items() if k in {'order_type','start_time','stop_time'}}
                expanded.append({**item,'fields':{**fields,'name':part,'combination':name},'uncertain':True})
        else:expanded.append(item)
    data['facts']=expanded
    original_refs={x['ref'] for x in data['facts']}
    for ref,a in refs.items():
        if ref in data['failed'] or ref in data['needs_review'] or (ref in original_refs and ref in data['no_fact']): continue
        generated=[]
        if not dimensions or 'procedure' in dimensions:
            for fields in procedure_fields(a['text'],a['document_type']):
                if not any(x['ref']==ref and x['dimension']=='procedure' and
                           fields['name'] in (x['fields'].get('name') or '')
                           for x in data['facts']):
                    generated.append({'dimension':'procedure','fields':fields})
        if '病案首页' in a['document_type']:
            generated += [{'dimension':'basic_info','fields':v} for v in form_fields(a['text'])]
        if a.get('literal_exam'):
            generated=[{'dimension':'exam_report','fields':a['literal_exam']}]
        if a['document_type']=='检验报告' and a.get('row_no') is None and a.get('method')=='text_layer':
            # A numbered row containing both core fields does not need semantic
            # reconstruction. Do not repair OCR spelling, brackets or flag glyphs.
            m=re.fullmatch(r'\s*\d{1,3}\s+([★*\u4e00-\u9fff][^\n]{1,60}?)\s+([<>≤≥]?[+-]?\d+\.\d+)(?:\s+(.*))?\s*',a['text'])
            if m and not any(x['ref']==ref and x['dimension']=='lab_result' and
                x['fields'].get('name')==m[1] and x['fields'].get('result','').startswith(m[2]) for x in data['facts']):
                generated.append({'dimension':'lab_result','fields':{'name':m[1],'result':m[2]},'uncertain':True})

        if '病案首页' in a['document_type']:
            generated += [{'dimension':'billing','fields':v} for v in billing_fields(a['text'])]
        if dimensions: generated=[x for x in generated if x['dimension'] in dimensions]
        if not generated:continue
        keys={(x['dimension'],x['fields']['name']) for x in generated}
        data['facts']=[x for x in data['facts'] if not (x['ref']==ref and
            ((x['dimension'],x['fields'].get('name')) in keys or (a.get('joined_sources') and x['dimension']=='basic_info') or (a.get('literal_exam') and x['dimension']=='exam_report')))]
        data['facts'] += [{'ref':ref,'additional_sources':[],'uncertain':False,'combination_unclear':False,**x} for x in generated]
        for status in ('no_fact','needs_review','failed'):
            # An explicit failure is not overridden by a rule.
            if status=='failed' and ref in data[status]:
                data['facts']=[x for x in data['facts'] if x['ref']!=ref]
            elif ref in data[status]:data[status].remove(ref)
    return data


def procedure_fields(text, document_type):
    """Literal performed procedures; plans, refusals and negations are excluded."""
    if re.search(r'费用|医嘱|同意',document_type):return []
    result=[]
    for sentence_match in re.finditer(r'[^。；;\n]+[。；;]?',text):
        sentence=sentence_match.group()
        matches=list(re.finditer(r'(?:行|给予|予以|接受)([\u4e00-\u9fff]{0,12}?(?:介入治疗|放疗|穿刺|导尿|灌肠|术))',sentence))
        # Explicit list members inherit only the performed-treatment verb, not
        # dates from other sentences or a procedure inferred from a drug name.
        if re.search(r'给予|予以',sentence):
            matches += list(re.finditer(r'、((?:持续)?导尿|灌肠)(?=、|等|$)',sentence))
        if re.search(r'手术记录|核查表|麻醉记录',document_type):
            matches += list(re.finditer(r'(?:手术名称|手术方式|麻醉方法|麻醉方式)[:：]\s*([^\s:：，,；;]+)',sentence))
        for m in matches:
            clause_start=max(sentence.rfind('，',0,m.start()),sentence.rfind(',',0,m.start()))+1
            if re.search(r'拟|建议|计划|拒绝|未|不予|取消|考虑|可$',sentence[clause_start:m.start()]):continue
            fields={'name':m[1]}
            if sentence.endswith(('。','；',';')) and not re.match(r'(?:手术名称|手术方式|麻醉方法|麻醉方式)[:：]',m.group()):
                # Details describe this action, not the preceding history or
                # other labeled procedures on the same form row.
                start=max(sentence.rfind('，',0,m.start()),sentence.rfind(',',0,m.start()))+1
                fields['details']=sentence[start:].strip()
            dates=list(re.finditer(DATE,sentence[:m.start()]))
            if len(dates)==1:fields['date']=dates[0].group()
            if not any(x['name']==fields['name'] for x in result):result.append(fields)
    return result


def table_report_context(units, owners):
    """External metadata only for one explicit lab report and one table per page.

    Generic 编号 is a specimen sequence, not a report ID. Multiple strong IDs,
    repeated report titles or another table disable this association entirely.
    """
    from app.services.patient_record_facts import report_values
    groups={};result={}
    for u in units:
        doc=owners.get(u['unit_id'],{})
        if doc.get('document_type')=='检验报告':groups.setdefault((u['page_no'],doc.get('document_id')),[]).append(u)
    for members in groups.values():
        tables=[u for u in members if u['unit_type']=='table']
        if len(tables)!=1:continue
        table=tables[0]
        if report_values(table['full_text']):continue
        titles=[u for u in members if u['unit_type']!='table' and '检验报告单' in u['full_text']]
        if len(titles)!=1:continue
        sources=[];values={}
        for u in members:
            if u['unit_type']=='table':continue
            found=report_values(u['full_text'])
            if 'report_id' in found and not re.search(r'(?:报告(?:编号|标识|号)|单据号|申请单号)[:：]',u['full_text']):
                found.pop('report_id')
            if found:
                sources.append(u)
                for k,v in found.items():values.setdefault(k,set()).add(v)
        if not values.get('report_id') or any(len(v)!=1 for v in values.values()):continue
        result[table['unit_id']]=(sources,{k:next(iter(v)) for k,v in values.items()})
    return result


def expand_report_sources(candidate,fragments,atom):
    context=atom.get('external_report_sources')
    if not context:return fragments
    fields=candidate['fields'];output=[]
    for fragment in fragments:
        if fragment['unit_id']!=atom['unit_id']:
            output.append(fragment);continue
        keep={};extra={}
        for key,span in fragment['field_spans'].items():
            if key not in atom.get('report_fields',{}) or key not in {'report_id','report_time','sampling_time'}:
                keep[key]=span;continue
            if fields[key]!=atom['report_fields'][key]:raise ValueError('FIELD_NOT_IN_EXCERPT')
            blocks=[b for b in context if span in b['full_text']]
            if len(blocks)!=1:raise ValueError('FIELD_NOT_IN_EXCERPT')
            b=blocks[0]
            extra.setdefault(b['unit_id'],{**fragment,'unit_id':b['unit_id'],'excerpt':b['full_text'],'field_spans':{}})['field_spans'][key]=span
        # The primary row excerpt must stay in the physical table.
        output.append({**fragment,'excerpt':atom['text'],'field_spans':keep})
        output.extend(extra.values())
    return output


def billing_fields(text):
    """Explicit front-page labels followed by printed amounts, including zero."""
    pattern = r'(?P<name>[\u4e00-\u9fff]+(?:费|费用|费用合计|总费用))\s*[:：]\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)(?![\d.,，])(?:\s*元)?'
    return [{'name':m['name'],'amount':m['amount']} for m in re.finditer(pattern,text)]
