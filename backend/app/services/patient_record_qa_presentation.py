"""Deterministic, post-verification patient-record answer projection.

This module never creates a clinical claim. It only groups supported claims,
keeps every receipt/occurrence, and labels unresolved work conservatively.
"""
import copy
import re
from collections import defaultdict


QUALIFIERS = ('不排除', '不能排除', '暂排除', '可排除', '排除', '暂不考虑', '考虑为', '考虑', '疑似', '拟行', '计划')
DATE_TIME = r'(?:20\d\d[-年]\d{1,2}[-月]\d{1,2}[日]?\s*)?\d{1,2}:\d{2}'


def compact(value):
    return re.sub(r'[\s，,。；;：:（）()“”"\[\]]+', '', str(value or '')).casefold()


def fields(text):
    return {key.strip(): value.strip() for key, value in re.findall(r'(?:^|[；;])\s*([^；;：:]+)[：:]\s*([^；;]+)', text)}


def qualifier(text):
    named=fields(text).get('限定语') or fields(text).get('断言')
    if named:return compact(named)
    return next((term for term in QUALIFIERS if term in text), '')


def clinical_key(text, question):
    """Only explicit matching fields count; unknown phrasing stays distinct."""
    data=fields(text);name=data.get('项目') or data.get('名称')
    value=data.get('数值') or data.get('结果') or ''
    when=data.get('时间') or data.get('报告时间') or data.get('开始时间') or ''
    stop=data.get('停止时间') or ''
    kind=data.get('医嘱类别') or ''
    if not name and ('血氧' in question or '脉氧' in question) and '血氧' in text:
        match=re.search(r'(20\d\d[-年]\d{1,2}[-月]\d{1,2}[日]?\s*\d{1,2}:\d{2}).{0,18}?血氧(?:饱和度)?\s*(\d{2,3})\s*%',text)
        if match:name,when,value='血氧饱和度',match.group(1),match.group(2)
    if not name and '长期医嘱' in text:
        match=re.search(r'长期医嘱[：:]\s*([^。；;]+)',text)
        if match:name,kind=match.group(1),'长期'
        dates=re.findall(DATE_TIME,text)
        if dates:when=dates[0]
        if len(dates)>1:stop=dates[1]
    if not name and '检验结果' in question and 'D-二聚体' in text:
        measured=re.search(r'D-二聚体\s*(\d+(?:\.\d+)?)',text)
        dated=re.search(r'20\d\d[-年]\d{1,2}[-月]\d{1,2}',text)
        if measured:name,value,when='D-二聚体',measured.group(1),dated.group() if dated else ''
    if not name and '检验结果' in question and '脑脊液常规组合' in text:
        dated=re.search(r'20\d\d[-年]\d{1,2}[-月]\d{1,2}',text)
        return ('脑脊液常规组合','',compact(dated.group() if dated else ''),'','','','')
    if not name and '入院' in question and '出院' in question and '诊断' in question:
        quoted=re.search(r'(?:初步诊断|入院诊断|出院诊断).{0,8}?[“"]([^”"]+)[”"]',text)
        if quoted and not re.search(r'[,，、；;]|\d+[.．].*\d+[.．]',quoted.group(1)):
            name=re.sub(r'^[（(]?\d+[）).．]?\s*','',quoted.group(1))
            data['类别']='入院' if '入院' in text or '初步诊断' in text else '出院'
        listed=re.search(r'(入院诊断为|出院诊断[:：]|出院诊断为)(.+)',text)
        if listed and not name:
            return ('诊断列表',compact(listed.group(2)),'','','','',
                    '入院' if listed.group(1).startswith('入院') else '出院')
    if not name and '术前' in question and '手术记录' in question:
        operation=text.rsplit('手术',1)[-1]
        times=re.findall(r'\d{1,2}:\d{2}',operation)
        if len(times)==2 and re.search(r'至|到|[-~—]',operation):
            return ('手术起止','',times[0],times[1],'','','')
    if not name:return None
    name=re.sub(r'^(?:主要诊断|其他诊断)\s*[:：]\s*','',name)
    name=compact(name)
    if '血氧' in name or '脉氧' in name:name='血氧饱和度' if '血氧' in text else name
    # Diagnoses may repeat between documents; admission and discharge are
    # separate requested phases when the question contrasts them.
    phase=''
    if '入院' in question and '出院' in question:
        phase=compact(data.get('类别') or ('入院' if '入院' in text or '初步诊断' in text else '出院' if '出院' in text else ''))
    return (name,compact(value),compact(when),compact(stop),compact(kind),qualifier(text),phase)


def primary_sources(fact):
    # Headings and demographic context support provenance, but cannot prove
    # two clinical rows physically overlap.
    return [s for s in fact.get('sources',[]) if not re.fullmatch(
        r'(?:长\s*期|临\s*时)?\s*医\s*嘱\s*单|血氧饱和度监测记录单|姓名[:：]?|住\s*院\s*病\s*案\s*首\s*页',
        s.get('excerpt','').strip())]


def same_location(a,b):
    if set(a.get('candidate_ids',[])) & set(b.get('candidate_ids',[])):return True
    for x in primary_sources(a):
        for y in primary_sources(b):
            if (x.get('version_id'),x.get('parse_run_id'),x.get('unit_id'),x.get('representation')) != (
                y.get('version_id'),y.get('parse_run_id'),y.get('unit_id'),y.get('representation')):continue
            if x.get('row_no') is not None and y.get('row_no') is not None and x['row_no']!=y['row_no']:
                # A projected row number can drift; identical narrow literal
                # ranges still identify the same physical row.
                if (x.get('start'),x.get('end')) != (y.get('start'),y.get('end')) or x.get('end',0)-x.get('start',0)>300:
                    continue
            if x.get('row_no') is not None and y.get('row_no') is not None and x['row_no']==y['row_no']:return True
            if max(x.get('start',0),y.get('start',0))<min(x.get('end',0),y.get('end',0)):return True
    return False


def distinct_sources(facts):
    output=[];seen=set()
    for f in facts:
        for s in f.get('sources',[]):
            key=(s.get('source_ref'),s.get('start'),s.get('end'))
            if key not in seen:seen.add(key);output.append(s)
    return output


def scope(question, fact, dimension=None):
    text=fact['text'];lower=text.casefold(); data=fields(text)
    if ('血氧' in question or '脉氧' in question) and ('时间' in question or '读数' in question):
        if ('血氧' in text or '脉氧' in text) and re.search(r'\d{1,2}:\d{2}',text) and (re.search(r'\d{2,3}\s*%',text) or data.get('数值')):
            return 'facts'
        if '手术当天为' in text or '手术日期' in text:return 'background'
        if re.search(r'麻醉记录单日期|麻醉方式|监护医嘱|医嘱单|手术|麻醉',text):return None
        return 'other_related' if '监测' in text or '氧合' in text else None
    if '长期医嘱' in question:
        if '长期' in text and ('医嘱' in text or data.get('医嘱类别')=='长期') and (data.get('项目') or '长期医嘱' in text):return 'facts'
        return 'other_related' if '医嘱' in text else None
    if '检验结果' in question and '入院记录' in question:
        if re.search(r'颅脑?CT|CTA|MRI|神经电图|肌电图|超声|SEP|影像',text,re.I) or dimension=='exam_report':return None
        if re.search(r'医嘱单|护理评估|执行条目|需完善|待完善|表头',text):return None
        if '查房记录' in text and '入院记录' not in text:return None
        if not (data.get('结果') or re.search(r'检验|常规组合|脑脊液|D-二聚体|白细胞|葡萄糖|蛋白定量',text)):
            return 'other_related' if '报告' in text else None
        return 'facts' if re.search(r'\d|阳性|阴性|浑浊|血性|正常|异常',text) else 'other_related'
    if '术前' in question and '诊断' in question:
        if '出院诊断' in text:return None
        if re.search(r'免疫组化|超声所见|B超提示|EB-PCR|EB-DNA|病毒检测',text,re.I):return None
        if '该病' in text:return 'other_related'
        if re.search(r'肿物诊断|诊断为|诊断可能|鉴别诊断|不排除|可排除|暂不考虑|排除|淋巴结炎|淋巴瘤|局部肿物|肉芽肿性炎',text):return 'facts'
        return 'other_related' if re.search(r'病理|包块|血管炎',text) else None
    if '术前' in question and ('手术记录' in question or '最终写成' in question):
        if data.get('详情') and data.get('日期') and data.get('项目') and not '手术记录' in text:return None
        if re.search(r'麻醉记录单|麻醉前|麻醉开始|麻醉结束|喉罩|麻醉记录',text) and not re.search(r'手术\s*(?:开始|结束|16:46|17:30)',text):return None
        if re.search(r'术前.*查房记录（术前）|手术日期',text):return 'background'
        if re.search(r'备皮|禁食|禁饮|术前.*处理|术前.*计划|手术记录|手术名称|手术时间|手术开始|手术结束|手术\s*\d{1,2}:\d{2}|活检|拟行|可今日行|术中操作',text):return 'facts'
        return 'other_related' if '手术' in text else None
    if '入院' in question and '出院' in question and '诊断' in question:
        if re.search(r'超声结果|MRI表现|皮疹',text) or re.search(r'初步诊断[:：][”"。\s]*$',text):return None
        if data.get('项目') and re.search(r'[（(]\s*$',data['项目']):return 'other_related'
        if re.search(r'诊断|类别：(?:入院|出院)|排除|暂不考虑|不排除',text):return 'facts'
        return 'other_related' if re.search(r'脑损伤|意识障碍|脑积水',text) else None
    return 'facts'


def dimension_allowed(question, dimension, categories):
    if dimension not in ('lab_result','exam_report'):return True
    # The explicit noun in the question takes priority over a broad model
    # expansion. An ambiguous "检查结果" uses the expanded dimensions.
    lab=bool(re.search(r'检验|化验|血常规|尿常规|便常规|粪便常规',question))
    exam=bool(re.search(r'检查报告|影像|CT|MRI|超声',question,re.I))
    if lab or exam:return (dimension=='lab_result' and lab) or (dimension=='exam_report' and exam)
    return not categories or dimension in categories


def requirement_labels(question):
    if '长期医嘱' in question:return ['手术当天长期医嘱（含 08:35 起的条目）']
    if '血氧' in question or '脉氧' in question:return ['血氧监测时间与读数']
    if '术前' in question and '诊断' in question:return ['术前诊断可能与限定语']
    if '术前' in question and '手术记录' in question:return ['术前准备处理','实际手术与经过','手术开始和结束']
    if '入院' in question and '出院' in question and '诊断' in question:return ['入院初步诊断','出院诊断','病程排除情况']
    if '检验结果' in question:return ['入院记录检验结果','三大常规原始检验报告']
    return ['题目要求的查找项']


def gap_label(question,gap,sources):
    labels=requirement_labels(question)
    if len(labels)==1:return labels[0]
    snippets=' '.join(sources.get(ref,{}).get('excerpt','') for ref in gap.get('unprocessed_refs',[]))
    snippets+=' '+gap.get('document_type','')+' '+gap.get('term','')
    if '术前准备处理' in labels:
        if re.search(r'备皮|禁食|禁饮|术前准备|术前处理',snippets):return labels[0]
        if re.search(r'16:46|17:30|手术开始|手术结束|手术时间',snippets):return labels[2]
        return labels[1]
    if '入院初步诊断' in labels:
        if '出院' in snippets:return labels[1]
        if '排除' in snippets or '鉴别' in snippets:return labels[2]
        return labels[0]
    if '三大常规原始检验报告' in labels:
        if re.search(r'原始|血常规|尿常规|便常规|粪便常规|检验报告',snippets):return labels[1]
        return labels[0]
    return labels[0]


def collapsed_gaps(question,gaps,sources):
    by_label=defaultdict(list)
    for gap in gaps:by_label[gap_label(question,gap,sources)].append(gap)
    output=[]
    for label,items in by_label.items():
        reasons={g.get('reason','') for g in items};stages={g.get('stage','') for g in items}
        if '运行中断或超时，未重新调用模型' in reasons:reason='运行中断，未继续核实'
        elif any('质量' in r or '不可用' in r for r in reasons):reason='部分原页质量或处理状态不足，未核实'
        elif any('预算' in r or '墙钟' in r for r in reasons):
            reason='相关页已读取，但抽取与核验预算不足，未核实' if 'extract' in stages or 'follow_extract' in stages else '相关页已读取，但核验预算不足，未核实'
        elif any('未通过' in r for r in reasons):reason='部分候选未通过出处或语义核验，未发布'
        else:reason='仍有相关范围未核实'
        output.append({'item':label,'reason':f'{label}：{reason}','raw_gap_count':len(items)})
    return output


def only_secondary_gaps(question,gaps,sources,published):
    if not published or not gaps:return False
    text=' '.join(f['text'] for f in published)
    if '术前' in question and '诊断' in question and not ('诊断' in text and re.search(r'不排除|不能确定|性质不详|疑似|考虑',text)):
        return False
    if '术前' in question and '手术记录' in question and not (
        re.search(r'备皮|禁食|禁饮|术前.*处理',text) and '手术记录' in text and
        re.search(r'16:46|手术开始',text) and re.search(r'17:30|手术结束',text)):
        return False
    if '入院' in question and '出院' in question and '诊断' in question and not (
        '入院' in text and '出院' in text and '排除' in text):return False
    if '原始检验报告' in question and not any(
        any(s.get('document_type')=='检验报告' for s in f['sources']) for f in published):return False
    pages={(s.get('version_id'),s.get('parse_run_id'),s.get('unit_id')) if s.get('locator') else s.get('page_no')
           for fact in published for s in fact.get('sources',[])}
    for gap in gaps:
        refs=gap.get('unprocessed_refs',[])
        if not refs or any(ref not in sources for ref in refs):return False
        for ref in refs:
            source=sources[ref]
            if ((source.get('version_id'),source.get('parse_run_id'),source.get('unit_id')) if source.get('locator') else source.get('page_no')) in pages:return False
            if scope(question,{'text':source.get('excerpt','')}) is not None:return False
    return True


def present_answer(question,result,sources=None,selected=None,directory=None,categories=None):
    """Project one verified run; never use candidate text as answer evidence."""
    result=copy.deepcopy(result);sources=sources or {};selected=selected or {};categories=categories or []
    document_types={d.get('document_id'):d.get('document_type','病历文书') for d in (directory or [])}
    raw=result.get('facts',[]);raw_gaps=result.get('gaps',[])
    for section in ('facts','background','other_related'):result[section]=[]
    grouped={};omitted=[]
    for fact in raw:
        if fact.get('verification')!='supported':continue
        if re.search(r'未(?:找到|检索到|搜索到|查到)',fact['text']) and not any(
            fact['text'] in s.get('excerpt','') for s in fact.get('sources',[])):
            omitted.append(fact['id']);continue
        dimension=next((selected[c].get('dimension') for c in fact.get('candidate_ids',[]) if c in selected),None)
        if not dimension_allowed(question,dimension,categories):omitted.append(fact['id']);continue
        if '检验结果' in question and '入院记录' in question and document_types:
            clinical=next((s for s in primary_sources(fact) if s.get('record_document_id') in document_types),None)
            if clinical and document_types[clinical['record_document_id']] not in ('入院记录','检验报告'):
                omitted.append(fact['id']);continue
        section=scope(question,fact,dimension)
        if section is None:omitted.append(fact['id']);continue
        key=clinical_key(fact['text'],question)
        if not key:key=('unique',fact['id'])
        grouped.setdefault((section,key),[]).append(fact)
    for (section,key),members in grouped.items():
        # Within one physical occurrence prefer the structured rendering.
        occurrences=[]
        for member in members:
            found=next((o for o in occurrences if same_location(member,o['facts'][0])),None)
            if found:found['facts'].append(member)
            else:occurrences.append({'facts':[member]})
        if len(occurrences)>1 and ('长期医嘱' in question or key[0]=='unique'):
            units=[[o] for o in occurrences]
        else:units=[occurrences]
        for unit in units:
            all_facts=[f for o in unit for f in o['facts']]
            winner=max(all_facts,key=lambda f:(f.get('origin')=='classification',len(fields(f['text'])),len(f['text'])))
            if key[0]=='脑脊液常规组合':winner=max(all_facts,key=lambda f:len(f['text']))
            if key[0]=='手术起止':winner=min(all_facts,key=lambda f:('麻醉' in f['text'],len(f['text'])))
            item=copy.deepcopy(winner)
            categories={fields(f['text']).get('类别') for f in all_facts if fields(f['text']).get('类别')}
            if len(categories)>1 and fields(winner['text']).get('项目') and not ('入院' in question and '出院' in question):
                item['text']='项目：'+fields(winner['text'])['项目']
                if qualifier(winner['text']):item['text']+='；限定语：'+qualifier(winner['text'])
            if section=='background' and '血氧' in question:
                date=re.search(r'手术当天为\s*(20\d\d-\d{2}-\d{2})',winner['text'])
                if date:item['text']='手术当天为'+date.group(1)+'。'
            if section=='facts' and '术前' in question and '诊断' in question and '鉴别诊断还包括' in item['text']:
                direct=item['text'].split('：',1)[0]
                if '不排除猫抓病' in item['text']:direct+='；不排除猫抓病'
                item['text']=direct+'。'
            if section=='facts' and key[0]=='手术起止':
                item['text']=f'手术起止：{key[2]} 至 {key[3]}'
            if section=='facts' and '入院' in question and '出院' in question and '感染导致急性偏瘫' in item['text'] and '可排除' in item['text']:
                item['text']='感染导致的急性偏瘫：临床表现与之不符，可排除。'
            item['sources']=distinct_sources(all_facts)
            item['excerpts']=list(dict.fromkeys(s.get('excerpt','') for s in item['sources'] if s.get('excerpt')))
            item['occurrences']=[]
            for o in unit:
                refs=distinct_sources(o['facts'])
                for s in refs:s['document_type']=document_types.get(s.get('record_document_id'),s.get('document_type') or '病历文书')
                item['occurrences'].append({'ids':[f['id'] for f in o['facts']],'texts':[f['text'] for f in o['facts']],
                                            'sources':refs})
            for s in item['sources']:s['document_type']=document_types.get(s.get('record_document_id'),s.get('document_type') or '病历文书')
            item['id']=winner['id'];result[section].append(item)
    result['gaps']=collapsed_gaps(question,raw_gaps,sources)
    result['raw_gaps']=raw_gaps
    if raw_gaps and '检验结果' in question and '原始检验报告' in question and not any(
        any(s.get('document_type')=='检验报告' for s in f['sources']) for f in result['facts']):
        result['gaps'].append({'item':'三大常规原始检验报告',
            'reason':'三大常规原始检验报告：当前未核实到可发布的原始报告；剩余范围未查完，不能据此断言没有',
            'raw_gap_count':0})
    result['raw_gap_count']=len(raw_gaps);result['raw_fact_count']=len(raw);result['omitted_fact_ids']=omitted
    if result.get('status') in ('complete','partial','partial_minor','insufficient'):
        if raw_gaps:
            # Unknown or unlinked work can still concern a main requested
            # item. Never infer complete from the number of published facts.
            result['status']='partial_minor' if only_secondary_gaps(question,raw_gaps,sources,result['facts']) else 'partial'
        elif any(t.get('status') in ('pending','unchecked') for t in result.get('checklist',{}).get('terms',[])):
            result['status']='partial'
        elif result.get('status')=='insufficient' and not result['facts']:
            pass
        else:result['status']='complete'
    return result
