"""Fixed, bounded QA orchestration. Injected I/O also runs entirely offline.

Only verification-approved facts leave this module; progress contains counts,
never a draft. UTF-8 byte reservations conservatively bound byte-token inputs.
"""
import asyncio
import json
import time
from collections import Counter
from app.services.patient_record_qa_contract import (QAExpand, QASelect, QAFacts,
    QAFollowup, QAVerify, DIMENSIONS)
from app.services.patient_record_qa_evidence import valid_subset, table_row_covered
from app.services.patient_record_fact_assertions import MARKERS
from app.services.patient_record_scan_hint import SCAN_HINT, HANDWRITING_HINT

# stage-specific slots; follow-up extraction has its own two slots.
LIMITS = {'expand':(1,4000,2000), 'select':(2,12000,4000),
          'extract':(4,12000,4000), 'compose':(1,16000,6000),
          'followup':(2,6000,2000), 'follow_extract':(2,12000,4000),
          'verify':(4,12000,4000)}
SCHEMAS = dict(expand=QAExpand,select=QASelect,extract=QAFacts,compose=QAFacts,
               followup=QAFollowup,follow_extract=QAFacts,verify=QAVerify)
LABELS = ('展开查找项','查分类信息','查原文','整理','追线索','核对')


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
        self.started=clock(); self.deadline=self.started+300
        self.calls=[]; self.slots=Counter(); self.retry_used=False
        self.steps=[]; self.gaps=[]; self.terms=[]; self.tool_log=[]; self.sources={}
        self.selected={}; self.skipped=[]; self.verification=[]; self.facts=[]
        self.scanned=Counter();self.pending_refs=[]
        self.read_by_location={}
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
        for attempt in range(2):
            await self.check(reserve=stage!='verify')
            if len(self.calls)>=17 or sum(c['input_reserved'] for c in self.calls)+size>192000 or sum(c['output_reserved'] for c in self.calls)+out>66000:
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
                if meta.get('model_name')!='qwen3.8-27b' or meta.get('llm_mode')!='remote_exact':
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

    async def read(self,ref):
        if ref in self.read_cache:return self.read_cache[ref]
        result=await self.tool('read_original',source_ref=ref);items=list(result.get('items',[]));seen=set()
        while result.get('continuation'):
            cursor=result['continuation']
            if cursor in seen:self.gap('原文分页游标重复',source_ref=ref);break
            seen.add(cursor);result=await self.tool('read_original',continuation=cursor)
            items.extend(result.get('items',[]))
        self.read_cache[ref]=items;return items

    async def batches(self,stage,key,items,base,max_items=None):
        batch=[]
        for item in items:
            if (max_items and len(batch)>=max_items) or input_bound(stage,{**base,key:batch+[item],
                    'source_kind':'patient_record','source_id':self.context['version_id']})>LIMITS[stage][1]:
                if batch:yield batch
                batch=[]
            if input_bound(stage,{**base,key:[item],'source_kind':'patient_record','source_id':self.context['version_id']})>LIMITS[stage][1]:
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
        # Bound individual extraction pieces; preserve neighboring text through
        # overlap. Source receipts remain the complete actual tool return.
        from app.services.patient_record_tools import chunk_end
        pieces=[]
        for part in output:
            text=part['text'];offset=0
            base_start=part['start']-part['source']['start']
            while offset<len(text):
                end=chunk_end(text,offset,2200)
                source=part['source']
                pieces.append({'source_ref':source['source_ref'],
                    'start':source['start']+max(0,base_start)+offset,
                    'end':source['start']+max(0,base_start)+end,'text':text[offset:end]})
                if end==len(text):break
                offset=max(offset+1,end-80)
        return pieces

    async def search_extract(self,words,stage):
        all_items=[]
        for offset in range(0,len(words),24):
            batch=words[offset:offset+24]
            hits,status,missing=await self.pages('search',keywords=batch,include_other_text=True)
            for p in missing:self.gap('原页未能搜索',**p)
            for word in batch:
                term=next(t for t in self.terms if t['term']==word)
                matching=[h for h in hits if word in h.get('keywords',[h.get('keyword')])]
                term.update(hits=len(matching),status='unchecked' if status=='failed' or missing else 'found' if matching else 'not_found',
                    reason='查询失败或页面未检查' if status=='failed' or missing else '' if matching else '在本版已查范围内未找到')
            for hit in hits:
                for s in hit.get('sources') or [hit['source']]:
                    key=(s.get('unit_id'),s.get('representation'),s.get('page_no'))
                    if key in self.search_seen:
                        read=self.read_by_location.get(key,[])
                    else:
                        self.search_seen.add(key)
                        read=await self.read(s['source_ref']);all_items.extend(read)
                        self.read_by_location[key]=read
                    for word in [w for w in batch if w in hit.get('keywords',[hit.get('keyword')])]:
                        term=next(t for t in self.terms if t['term']==word)
                        term['read_refs'].extend(i['source']['source_ref'] for i in read)
        facts=[];clues=[];base={'question':self.question,'terms':words}
        async for batch in self.batches(stage,'originals',self.fragments(all_items),base):
            try:
                data=await self.call(stage,{**base,'originals':batch})
                facts.extend(data['facts']);clues.extend(data['clues'])
            except BudgetStop as exc:
                self.gap(str(exc),stage=stage,unprocessed_refs=[i['source_ref'] for i in batch])
        return facts,clues

    def gate(self,fact):
        sources=[]
        for citation in fact['citations']:
            source=self.sources.get(citation['source_ref'])
            if not valid_subset(source,citation,qa_run_id=self.context['qa_run_id'],user_id=self.context['user_id']):return None
            if any(source.get(k)!=self.context.get(k) for k in ('version_id','parse_run_id','encounter_id')):return None
            # Preserve complete assertion-bearing clauses even when a model
            # chooses an inner excerpt that cuts off its negation or plan prefix.
            import re
            excerpt=citation['excerpt']
            if not excerpt:return None
            clauses=re.split(r'[。；;\n]',source['excerpt'])
            relevant=[c for c in clauses if excerpt in c or c.strip() and c.strip() in excerpt]
            if not relevant:relevant=[source['excerpt']]
            for clause in relevant:
                if any(m.group() not in fact['text'] for m in MARKERS.finditer(clause)):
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
            words=self.merge_terms(expanded['terms'],'system',24)
            words+=self.merge_terms(focus,'user',max(0,24-len(words)))
            if not words:raise Fatal('系统未生成可用查找词')
            await self.step(2);classified=[]
            if not expanded['categories']:self.gap('没有可扫描的分类类别')
            for category in dict.fromkeys(expanded['categories']):
                if category not in DIMENSIONS:self.gap('展开类别无效',category=category);continue
                items,available,_=await self.pages('list_records',category=category,page_size=200)
                if available!='complete':self.gap('分类不可用',category=category)
                classified.extend(items)
            base={'question':question,'terms':words}
            compact=[{'id':f['occurrence_id'],'dimension':f['dimension'],'fields':f['fields']} for f in classified]
            indexed={f['occurrence_id']:f for f in classified}
            async for batch in self.batches('select','records',compact,base):
                try:
                    chosen=await self.call('select',{**base,'records':batch})
                    decisions={s['id']:s['decision'] for s in chosen['selections']}
                    for f in batch:
                        decision=decisions.get(f['id'])
                        if decision is None:self.gap('分类未完成语义筛选',item_id=f['id'])
                        if decision!='irrelevant':self.selected[f['id']]=indexed[f['id']]
                except BudgetStop as exc:self.gap(str(exc),stage='select',unprocessed_ids=[f['id'] for f in batch])
            # Every selected candidate is read, regardless of table coverage.
            candidates=[]
            for fid,f in self.selected.items():
                originals=[]
                for source in f.get('sources',[]):originals.extend(await self.read(source['source_ref']))
                candidates.append({'id':fid,'fields':f['fields'],'originals':[
                    {'source_ref':i['source']['source_ref'],'start':i['source']['start'],'end':i['source']['end'],
                     'text':i['text']} for i in originals]})
            await self.step(3)
            supplement,clues=await self.search_extract(words,'extract')
            await self.step(4)
            # One compose call has a finite input window. Keep all omission IDs
            # in the execution ledger, and compose only what actually fits.
            composition={'question':question,'classified':[],'supplement':[],
                         'gap_count':len(self.gaps)}
            for key,items in (('classified',candidates),('supplement',supplement)):
                for index,item in enumerate(items):
                    proposed={**composition,key:composition[key]+[item],
                        'source_kind':'patient_record','source_id':self.context['version_id']}
                    if input_bound('compose',proposed)<=LIMITS['compose'][1]:composition[key].append(item)
                    else:self.gap('组织答案输入预算不足',category=key,item_id=item.get('id',index))
            composed=await self.call('compose',composition)
            draft=composed['facts'];clues+=composed['clues']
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
            for fact in draft:
                key=encoded({'text':fact['text'],'citations':fact['citations']})
                if key in seen:continue
                seen.add(key);sources=self.gate(fact)
                fid=f'f{len(seen)}'
                if not sources:
                    self.verification.append({'id':fid,'status':'rejected','reason':'出处成员关系或限定语不一致'})
                    self.gap('草稿未通过出处或限定语核验',fact_id=fid);continue
                location=encoded({'text':fact['text'],'sources':sorted([
                    {k:s.get(k) for k in ('version_id','parse_run_id','unit_id','representation','start','end','excerpt')}
                    for s in sources],key=encoded)})
                if location in physical:
                    prior=physical[location]
                    prior['candidate_ids']=list(dict.fromkeys(prior['candidate_ids']+fact['candidate_ids']))
                    prior['corrected']=prior['corrected'] or fact['corrected']
                    continue
                item={**fact,'id':fid,'sources':sources};physical[location]=item;accepted.append(item)
            by_id={f['id']:f for f in accepted}
            verify_inputs=[]
            for fact in accepted:
                evidence=[]
                for source in fact['sources']:
                    receipt=self.sources[source['source_ref']]
                    start=source['start']-receipt['start'];end=source['end']-receipt['start']
                    evidence.append({'source_ref':source['source_ref'],'excerpt':source['excerpt'],
                        'context':receipt['excerpt'][max(0,start-160):end+160],
                        'quality':receipt.get('quality'),'page_no':receipt['page_no']})
                verify_inputs.append({'id':fact['id'],'text':fact['text'],'sources':evidence,
                                      'uncertainty':fact.get('uncertainty','')})
            async for batch in self.batches('verify','facts',verify_inputs,{'question':question},25):
                try:
                    data=await self.call('verify',{'question':question,'facts':batch})
                    verdicts={v['id']:v for v in data['verdicts'] if sum(x['id']==v['id'] for x in data['verdicts'])==1}
                    for entry in batch:
                        fact=by_id[entry['id']]
                        verdict=verdicts.get(fact['id']);self.verification.append(verdict or {'id':fact['id'],'status':'unverifiable'})
                        if verdict and verdict['status']=='supported' and all(verdict['checks'].values()):
                            notice=[]
                            if any(s.get('scan_origin') or s.get('recognition')=='ocr' for s in fact['sources']):notice.append(SCAN_HINT)
                            if any(s.get('page_handwriting_signal') for s in fact['sources']):notice.append(HANDWRITING_HINT)
                            linked=[i for i in fact['candidate_ids'] if i in self.selected]
                            self.facts.append({**fact,'origin':'classification' if linked else 'original',
                                'candidate_ids':linked,'corrected':bool(linked and fact['corrected']),
                                'verification':'supported','notice':'；'.join(notice)})
                        else:self.gap('事实未通过语义核验',fact_id=fact['id'])
                except BudgetStop as exc:self.gap(str(exc),stage='verify',unverified_ids=[f['id'] for f in batch])
            await self.check()
        except Cancelled:status='cancelled';self.facts=[];self.gap('用户已取消')
        except BudgetStop as exc:status='partial';self.gap(str(exc),step=self.stage)
        except Fatal as exc:status='failed';self.facts=[];self.gap(str(exc))
        except Exception as exc:status='failed';self.facts=[];self.gap('运行失败',error=type(exc).__name__)
        return self.result(status)

    def result(self,status=None):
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
        return {'kind':'patient_record_qa','qa_run_id':self.context['qa_run_id'],
            'version_id':self.context['version_id'],'status':status or ('partial' if self.gaps else 'complete' if self.facts else 'insufficient'),
            'facts':self.facts,'gaps':self.gaps,'steps':self.steps,
            'budget':{'calls':self.calls,'input_reserved':sum(c['input_reserved'] for c in self.calls),
                'output_reserved':sum(c['output_reserved'] for c in self.calls),'elapsed_seconds':round(self.clock()-self.started,3)},
            'checklist':{'terms':self.terms,'counts':counts,'skipped':self.skipped,'followup_rounds':self.rounds,
                         'tools':self.tool_log,'scanned':dict(self.scanned)},'verification':self.verification,
            'notice':'只回答本版病历记载，不判断临床合理性；在本版已查范围内未找到不等于患者没有。'}
