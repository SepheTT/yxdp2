"""Fixed, bounded QA orchestration. Injected I/O also runs entirely offline.

Only verification-approved facts leave this module; progress contains counts,
never a draft. UTF-8 byte reservations conservatively bound byte-token inputs.
"""
import asyncio
import json
import re
import time
from collections import Counter
from app.services.patient_record_qa_contract import (QAExpand, QASelect, QAFacts,
    QAFollowup, QAVerify, DIMENSIONS, QALiteralFacts, QAOrganization)
from app.services.patient_record_qa_evidence import valid_subset, table_row_covered, resolve_excerpt, match_window
from app.services.patient_record_fact_assertions import MARKERS
from app.services.patient_record_scan_hint import SCAN_HINT, HANDWRITING_HINT

# Per-call caps may overlap; actual global debits below are authoritative.
# Follow-up is stopped before it can consume the verification reserve.
GLOBAL_BUDGET = (17, 192000, 66000, 300)
LIMITS = {'expand':(1,4000,2000), 'select':(2,13000,4000),
          'extract':(4,11500,4000), 'compose':(1,16000,6000),
          'followup':(2,6000,2000), 'follow_extract':(2,12000,4000),
          'verify':(4,24000,4000)}
SCHEMAS = dict(expand=QAExpand,select=QASelect,extract=QALiteralFacts,compose=QAOrganization,
               followup=QAFollowup,follow_extract=QALiteralFacts,verify=QAVerify)
LABELS = ('展开查找项','查分类信息','查原文','整理','追线索','核对')

# Search outcome is not a patient fact. A literal clinical statement (including
# a record's own "未记载") remains eligible only when that statement is quoted.
SEARCH_ASSERTION = re.compile(
    r'未(?:找到|检索到|搜索到|查到|提供|记载|记录|列明|列出|出现)|'
    r'(?:无法|不能|难以|不足以)(?:据.{0,20})?(?:确认|确定|判断|证实)|'
    r'(?:未见|没有|缺少|缺乏|不含|不包含).{0,24}(?:记录|记载|字样|片段|清单|信息|证据)|'
    r'(?:输入|片段|检索|搜索|查找|已查范围|现有材料).{0,40}(?:未见|没有|不足|不明确)|'
    r'not (?:found|documented|recorded|provided)|no (?:evidence|record) of', re.I)


def search_assertion(fact):
    text=fact['text'].strip()
    return bool(SEARCH_ASSERTION.search(text)) and not any(
        text in c.get('excerpt','') for c in fact.get('citations',[]))


FIELD_LABELS = dict(name='项目',value='数值',result='结果',time='时间',date='日期',
    start_time='开始时间',stop_time='停止时间',order_type='医嘱类别',dose='剂量',unit='单位',
    route='用法',frequency='频次',assertion='限定语',combination='组合',code='编码',
    category='类别',findings='所见',conclusion='结论',details='详情',quantity='数量',
    unit_price='单价',amount='金额',reference_range='参考范围',abnormal_flag='异常标记',
    report_time='报告时间',sampling_time='采样时间',report_id='报告编号')

# Retrieval-only normalization; evidence is always compared literally.
def search_text(value):
    import unicodedata
    return ''.join(unicodedata.normalize('NFKC',str(value)).casefold().split())


GENERIC_TERMS={'手术当天','开始日期','停止日期','医嘱内容','重复行','另起一行','相同内容',
    '执行时间','频次','剂量','给药途径','监测时间','读数','数值','记录','百分比','%',
    '时间点','分钟','小时','情况'}
DOMAIN_TERMS={'medication_order':('医嘱','用药','药物','抗菌药','抗生素'),
    'procedure':('手术','操作','介入'), 'vital_sign':('血氧','生命体征','体温','血压','心率'),
    'lab_result':('检验','化验'), 'exam_report':('检查报告','影像','病理'),
    'diagnosis':('诊断',), 'billing':('费用','收费'), 'basic_info':('基本信息',)}


def question_scope(question, text):
    """Reject only explicit off-topic record kinds; ambiguity goes to verification.

    A pathology-backed *qualified diagnosis* remains relevant. Never infer a
    date, polarity, or absence from a word filter.
    """
    diagnosis_only=('诊断' in question and not re.search(r'检验|检查结果|病理结果|培养结果',question))
    if diagnosis_only:
        if re.search(r'不排除|不能排除|暂不考虑|可排除|暂排除|考虑为|疑似|诊断',text):
            return 'uncertain'
        if re.search(r'入院日期|出院日期|项目：(?:脓液培养|免疫组化|原位杂交|特殊染色|肉眼所见|病理会诊报告单|淋巴结穿刺病理|颈部淋巴结B超)',text):
            return 'irrelevant'
    return 'uncertain'


def retain_for_reading(question, fact, decision):
    # Selection has no original context. Lack of date/diagnostic certainty must
    # not discard a diagnosis when the user is explicitly asking about it.
    return decision!='irrelevant' or ('诊断' in question and fact['dimension']=='diagnosis')


def prefilter_records(records, question, words, categories):
    """Union of category recall and expanded literal aliases, never top-k.

    Keep all rows of a explicitly requested domain, including drugs whose names
    were not expanded. Small model-selected category sets are also kept whole.
    Overbroad all-eight expansions use explicit question domains plus aliases.
    Unrecognized intent falls back to the complete supplied category set.
    """
    domains={d for d,terms in DOMAIN_TERMS.items() if any(t in question for t in terms)}
    if len(set(categories))<=3:domains.update(categories)
    terms=[search_text(w) for w in words if w not in GENERIC_TERMS and len(search_text(w))>=2]
    kept=[];deferred=[]
    for fact in records:
        body=search_text(encoded(fact['fields']))
        match=any(t in body for t in terms)
        (kept if fact['dimension'] in domains or match else deferred).append(fact)
    if not domains or not kept:return list(records),[]
    # Preserve stable physical ordering within each category. Nothing is merged.
    return kept,[f['occurrence_id'] for f in deferred]


def compose_input(question, candidates, supplement, gap_count, source_id):
    """Deduplicate returned originals, not physical facts or order rows."""
    body={'question':question,'classified':[],'originals':{},'supplement':[], 'gap_count':gap_count}
    def fits(value):
        return input_bound('compose',{**value,'source_kind':'patient_record','source_id':source_id})<=LIMITS['compose'][1]
    omitted=[]
    for item in candidates:
        originals={i['source_ref']:i for i in item['originals']}
        candidate={k:v for k,v in item.items() if k!='originals'}
        candidate['original_refs']=list(originals)
        proposed={**body,'classified':body['classified']+[candidate], 'originals':{**body['originals'],**originals}}
        if fits(proposed):body=proposed
        else:omitted.append(('classified',item))
    for item in supplement:
        proposed={**body,'supplement':body['supplement']+[item]}
        if fits(proposed):body=proposed
        else:omitted.append(('supplement',item))
    return body,omitted


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))


def input_bound(stage, context):
    # Includes actual shared/task/template prompts, source metadata, schema and
    # generous protocol framing. Never call a characters/4 estimate a hard cap.
    from app.llm.prompt_loader import load_prompt
    task='patient_record_qa_'+('extract' if stage=='follow_extract' else stage)+'_v1'
    prompts='\n\n'.join(load_prompt(kind,name) for kind,name in
        [('system','patient_record_qa'),('tasks',task),('templates','json_output')])
    return len((prompts+json.dumps({'task':task,'context':context},ensure_ascii=False)+
                json.dumps(SCHEMAS[stage].model_json_schema(),ensure_ascii=False)).encode())+1024


class BudgetStop(Exception): pass
class Cancelled(Exception): pass
class Fatal(Exception): pass


class QAService:
    def __init__(self, context, tool, model, progress, cancelled, *, clock=time.monotonic):
        self.context=context; self.tool_io=tool; self.model=model
        self.progress=progress; self.cancelled=cancelled; self.clock=clock
        self.started=clock(); self.deadline=self.started+GLOBAL_BUDGET[3]
        self.calls=[]; self.slots=Counter(); self.retry_used=False
        self.steps=[]; self.gaps=[]; self.terms=[]; self.tool_log=[]; self.sources={}
        self.selected={}; self.skipped=[]; self.verification=[]; self.facts=[]
        self.scanned=Counter();self.pending_refs=[]
        self.read_by_location={}
        self.classification_reads=[]
        self.document_reads={}
        self.prefilter={};self.gate_diagnostics=[]
        self.categories=[];self.coverage={};self.scope_decisions=[];self.duplicate_audit=[];self.repeat_pairs=[]
        self.rounds=0; self.stage=0; self.read_cache={}; self.search_seen=set()

    def gap(self,reason,**details):
        item={'reason':reason,**details}
        if item not in self.gaps:self.gaps.append(item)

    async def check(self, *, reserve=False):
        if await self.cancelled():raise Cancelled()
        if self.clock()>=self.deadline-(45 if reserve else 0):raise BudgetStop('时间预算不足')

    async def emit(self):
        await self.progress({'qa_run_id':self.context['qa_run_id'],'step':self.stage,
            'label':LABELS[self.stage-1] if self.stage else '已接受',
            'calls':len(self.calls),'read_count':len(self.sources),'followup_rounds':self.rounds,
            'elapsed_seconds':round(self.clock()-self.started,3)})

    async def step(self,n):
        if self.steps:self.steps[-1]['elapsed_seconds']=round(self.clock()-self.steps[-1]['started'],3)
        self.stage=n;self.steps.append({'step':n,'label':LABELS[n-1],'started':self.clock()})
        await self.emit()

    async def call(self,stage,context):
        await self.check(reserve=stage not in ('verify','expand'))
        count,cap,out=LIMITS[stage]
        context={**context,'source_kind':'patient_record','source_id':self.context['version_id']}
        size=input_bound(stage,context)
        if size>cap:raise BudgetStop('输入超出步骤预算')
        if self.slots[stage]>=count:raise BudgetStop('步骤调用预算耗尽')
        self.slots[stage]+=1
        # A follow-up must not consume the verification reserve. Base retrieval
        # and extraction stay bounded by the unchanged global debit below.
        if stage in ('followup','follow_extract') and sum(c['input_reserved'] for c in self.calls)+size+4*LIMITS['verify'][1]>192000:
            raise BudgetStop('保留核验输入预算，停止追查')
        for attempt in range(2):
            await self.check(reserve=stage!='verify')
            if len(self.calls)>=GLOBAL_BUDGET[0] or sum(c['input_reserved'] for c in self.calls)+size>GLOBAL_BUDGET[1] or sum(c['output_reserved'] for c in self.calls)+out>GLOBAL_BUDGET[2]:
                raise BudgetStop('总调用或 token 预算耗尽')
            row={'stage':stage,'retry':attempt,'input_reserved':size,'output_reserved':out,
                 'status':'started','started':self.clock()};self.calls.append(row)
            await self.emit()  # persist debit before dispatch, including failed requests
            try:
                timeout=max(.001,self.deadline-self.clock()-(0 if stage=='verify' else 45))
                data,meta=await asyncio.wait_for(self.model('patient_record_qa_'+('extract' if stage=='follow_extract' else stage)+'_v1',
                    context,SCHEMAS[stage],max_tokens=out,timeout=timeout),timeout)
                row['meta']=meta
                if (meta.get('prompt_tokens') or 0)>cap or (meta.get('completion_tokens') or 0)>out:
                    raise BudgetStop('模型用量超过请求预算')
                if meta.get('model_name')!=self.context.get('model_name') or meta.get('llm_mode')!='remote_exact':
                    raise Fatal('模型精确路由不符')
                if meta.get('finish_reason')=='length':raise ValueError('MODEL_OUTPUT_TRUNCATED')
                data=SCHEMAS[stage].model_validate(data).model_dump(exclude_none=True)
                row['status']='complete';return data
            except (Cancelled,Fatal,BudgetStop) as exc:
                row['status']='rejected';row['error']=type(exc).__name__
                raise
            except Exception as exc:
                row['status']='failed';row['error']=type(exc).__name__
                # Configuration/auth failures must not turn into fallback or retries.
                if not isinstance(exc,(ValueError,TimeoutError,OSError)):
                    raise Fatal('模型调用失败：'+type(exc).__name__) from exc
                if attempt or self.retry_used:
                    raise BudgetStop('模型调用失败：'+type(exc).__name__) from exc
                self.retry_used=True
            finally:
                row['elapsed_seconds']=round(self.clock()-row['started'],3)
                await self.emit()

    async def tool(self,name,**params):
        await self.check(reserve=self.stage in (2,3,5))
        row={'tool':name,'request':params,'step':self.stage};self.tool_log.append(row)
        try:
            result=await asyncio.wait_for(self.tool_io(name,**params),max(.001,self.deadline-self.clock()))
            row.update(status='complete',count=len(result.get('items',[])),
                       unsearched_pages=result.get('unsearched_pages',[]))
            if name=='read_original':
                for item in result.get('items',[]):
                    for s in (item.get('source'),item.get('header_source')):
                        if s:self.sources[s['source_ref']]=s
            self.scanned[name]+=len(result.get('items',[]))
            return result
        except (BudgetStop,Cancelled):raise
        except Exception as exc:
            row.update(status='failed',error=type(exc).__name__)
            # A revoked binding / mutated parse is fatal, not an ordinary gap.
            from fastapi import HTTPException
            if isinstance(exc,HTTPException) and exc.status_code in (403,404,409):raise Fatal('绑定或读取权限已失效') from exc
            self.gap('工具读取失败',tool=name,error=type(exc).__name__,request=params)
            return {'items':[],'status':'failed','next_cursor':None}

    async def pages(self,name,**params):
        cursor=0;items=[];seen=set();status='complete';missing=[]
        while True:
            result=await self.tool(name,cursor=cursor,**params)
            items.extend(result.get('items',[]));missing.extend(result.get('unsearched_pages',[]))
            if result.get('status') in ('failed','classification_unavailable'):status=result['status']
            nxt=result.get('next_cursor')
            if nxt is None:break
            if nxt in seen: self.gap('分页游标重复',tool=name);status='failed';break
            seen.add(nxt);cursor=nxt
        return items,status,missing

    async def read(self,ref, *, match_context=False):
        cache_key=(ref,match_context)
        if cache_key in self.read_cache:return self.read_cache[cache_key]
        result=await self.tool('read_original',source_ref=ref,**({'match_context':True} if match_context else {}));items=list(result.get('items',[]));seen=set()
        while result.get('continuation'):
            cursor=result['continuation']
            if cursor in seen:self.gap('原文分页游标重复',source_ref=ref);break
            seen.add(cursor);result=await self.tool('read_original',continuation=cursor)
            items.extend(result.get('items',[]))
        self.read_cache[cache_key]=items;return items

    async def document_context(self, fact):
        """A directory label locates a heading; it does not prove record kind."""
        docs={d['document_id']:d for d in self.context.get('directory',{}).get('items',[])}
        result=[]
        for did in dict.fromkeys(s.get('record_document_id') for s in fact.get('sources',[])):
            doc=docs.get(did)
            if not doc or not doc.get('start_unit_id') or (self.context.get('source_kind')!='mda_medcase' and not doc.get('start_page')):continue
            if did not in self.document_reads:
                response=await self.tool('read_original',page_no=doc['start_page'],unit_id=doc['start_unit_id'])
                items=list(response.get('items',[]));seen=set()
                while cursor:=response.get('continuation'):
                    if cursor in seen:self.gap('原文分页游标重复',source_ref=cursor);break
                    seen.add(cursor);response=await self.tool('read_original',continuation=cursor)
                    items.extend(response.get('items',[]))
                self.document_reads[did]=items
            result.extend(self.document_reads[did])
        return result

    async def batches(self,stage,key,items,base,max_items=None,*,payload=None):
        def body(values):return payload(values) if payload else {**base,key:values}
        batch=[]
        for item in items:
            if (max_items and len(batch)>=max_items) or input_bound(stage,{**body(batch+[item]),
                    'source_kind':'patient_record','source_id':self.context['version_id']})>LIMITS[stage][1]:
                if batch:yield batch
                batch=[]
            if input_bound(stage,{**body([item]),'source_kind':'patient_record','source_id':self.context['version_id']})>LIMITS[stage][1]:
                self.gap('单项超出输入预算',stage=stage,item_id=item.get('id') or item.get('source_ref') or item.get('source',{}).get('source_ref'))
            else:batch.append(item)
        if batch:yield batch

    def merge_terms(self,words,origin,limit):
        new=[]
        for word in words:
            word=word.strip()
            if not word:continue
            existing=next((t for t in self.terms if t['term']==word),None)
            if existing:
                if origin not in existing['origins']:existing['origins'].append(origin)
                continue
            item={'term':word,'origins':[origin],'status':'pending','hits':0,'read_refs':[]}
            self.terms.append(item)
            if len(new)>=limit or len(word)>100:
                item.update(status='unchecked',reason='关键词预算或长度上限');self.gap(item['reason'],term=word)
            else:new.append(word)
        return new

    def fragments(self,items):
        # Only server-provided physical row metadata can authorize skipping.
        output=[];seen=set()
        for item in items:
            s=item['source'];key=(s['unit_id'],s['representation'],s['start'],s['end'])
            if key in seen:continue
            seen.add(key)
            rows=item.get('table_rows',[]) if s['representation']=='table_text' else [];skip=[]
            for row in rows:
                k=(s['version_id'],s['parse_run_id'],s['unit_id'],row['row_no'])
                related=[source for f in self.selected.values() for source in f.get('sources',[])]
                if table_row_covered(k,row['cells'],related,context_supplied=row.get('context_supplied',False)):
                    skip.append(row);self.skipped.append({'key':k,'page_no':s['page_no'],'row_no':row['row_no'],'start':row['start'],'end':row['end'],
                        'reason':'同一表格行全部非空格与 field_spans 逐格一致，表头及时间上下文已提供'})
            # Removing only known row intervals preserves all narrative text.
            pos=s['start']
            for row in sorted(skip,key=lambda r:r['start']):
                if pos<row['start']:output.append({'source':s,'start':pos,'text':item['text'][pos-s['start']:row['start']-s['start']]})
                pos=max(pos,row['end'])
            if pos<s['end']:output.append({'source':s,'start':pos,'text':item['text'][pos-s['start']:]})
            header=item.get('header_source')
            if header and header['source_ref'] not in {p['source']['source_ref'] for p in output}:
                output.append({'source':header,'start':header['start'],'text':header['excerpt']})
        # Bound individual extraction pieces; preserve neighboring text through
        # overlap. Source receipts remain the complete actual tool return.
        from app.services.patient_record_tools import chunk_end
        pieces=[];covered={}
        headers={i['source']['source_ref']:i['header_source'] for i in items if i.get('header_source')}
        for part in output:
            source=part['source'];location=tuple(source.get(k) for k in ('version_id','parse_run_id','unit_id','representation'))
            # Multiple keywords can return overlapping authenticated windows.
            # Keep every new character once, with overlap for interpretation;
            # each piece still refers to one actual returned receipt.
            intervals=covered.setdefault(location,[])
            start=part['start'];stop=start+len(part['text']);uncovered=[(start,stop)]
            for left,right in intervals:
                uncovered=[piece for a,b in uncovered for piece in
                    ([(a,b)] if right<=a or left>=b else [(a,min(b,left)),(max(a,right),b)]) if piece[0]<piece[1]]
            if not uncovered:continue
            intervals.append((start,stop))
            for a,b in uncovered:
                a=max(start,a-80);b=min(stop,b+80)
                text=part['text'][a-start:b-start];offset=0
                while offset<len(text):
                    end=chunk_end(text,offset,2200)
                    piece={'source_ref':source['source_ref'],'start':a+offset,'end':a+end,'text':text[offset:end]}
                    if header:=headers.get(source['source_ref']):
                        piece['header']={k:header[k] for k in ('source_ref','start','end','excerpt')}
                    pieces.append(piece)
                    if end==len(text):break
                    offset=max(offset+1,end-80)
        return pieces

    def related_documents(self):
        docs=self.context.get('directory',{}).get('items',[])
        q=getattr(self,'question','');types=set()
        if '诊断' in q or 'diagnosis' in self.categories:
            types.update(('入院记录','出院记录','首次病程记录','日常病程记录','查房记录','术前讨论'))
        if '手术' in q or 'procedure' in self.categories:
            types.update(('手术记录','术前讨论','术后首次病程记录','麻醉记录'))
        if 'medication_order' in self.categories or '医嘱' in q:
            types.add('医嘱单（长期）' if '长期' in q else '医嘱单（临时）' if '临时' in q else '医嘱单')
        if 'vital_sign' in self.categories:types.update(('护理记录','麻醉记录','体温单'))
        if 'lab_result' in self.categories:types.update(('入院记录','检验报告'))
        if 'exam_report' in self.categories and '诊断' not in q:types.add('检查报告')
        return [d for d in docs if any(t in d.get('document_type','') for t in types)]

    async def read_document_neighbors(self, items):
        """Read adjacent physical units, including split differential entries.

        Directory information is navigation only. All added evidence is obtained
        through read_original and the existing receipt gate.
        """
        seen={i['source']['unit_id'] for i in items};output=[]
        for doc in self.related_documents():
            did=doc['document_id'];units=doc.get('unit_ids',[])
            known=[i for i,u in enumerate(units) if u in seen]
            indices=set(range(min(3,len(units))))
            if known:
                for i in known:indices.update(range(max(0,i-3),min(len(units),i+4)))
            else:indices.update(range(len(units)))
            self.coverage.setdefault(did,{'document_type':doc.get('document_type'),'read_units':[], 'extracted_units':[], 'verified_ids':[]})
            for i in sorted(indices):
                uid=units[i]
                if uid in seen:continue
                page=None if self.context.get('source_kind')=='mda_medcase' else int(uid.split(':',1)[0]) if uid.split(':',1)[0].isdigit() else doc['start_page']
                response=await self.tool('read_original',page_no=page,unit_id=uid)
                returned=list(response.get('items',[]));cursors=set()
                while cursor:=response.get('continuation'):
                    if cursor in cursors:self.gap('原文分页游标重复',source_ref=cursor);break
                    cursors.add(cursor);response=await self.tool('read_original',continuation=cursor)
                    returned.extend(response.get('items',[]))
                output.extend(returned);seen.update(x['source']['unit_id'] for x in returned)
            self.coverage[did]['read_units']=[u for u in units if u in seen]
        return output

    def document_for(self, source):
        docs=self.context.get('directory',{}).get('items',[])
        return next((d for d in docs if source.get('unit_id') in d.get('unit_ids',[])),{})

    def coverage_order(self, items):
        """One item from each document before a second from any document."""
        groups={}
        for item in items:
            sources=item.get('sources') or [self.sources[item['source_ref']]]
            primary=next((s for s in sources if not self.is_heading(s)),sources[0])
            doc=self.document_for(primary)
            key=doc.get('document_id') or primary.get('record_document_id') or primary.get('unit_id')
            groups.setdefault(key,[]).append(item)
        def rank(item):
            text=item.get('text','')
            q=getattr(self,'question','')
            if '诊断' in q:
                return (0 if re.search(r'不排除|不能排除|暂不考虑|可排除|暂排除|考虑为',text) else 1 if re.search(r'初步诊断|出院诊断|鉴别诊断',text) else 2)
            if '手术' in q and '医嘱' not in q and '血氧' not in q:
                return (0 if re.search(r'拟行|拟施|手术名称|手术时间|手术开始|手术结束|起止',text) else 1)
            return 0
        for group in groups.values():group.sort(key=rank)
        related={d['document_id'] for d in self.related_documents()}
        groups=dict(sorted(groups.items(),key=lambda pair:pair[0] not in related))
        ordered=[]
        for i in range(max(map(len,groups.values()),default=0)):
            ordered.extend(group[i] for group in groups.values() if i<len(group))
        return ordered

    def split_originals(self, pieces, stage, payload):
        pending=list(pieces);out=[]
        while pending:
            piece=pending.pop(0)
            body={**payload([piece]),'source_kind':'patient_record','source_id':self.context['version_id']}
            if input_bound(stage,body)<=LIMITS[stage][1]:out.append(piece);continue
            text=piece['text']
            if len(text)<=1:raise BudgetStop('原文上下文元数据超出步骤预算')
            mid=len(text)//2
            # Literal overlapping windows; never alter receipt identity/hash.
            overlap=min(80,max(0,mid//4))
            bounds=[(0,mid+overlap),(mid-overlap,len(text))]
            pending[:0]=[{**piece,'start':piece['start']+a,'end':piece['start']+b,'text':text[a:b]} for a,b in bounds]
        return out

    def is_heading(self, source):
        text=source.get('excerpt','').strip()
        return bool(re.fullmatch(r'(?:长期|临时)?医嘱单|手术记录|入院记录|出院记录|首次病程记录|姓名|记录日期.*',text)) or (
            len(text)<100 and bool(re.fullmatch(r'[\d\s:：/年月日.\-]*(?:查房记录|术前小结及术前讨论结论记录)',text)))

    def same_location(self, a, b):
        left=[s for s in a if not self.is_heading(s)];right=[s for s in b if not self.is_heading(s)]
        def overlaps(x,y):
            return all(x.get(k)==y.get(k) for k in ('version_id','parse_run_id','unit_id','representation')) and max(x['start'],y['start'])<min(x['end'],y['end'])
        # A shared header or one shared source of a multi-source fact is not enough.
        return bool(left and right) and all(any(overlaps(x,y) for y in right) for x in left) and all(any(overlaps(x,y) for x in left) for y in right)

    def merge_duplicate_groups(self, drafts, groups):
        output=list(drafts);removed=set()
        for group in groups:
            ids=list(dict.fromkeys(int(i) for i in group if str(i).isdigit() and 0<=int(i)<len(drafts)))
            ids=[i for i in ids if i not in removed]
            if len(ids)<2:continue
            # Prefer explicit qualifiers and complete fields, never a bare name.
            ids.sort(key=lambda i:(len(list(MARKERS.finditer(output[i]['text']))),len(output[i]['text'])),reverse=True)
            for offset,winner in enumerate(ids):
                if winner in removed:continue
                for loser in ids[offset+1:]:
                    if loser in removed:continue
                    a,b=output[winner],output[loser];sa,sb=self.gate(a),self.gate(b)
                    if not sa or not sb:continue
                    if not self.same_location(sa,sb):
                        self.repeat_pairs.append((a['text'],b['text']))
                        continue
                    # Distinct known table row identities cannot be collapsed, even
                    # if an overbroad citation mistakenly spans both physical rows.
                    rows=lambda f:{(s.get('unit_id'),s.get('row_no')) for cid in f.get('candidate_ids',[]) for s in self.selected.get(cid,{}).get('sources',[]) if s.get('row_no') is not None}
                    if rows(a) and rows(b) and rows(a)!=rows(b):continue
                    aids,bids=set(a.get('candidate_ids',[])),set(b.get('candidate_ids',[]))
                    if aids and bids and aids.isdisjoint(bids) and (not rows(a) or not rows(b)):
                        # Unknown occurrence ownership cannot prove two distinct
                        # classification IDs denote the same physical row.
                        continue
                    if any(m.group() not in a['text'] for m in MARKERS.finditer(b['text'])):continue
                    citations=list({encoded(c):c for c in a['citations']+b['citations']}.values())
                    merged={**a,'citations':citations,'candidate_ids':list(dict.fromkeys(a.get('candidate_ids',[])+b.get('candidate_ids',[]))), 'corrected':a.get('corrected',False) or b.get('corrected',False)}
                    if not self.gate(merged):continue
                    output[winner]=merged;removed.add(loser)
                    self.duplicate_audit.append({'kept':winner,'merged':loser,'reason':'semantic_equivalence_and_overlapping_physical_ranges'})
        return [f for i,f in enumerate(output) if i not in removed]

    async def search_extract(self,words,stage):
        # Selected classification already locates relevant physical originals.
        # Read them before keyword-only noise; this also covers tables whose
        # column labels do not repeat on each row.
        all_items=list(self.classification_reads) if stage=='extract' else []
        all_hits=[]
        for offset in range(0,len(words),24):
            batch=words[offset:offset+24]
            hits,status,missing=await self.pages('search',keywords=batch,include_other_text=True)
            for p in missing:self.gap('原页未能搜索',**p)
            for word in batch:
                term=next(t for t in self.terms if t['term']==word)
                matching=[h for h in hits if word in h.get('keywords',[h.get('keyword')])]
                term.update(hits=len(matching),status='unchecked' if status=='failed' or missing else 'found' if matching else 'not_found',
                    reason='查询失败或页面未检查' if status=='failed' or missing else '' if matching else '在本版已查范围内未找到')
            all_hits.extend(hits)
        # Clinical terms first; generic format/time words still searched and
        # accounted for, but must not exhaust extraction before specific hits.
        def rank(hit):
            found=hit.get('keywords',[hit.get('keyword')])
            specific=[w for w in found if w and w not in GENERIC_TERMS and w not in {'O2','分钟','小时'}]
            return (not bool(specific), min((words.index(w) for w in specific if w in words),default=len(words)))
        for hit in sorted(all_hits,key=rank):
            for s in hit.get('sources') or [hit['source']]:
                key=(s.get('unit_id'),s.get('representation'),s.get('page_no'),s.get('start'),s.get('end'))
                if key in self.search_seen:
                    read=self.read_by_location.get(key,[])
                else:
                    self.search_seen.add(key)
                    read=await self.read(s['source_ref'],match_context=True);all_items.extend(read)
                    self.read_by_location[key]=read
                for word in [w for w in words if w in hit.get('keywords',[hit.get('keyword')])]:
                    term=next(t for t in self.terms if t['term']==word)
                    term['read_refs'].extend(i['source']['source_ref'] for i in read)
        all_items.extend(await self.read_document_neighbors(all_items))
        facts=[];clues=[];base={'question':self.question,'terms':words}
        fragments=self.fragments(all_items)
        unit_pieces={}
        for piece in fragments:
            unit_pieces.setdefault(self.sources[piece['source_ref']]['unit_id'],[]).append(piece)
        def payload(pieces):
            units={self.sources[p['source_ref']]['unit_id'] for p in pieces}
            classified=[{'id':fid,'fields':f['fields']} for fid,f in self.selected.items()
                if any(s.get('unit_id') in units for s in f.get('sources',[]))]
            # Include nearby physical lines with each focal fragment: a closing
            # '可排除' alone cannot identify its disease. All context has its own
            # actual returned source_ref, never a joined synthetic receipt.
            context=[];seen={(p['source_ref'],p['start'],p['end']) for p in pieces};context_bytes=0
            for piece in pieces:
                src=self.sources[piece['source_ref']];doc=self.document_for(src);units=doc.get('unit_ids',[])
                if src['unit_id'] not in units:continue
                n=units.index(src['unit_id'])
                neighbors=units[max(0,n-3):n]+units[n+1:n+4]+units[:3]
                for uid in neighbors:
                    for p in unit_pieces.get(uid,[]):
                        key=(p['source_ref'],p['start'],p['end']);size=len(encoded(p).encode())
                        if key in seen or context_bytes+size>3000:continue
                        seen.add(key);context_bytes+=size;context.append(p)
            enriched=[]
            for piece in pieces+context:
                src=self.sources[piece['source_ref']];doc=self.document_for(src)
                enriched.append({**piece,'document_id':doc.get('document_id'),
                    'document_type':doc.get('document_type'),
                    'unit_order':doc.get('unit_ids',[]).index(src['unit_id']) if src['unit_id'] in doc.get('unit_ids',[]) else None})
            body={**base,'originals':enriched,'classified':[]}
            for candidate in classified:
                # A table's candidates must not make every single row oversized.
                if not any(str(candidate['fields'].get('name','')) in p['text'] for p in pieces):continue
                proposed={**body,'classified':body['classified']+[candidate]}
                if input_bound(stage,{**proposed,'source_kind':'patient_record','source_id':self.context['version_id']})<=LIMITS[stage][1]:body=proposed
            return body
        pieces=self.coverage_order(self.split_originals(fragments,stage,payload))
        async for batch in self.batches(stage,'originals',pieces,base,payload=payload):
            try:
                data=await self.call(stage,payload(batch))
                facts.extend(data['facts']);clues.extend(data['clues'])
                for piece in payload(batch)['originals']:
                    src=self.sources[piece['source_ref']];did=self.document_for(src).get('document_id')
                    if did in self.coverage:
                        units=self.coverage[did]['extracted_units']
                        if src['unit_id'] not in units:units.append(src['unit_id'])
            except BudgetStop as exc:
                self.gap(str(exc),stage=stage,unprocessed_refs=[i['source_ref'] for i in batch])
        for did,coverage in self.coverage.items():
            if not coverage['extracted_units']:
                self.gap('相关文书尚未完成抽取',document_id=did,document_type=coverage['document_type'])
        return facts,clues

    def classified_draft(self, fact, originals):
        """Keep every occurrence; classification itself is never a receipt.

        Reuse only content returned by read_original. Whole receipts are shared
        in verification inputs, so repeated rows need no guessed offsets.
        """
        citations=[];seen=set()
        for item in originals:
            source=item['source']
            if source['source_ref'] in seen:continue
            seen.add(source['source_ref'])
            # Trailing whitespace is not context; offsets remain literal.
            text=source['excerpt'].rstrip();start=source['start']
            for raw in fact.get('sources',[]):
                if raw.get('unit_id')!=source['unit_id'] or raw.get('row_no') is None:continue
                row=next((r for r in item.get('table_rows',[]) if r['row_no']==raw['row_no']),None)
                if not row:continue
                excerpt=source['excerpt'][row['start']-source['start']:row['end']-source['start']].rstrip()
                # Do not trust a classification row number after projection
                # drift: at least its explicit time/name anchor must match.
                anchors=[v for k,v in (raw.get('field_spans') or {}).items() if k in ('time','start_time','name') and v in excerpt]
                if anchors:text=excerpt;start=row['start']
            if text:citations.append({'source_ref':source['source_ref'],
                'start':start,'end':start+len(text),'excerpt':text})
        return {'text':'；'.join(f'{FIELD_LABELS.get(k,k)}：{v}' for k,v in fact['fields'].items() if v is not None and v!=''),
            'citations':citations,'candidate_ids':[fact['occurrence_id']],
            'corrected':False,'uncertainty':''}

    def unique_drafts(self, facts):
        """Exact text is deterministic equivalence; paraphrases need the model.

        Both paths still require overlapping physical ranges. Keep every actual
        receipt when one returned location was read more than once.
        """
        output=[];groups={}
        for fact in facts:
            sources=self.gate(fact)
            if not sources:
                self.gap('草稿未通过出处或限定语核验',draft_index=len(output),
                         code=self.gate_diagnostics[-1]['reason'] if self.gate_diagnostics else 'empty_citations')
                continue
            groups.setdefault(fact['text'],[]).append(str(len(output)))
            output.append({**fact,'citations':[{k:s[k] for k in ('source_ref','start','end','excerpt')} for s in sources]})
        return self.merge_duplicate_groups(output,list(groups.values()))

    async def organize(self, question, drafts, clues):
        # Organization owns order only. It cannot delete facts, invent citations
        # or consume the window with duplicate full receipts.
        drafts=self.unique_drafts(drafts)
        kept=[]
        for f in drafts:
            decision=question_scope(question,f['text'])
            if decision=='irrelevant':self.scope_decisions.append({'text':f['text'],'decision':decision,'stage':'organize_rule'})
            else:kept.append(f)
        drafts=kept
        entries=[{'id':str(i),'text':f['text']} for i,f in enumerate(drafts)]
        body={'question':question,'facts':entries}
        try:
            ordered=await self.call('compose',body)
            ids=list(dict.fromkeys(i for i in ordered['ordered_ids'] if i in {e['id'] for e in entries}))
            ids.extend(e['id'] for e in entries if e['id'] not in ids)
            decisions={s['id']:s['decision'] for s in ordered.get('selections',[])
                if sum(x['id']==s['id'] for x in ordered.get('selections',[]))==1}
            for i,decision in decisions.items():
                if i in ids:self.scope_decisions.append({'id':i,'decision':decision,'stage':'organize_model'})
            # Unknown/missing scope decisions remain candidates for the strict
            # verifier; only explicit irrelevant entries are filtered here.
            keep=[i for i in ids if decisions.get(i)!='irrelevant']
            arranged=[drafts[int(i)] for i in keep]
            mapping={i:str(n) for n,i in enumerate(keep)}
            groups=[[mapping[i] for i in g if i in mapping] for g in ordered.get('duplicate_groups',[])]
            return self.merge_duplicate_groups(arranged,groups),clues+ordered['clues']
        except BudgetStop as exc:
            self.gap('组织未完成，全部候选继续核对',detail=str(exc),candidate_count=len(drafts))
            return drafts,clues

    def annotate_repeats(self):
        for i,a in enumerate(self.facts):
            for b in self.facts[i+1:]:
                equivalent=a['text']==b['text'] or (a['text'],b['text']) in self.repeat_pairs or (b['text'],a['text']) in self.repeat_pairs
                if not equivalent or self.same_location(a['sources'],b['sources']):continue
                for left,right in ((a,b),(b,a)):
                    refs=left.setdefault('also_seen',[])
                    if right['id'] not in refs:refs.append(right['id'])
                    from app.services.patient_record_runtime_source import location_text
                    note='另见 '+right['id']+'（'+ '、'.join(dict.fromkeys(location_text(s) for s in right['sources']))+'）'
                    if note not in left.get('notice',''):left['notice']='；'.join(x for x in (left.get('notice',''),note) if x)

    def verify_payload(self, facts):
        originals={};locations={}
        entries=[]
        for fact in facts:
            refs=[]
            for source in fact['sources']:
                receipt=self.sources[source['source_ref']]
                # Exact evidence and complete assertion-bearing context, shared
                # once per receipt rather than repeated for every classified row.
                a,b=source.get('_window') or match_window(receipt['excerpt'],source['start']-receipt['start'],source['end']-receipt['start'])
                window={**receipt,'start':receipt['start']+a,'end':receipt['start']+b,'excerpt':receipt['excerpt'][a:b]}
                location=tuple(window.get(k) for k in ('version_id','parse_run_id','unit_id','representation','start','end'))
                original_ref=locations.setdefault(location,f'o{len(locations)+1}')
                originals[original_ref]={k:window.get(k) for k in
                    ('excerpt','start','end','page_no','quality','representation')}
                refs.append({**{k:source[k] for k in ('source_ref','start','end')},'original_ref':original_ref,'excerpt':source['excerpt']})
            entries.append({'id':fact['id'],'text':fact['text'],'sources':refs,
                'candidate_ids':fact['candidate_ids'],'uncertainty':fact.get('uncertainty','')})
        context=[];seen=set();size=0
        if '手术' in self.question:
            # Relative dates need the actual dated operation narrative, not a
            # classification date or the question's own assumption. Keep whole
            # returned clauses (including planned/negated procedures).
            for receipt in self.sources.values():
                text=receipt['excerpt']
                key=(receipt['unit_id'],receipt['representation'],text)
                if key in seen or not re.search(r'\d{4}[-年]\d',text) or not re.search(r'手术|麻醉|介入',text):continue
                if len(text.encode())>1200 or size+len(text.encode())>2400:continue
                if any(receipt.get(k)!=self.context.get(k) for k in ('version_id','parse_run_id','encounter_id')):continue
                if not valid_subset(receipt,{},qa_run_id=self.context['qa_run_id'],user_id=self.context['user_id']):continue
                seen.add(key);size+=len(text.encode())
                context.append({k:receipt[k] for k in ('source_ref','start','end','excerpt','page_no')})
        document_ids={self.document_for(s).get('document_id') for f in facts for s in f['sources']}
        document_ids.discard(None)
        for receipt in self.sources.values():
            text=receipt['excerpt'];key=(receipt['unit_id'],receipt['representation'],text)
            if key in seen or not re.search(r'\d{4}[-年/.]\d',text):continue
            if self.document_for(receipt).get('document_id') not in document_ids:continue
            if len(text.encode())>500 or size+len(text.encode())>2400:continue
            if not valid_subset(receipt,{},qa_run_id=self.context['qa_run_id'],user_id=self.context['user_id']):continue
            if any(receipt.get(k)!=self.context.get(k) for k in ('version_id','parse_run_id','encounter_id')):continue
            seen.add(key);size+=len(text.encode())
            context.append({k:receipt[k] for k in ('source_ref','start','end','excerpt','page_no')})
        return {'question':self.question,'facts':entries,'originals':originals,'question_context':context}

    @staticmethod
    def all_parts_supported(verdicts, expected):
        return len(verdicts)==expected and all(v and v['status']=='supported' and all(v['checks'].values()) for v in verdicts)

    async def verification_batches(self, facts):
        def fits(items):
            return input_bound('verify',{**self.verify_payload(items),
                'source_kind':'patient_record','source_id':self.context['version_id']})<=LIMITS['verify'][1]
        units=[]
        for fact in self.coverage_order(facts):
            pending=[fact];parts=[]
            while pending:
                part=pending.pop(0)
                if fits([part]):parts.append(part);continue
                sources=part['sources']
                if len(sources)>1:
                    mid=len(sources)//2
                    pending[:0]=[{**part,'sources':sources[:mid]},{**part,'sources':sources[mid:]}]
                else:
                    src=sources[0];receipt=self.sources[src['source_ref']]
                    a,b=src.get('_window') or match_window(receipt['excerpt'],src['start']-receipt['start'],src['end']-receipt['start'])
                    if b-a<=1:
                        self.gap('事实表述或元数据超预算，拆分原文后仍无法核验',fact_id=fact['id'])
                        parts=[];pending=[];break
                    mid=(a+b)//2
                    for left,right in reversed(((a,mid),(mid,b))):
                        # These are literal subsets of the original returned
                        # receipt. The parent is publishable only if EVERY part
                        # has all six checks; a partial reading cannot pass it.
                        piece={**src,'start':receipt['start']+left,'end':receipt['start']+right,
                               'excerpt':receipt['excerpt'][left:right],'_window':(left,right)}
                        pending.insert(0,{**part,'sources':[piece]})
            if len(parts)>1:
                self.gap('核验原文已拆分，须全部分片通过',fact_id=fact['id'],parts=len(parts))
                for i,part in enumerate(parts):
                    part={**part,'id':f"{fact['id']}.part{i+1}",'parent_id':fact['id'],'part_count':len(parts)}
                    units.append(part)
            else:units.extend(parts)
        batch=[]
        for part in units:
            if batch and (len(batch)>=25 or not fits(batch+[part])):
                yield batch;batch=[]
            batch.append(part)
        if batch:yield batch

    def gate(self,fact):
        if search_assertion(fact):
            self.gate_diagnostics.append({'reason':'search_process_or_absence_assertion'})
            return None
        sources=[]
        for citation in fact['citations']:
            source=self.sources.get(citation['source_ref'])
            resolved,reason=resolve_excerpt(source,citation,qa_run_id=self.context['qa_run_id'],user_id=self.context['user_id'])
            audit={'source_ref':citation['source_ref'],'claimed_range':[citation.get('start'),citation.get('end')],
                   'returned_range':[source['start'],source['end']] if source else None,'reason':reason}
            self.gate_diagnostics.append(audit)
            if not resolved:return None
            citation=resolved
            if any(source.get(k)!=self.context.get(k) for k in ('version_id','parse_run_id','encounter_id')):
                audit['reason']='binding_mismatch';return None
            # Preserve complete assertion-bearing clauses even when a model
            # chooses an inner excerpt that cuts off its negation or plan prefix.
            import re
            excerpt=citation['excerpt']
            if not excerpt:return None
            # Offset intersection avoids treating unrelated clauses in a long
            # receipt as qualifiers of an ordinary quoted row.
            a=citation['start']-source['start'];b=citation['end']-source['start']
            relevant=[m.group() for m in re.finditer(r'[^。；;\n]+',source['excerpt']) if m.start()<b and m.end()>a]
            for clause in relevant:
                if any(m.group() not in fact['text'] for m in MARKERS.finditer(clause)):
                    audit['reason']='assertion_marker_missing'
                    return None
            start=citation.get('start',source['start']);end=citation.get('end',source['end'])
            sources.append({**source,'start':start,'end':end,'excerpt':excerpt})
        return sources

    async def run(self,question,focus=(),recent=()):
        try:
            return await asyncio.wait_for(self._run(question,focus,recent),
                max(.001,self.deadline-self.clock()))
        except TimeoutError:
            self.gap('总墙钟时间达到300秒；未核对范围不发布',step=self.stage)
            return self.result('partial')

    async def _run(self,question,focus=(),recent=()):
        self.question=question;status=None;draft=[];clues=[]
        try:
            await self.check();await self.step(1)
            overview=await self.tool('overview')
            for kind in ('failed_pages','unfinished_pages','low_confidence_pages','needs_review_pages'):
                if overview.get(kind):self.gap('原页质量或处理缺口',kind=kind,pages=overview[kind])
            expanded=await self.call('expand',{'question':question,
                'overview':{k:overview.get(k) for k in ('dimensions','classification_status')},'recent':list(recent)})
            # Use the actual overview directory; model sees compact type counts
            # below during extraction, not a fabricated source of evidence.
            self.context['directory']=overview.get('directory') or self.context.get('directory',{})
            self.categories=list(dict.fromkeys(expanded['categories']))
            words=self.merge_terms(expanded['terms'],'system',48)
            words+=self.merge_terms(focus,'user',max(0,48-len(words)))
            if not words:raise Fatal('系统未生成可用查找词')
            await self.step(2);classified=[]
            if not expanded['categories']:self.gap('没有可扫描的分类类别')
            for category in dict.fromkeys(expanded['categories']):
                if category not in DIMENSIONS:self.gap('展开类别无效',category=category);continue
                items,available,_=await self.pages('list_records',category=category,page_size=200)
                if available!='complete':self.gap('分类不可用',category=category)
                classified.extend(items)
            base={'question':question,'terms':words}
            filtered,deferred=prefilter_records(classified,question,words,expanded['categories'])
            self.prefilter={'scanned':len(classified),'candidates':len(filtered),'deferred_ids':deferred}
            if deferred:self.gap('分类预筛未做语义核对',unprocessed_ids=deferred)
            compact=[{'id':f['occurrence_id'],'dimension':f['dimension'],'fields':f['fields']} for f in filtered]
            indexed={f['occurrence_id']:f for f in classified};selection_decisions={}
            async for batch in self.batches('select','records',compact,base):
                try:
                    chosen=await self.call('select',{**base,'records':batch})
                    decisions={s['id']:s['decision'] for s in chosen['selections']}
                    selection_decisions.update(decisions)
                    for f in batch:
                        decision=decisions.get(f['id'])
                        if decision is None:self.gap('分类未完成语义筛选',item_id=f['id'])
                        if retain_for_reading(question,indexed[f['id']],decision):self.selected[f['id']]=indexed[f['id']]
                except BudgetStop as exc:self.gap(str(exc),stage='select',unprocessed_ids=[f['id'] for f in batch])
            # Unscreened classification is still only a candidate. Do not lose
            # a whole later category merely because the select slots ran out.
            for f in filtered:
                if f['occurrence_id'] not in selection_decisions:
                    self.selected[f['occurrence_id']]=f
            # Every selected candidate is read, regardless of table coverage.
            candidates=[];candidate_reads={}
            for fid,f in self.selected.items():
                originals=[]
                for source in f.get('sources',[]):
                    location=tuple(source.get(k) for k in ('version_id','parse_run_id','unit_id','page_no','row_no','occurrence_id'))
                    if location not in candidate_reads:candidate_reads[location]=await self.read(source['source_ref'])
                    originals.extend(candidate_reads[location])
                originals.extend(await self.document_context(f))
                candidates.append(self.classified_draft(f,originals))
                self.classification_reads.extend(originals)
            self.prefilter.update(selected=len(self.selected),direct_candidates=len(candidates))
            await self.step(3)
            supplement,clues=await self.search_extract(words,'extract')
            await self.step(4)
            draft,clues=await self.organize(question,candidates+supplement,clues)
            await self.step(5)
            for round_no in range(1,3):
                if not clues:break
                try:
                    planned=await self.call('followup',{'question':question,'clues':clues,'searched':words})
                    new=self.merge_terms(planned['terms'],f'followup_{round_no}',8)
                    if not new:break
                    self.rounds=round_no;await self.emit()
                    extra,clues=await self.search_extract(new,'follow_extract');draft.extend(extra);words+=new
                except BudgetStop as exc:
                    self.gap(str(exc),stage='followup');break
            await self.step(6)
            accepted=[];seen=set();physical={}
            for fact in self.unique_drafts(draft):
                if question_scope(question,fact['text'])=='irrelevant':
                    self.scope_decisions.append({'text':fact['text'],'decision':'irrelevant','stage':'pre_verify_rule'});continue
                key=encoded({'text':fact['text'],'citations':fact['citations'],
                             'candidate_ids':sorted(fact['candidate_ids'])})
                if key in seen:continue
                seen.add(key);sources=self.gate(fact)
                fid=f'f{len(seen)}'
                if not sources:
                    self.verification.append({'id':fid,'status':'rejected','reason':'出处成员关系或限定语不一致'})
                    self.gap('草稿未通过出处或限定语核验',fact_id=fid);continue
                location=encoded({'text':fact['text'],'candidate_ids':sorted(fact['candidate_ids']),'sources':sorted([
                    {k:s.get(k) for k in ('version_id','parse_run_id','unit_id','representation','start','end','excerpt')}
                    for s in sources],key=encoded)})
                if location in physical:
                    prior=physical[location]
                    prior['candidate_ids']=list(dict.fromkeys(prior['candidate_ids']+fact['candidate_ids']))
                    prior['corrected']=prior['corrected'] or fact['corrected']
                    continue
                item={**fact,'citations':[{k:s[k] for k in ('source_ref','start','end','excerpt')} for s in sources],
                      'id':fid,'sources':sources};physical[location]=item;accepted.append(item)
            by_id={f['id']:f for f in accepted};part_verdicts={};expected={}
            async for batch in self.verification_batches(accepted):
                for entry in batch:expected[entry.get('parent_id',entry['id'])]=entry.get('part_count',1)
                try:
                    data=await self.call('verify',self.verify_payload(batch))
                    verdicts={v['id']:v for v in data['verdicts'] if sum(x['id']==v['id'] for x in data['verdicts'])==1}
                    for entry in batch:
                        parent=entry.get('parent_id',entry['id']);fact=by_id[parent]
                        verdict=verdicts.get(entry['id']);self.verification.append(verdict or {'id':entry['id'],'status':'unverifiable'})
                        part_verdicts.setdefault(parent,[]).append(verdict)
                        for src in fact['sources']:
                            did=self.document_for(src).get('document_id')
                            if did in self.coverage and parent not in self.coverage[did]['verified_ids']:
                                self.coverage[did]['verified_ids'].append(parent)
                except BudgetStop as exc:self.gap(str(exc),stage='verify',unverified_ids=[f['id'] for f in batch])
            for fid,verdicts in part_verdicts.items():
                fact=by_id[fid]
                if self.all_parts_supported(verdicts,expected[fid]) and not search_assertion(fact) and question_scope(question,fact['text'])!='irrelevant':
                    notice=[]
                    if any(s.get('scan_origin') or s.get('recognition')=='ocr' for s in fact['sources']):notice.append(SCAN_HINT)
                    if any(s.get('page_handwriting_signal') for s in fact['sources']):notice.append(HANDWRITING_HINT)
                    linked=[i for i in fact['candidate_ids'] if i in self.selected]
                    self.facts.append({**fact,'origin':'classification' if linked else 'original',
                        'candidate_ids':linked,'corrected':bool(linked and fact['corrected']),
                        'verification':'supported','notice':'；'.join(notice)})
                else:self.gap('事实未通过语义核验',fact_id=fid)
            self.annotate_repeats()
            await self.check()
        except Cancelled:status='cancelled';self.facts=[];self.gap('用户已取消')
        except BudgetStop as exc:status='partial';self.gap(str(exc),step=self.stage)
        except Fatal as exc:status='failed';self.facts=[];self.gap(str(exc))
        except Exception as exc:status='failed';self.facts=[];self.gap('运行失败',error=type(exc).__name__)
        return self.result(status)

    def result(self,status=None):
        from app.services.patient_record_qa_presentation import present_answer
        if self.steps:self.steps[-1]['elapsed_seconds']=round(self.clock()-self.steps[-1]['started'],3)
        for item in self.terms:
            if item['status']=='pending':item.update(status='unchecked',reason='运行停止，尚未检查')
        for item in self.terms:
            item['classification_scanned']=self.scanned['list_records']
            read_keys={(s.get('unit_id'),s.get('representation'),s.get('page_no'))
                       for ref in item['read_refs'] if (s:=self.sources.get(ref))}
            item['fact_ids']=[f['id'] for f in self.facts if any(
                (s.get('unit_id'),s.get('representation'),s.get('page_no')) in read_keys for s in f['sources'])]
        counts={'classification':sum(f['origin']=='classification' for f in self.facts),
                'original':sum(f['origin']=='original' for f in self.facts),
                'corrected':sum(f['corrected'] for f in self.facts)}
        raw={**{k:self.context[k] for k in ('source_kind','source_metadata') if k in self.context},'kind':'patient_record_qa','qa_run_id':self.context['qa_run_id'],
            'version_id':self.context['version_id'],'status':status or ('partial' if self.gaps else 'complete' if self.facts else 'insufficient'),
            'facts':self.facts,'gaps':self.gaps,'steps':self.steps,
            'budget':{'calls':self.calls,'input_reserved':sum(c['input_reserved'] for c in self.calls),
                'output_reserved':sum(c['output_reserved'] for c in self.calls),'elapsed_seconds':round(self.clock()-self.started,3)},
            'checklist':{'terms':self.terms,'counts':counts,'skipped':self.skipped,'followup_rounds':self.rounds,
                         'tools':self.tool_log,'scanned':dict(self.scanned),'prefilter':self.prefilter},
            'verification':self.verification,'citation_checks':self.gate_diagnostics,'document_coverage':self.coverage,
            'scope_decisions':self.scope_decisions,'duplicate_audit':self.duplicate_audit,
            'notice':'只回答本版病历记载，不判断临床合理性；在本版已查范围内未找到不等于患者没有。'}
        return present_answer(getattr(self,'question',''),raw,self.sources,self.selected,
                              self.context.get('directory',{}).get('items',[]),self.categories)
