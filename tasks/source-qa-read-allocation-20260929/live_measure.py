"""stdin-only diagnostic. INPUT injected by launch_live.py; no production files written."""
import contextlib
import copy
import datetime
import functools
import hashlib
import importlib
import json
import sys
import threading
import time
import traceback
import types

import httpx
import psycopg
from app.core import config
config._load_env_file = lambda path: None  # Container environment only; never read .env.
from app.core import database

local = threading.local()
class TimedCursor(psycopg.Cursor):
    def execute(self, *args, **kwargs):
        started = time.monotonic()
        try:
            return super().execute(*args, **kwargs)
        finally:
            if getattr(local, 'read', None) is not None:
                local.read['db_ms'] += (time.monotonic()-started)*1000
                local.read['sql_count'] += 1

database.ConnectionPool = functools.partial(database.ConnectionPool,
    connection_class=psycopg.Connection)
# Init the diagnostic-only pool explicitly, retaining original limits and timeouts.
settings = config.get_settings()
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row
database._pool = ConnectionPool(conninfo=settings.pg_dsn,
    min_size=settings.pg_pool_min_size, max_size=settings.pg_pool_max_size,
    kwargs={'row_factory':dict_row,'cursor_factory':TimedCursor,
            'options':'-c default_transaction_read_only=on'})
raw_get_conn = database.get_conn
@contextlib.contextmanager
def read_conn():
    with raw_get_conn() as c:
        c.execute('SET TRANSACTION READ ONLY')
        assert c.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']=='on'
        yield c
database.get_conn = read_conn

# Modules exist only in this interpreter. The old implementation is from exact base SHA.
for name, source in INPUT['modules'].items():
    module = types.ModuleType(name);module.__file__ = '<diagnostic-memory>/' + name
    sys.modules[name] = module
    exec(compile(source,module.__file__,'exec'),module.__dict__)
qa=sys.modules['app.services.source_qa_service']
contract=sys.modules['app.services.source_qa_contract']
old=types.ModuleType('source_qa_baseline')
exec(compile(INPUT['baseline_service'],'<baseline-3e6a8d126>','exec'),old.__dict__)
from app.services import document_dual_layer_rag_service as dl
from app.services import document_source_reading_service as reading
from app.retrieval import vector_qdrant as qd
from app.services.source_qa_retrieval_policy import retrieval_query
from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
from app.services.reranker_settings_service import resolve_reranker_settings
rs=resolve_reranker_settings()
assert rs.reranker_backend=='remote' and rs.reranker_enabled
assert_model_allowed(settings.embedding_model_name,where='read allocation measurement')
assert_api_base_allowed(settings.embedding_api_base or settings.llm_api_base,where='read allocation measurement')
assert_model_allowed(rs.reranker_model_name,where='read allocation measurement')

counts={'lookup':{'embedding':3,'reranker':3},'initial':{'embedding':1,'reranker':1}}
# One first-question embedding is confirmed; its reranker call is conservatively
# charged because the interrupted process did not persist that counter.
phase='lookup';current={};lock=threading.Lock()
class StopMeasurement(BaseException): pass
class Captured(BaseException): pass
send=httpx.Client.send
def guard(self,request,*args,**kwargs):
    path=request.url.path.lower()
    if 'minimax' in str(request.url).lower():raise StopMeasurement('forbidden_provider')
    kind='embedding' if path.endswith('/embeddings') else 'reranker' if path.endswith('/rerank') else None
    if request.method not in ('GET','HEAD') and kind is None:
        raise StopMeasurement('unapproved_outbound')
    if kind:
        with lock:
            cap=3 if phase=='lookup' else 20
            if counts[phase][kind]>=cap or current.get(kind,0)>=1:
                raise StopMeasurement('outbound_limit_no_retry')
            counts[phase][kind]+=1;current[kind]=current.get(kind,0)+1
            print(json.dumps({'type':'outbound','phase':phase,'kind':kind,'charged_counts':counts}),flush=True)
        body=json.loads(request.content)
        assert_model_allowed(body.get('model'),where='measurement outbound')
        if body.get('enable_thinking') or body.get('thinking'):
            raise StopMeasurement('thinking_forbidden')
    return send(self,request,*args,**kwargs)
httpx.Client.send=guard
qdrant_request=qd._qdrant_request
def readonly_qdrant(method,url,payload,**kw):
    if method!='POST' or not (url.endswith('/points/search') or url.endswith('/points/query')):
        raise StopMeasurement('qdrant_write_forbidden')
    current['qdrant']=current.get('qdrant',0)+1
    if current['qdrant']>1:raise StopMeasurement('qdrant_retry_forbidden')
    kw['max_retries']=1
    return qdrant_request(method,url,payload,**kw)
qd._qdrant_request=readonly_qdrant
qd._ensure_qdrant_collection=lambda *a,**k: (_ for _ in ()).throw(StopMeasurement('collection_write_forbidden'))
qd._embed=lambda *a,**k: (_ for _ in ()).throw(StopMeasurement('implicit_embedding_forbidden'))

# Record each complete read (identity revalidation + materialization) and DB SQL time.
real_validate=reading.revalidate_query_candidates_before_model
real_read=reading.prepare_query_read
read_events=[]
def observe_validate(*a,**kw):
    event={'candidate_ids':[c['candidate_id'] for c in kw['candidates']], 'db_ms':0.,'sql_count':0,
           'started':time.monotonic()}
    read_events.append(event);local.read=event
    return real_validate(*a,**kw)
def observe_read(*a,**kw):
    try:return real_read(*a,**kw)
    finally:
        if getattr(local,'read',None) is not None:
            local.read['elapsed_ms']=(time.monotonic()-local.read.pop('started'))*1000
            local.read=None
reading.revalidate_query_candidates_before_model=observe_validate
reading.prepare_query_read=observe_read

def emit(value): print(json.dumps(value,ensure_ascii=False,default=str),flush=True)
def upgraded(f):
    value=copy.deepcopy(f)
    value.update(model_view_policy=contract.MODEL_VIEW_POLICY,
        read_allocation_policy=contract.READ_ALLOCATION_POLICY,
        supplement_input_policy=contract.SUPPLEMENT_INPUT_POLICY)
    value['hash']=contract.digest({k:v for k,v in value.items() if k!='hash'})
    contract.validate_frozen(value)
    return value

with read_conn() as c:
    q1=database.fetch_one(c,"SELECT dispatch_context_json FROM chat_agent_turns WHERE chat_session_id=%s AND dispatch_context_json ? 'source_qa' ORDER BY created_at DESC LIMIT 1",('86221da5-fd9e-4d6a-92d1-30d8a7b9db0f',))['dispatch_context_json']
assert q1['source_qa']==INPUT['q1']['source_qa']
original=q1['source_qa_execution'];assert len(original['sources'])==16
end=next(e['created_at'] for e in original['progress_events'] if e['label']=='生成调用结束')
remaining=original['deadline_epoch']-datetime.datetime.fromisoformat(end).timestamp()
assert 150<remaining<180
emit({'type':'preflight','module_sha256':{n:hashlib.sha256(s.encode()).hexdigest() for n,s in INPUT['modules'].items()},
    'q1_hash':q1['source_qa']['hash'],'remaining_seconds':remaining,'read_only':True,
    'embedding_model':settings.embedding_model_name,'reranker_model':rs.reranker_model_name})

if INPUT.get('preflight_only'):
    database.close_pool()
    raise SystemExit(0)

for label,query in ([] if INPUT.get('remaining_only') else [('L1','缺血性卒中 ASCVD 风险分层'),('L2','既往缺血性卒中是否属于ASCVD'),('L3','严重ASCVD事件 缺血性脑卒中史 超高危')]):
    current={};read_events=[];local.read=None
    f=upgraded(q1['source_qa']);sources=copy.deepcopy(original['sources']);traces=copy.deepcopy(original['traces'])
    budget=reading.ReadingBudget(**original['budget']);deadline=time.monotonic()+remaining
    def check():
        if time.monotonic()>=deadline:raise TimeoutError('turn_deadline')
    result={'type':'lookup','id':label,'query':query};start=time.monotonic()
    try:
        units,trace=qa.retrieve(f,query,budget,deadline,check,list(sources.values()),supplement=True,input_traces=traces)
        traces.append(trace)
        feedback={'instruction':'补查已结束；用现有证据回答并明确剩余缺口，不再请求补查。'}
        delivered=qa.admit_supplement(f,sources,units,traces,feedback)
        with read_conn() as c:qa.revalidate(c,f,sources,deadline=deadline)
        messages,size=qa.generation_messages(f,sources,traces,feedback,False)
        result.update(new_sources={k:v for k,v in sources.items() if k not in original['sources']},
            old_sources_unchanged=all(sources[k]==v for k,v in original['sources'].items()),
            input_bytes=size,delivered=delivered,trace=trace,model_sources=json.loads(messages[1]['content'])['sources'],
            read_chunk_ids=[u['chunk_id'] for u in units])
    except StopMeasurement:raise
    except Exception as e:result.update(error=type(e).__name__+':'+str(e),stack=traceback.format_exc())
    result.update(elapsed_seconds=time.monotonic()-start,calls=current,read_events=read_events,budget=vars(budget))
    emit(result)

phase='initial'
real_retrieve=dl.retrieve_dual_layer_candidates
from app.services import agent_controlled_excerpt_tool_service as excerpt
real_kwargs=excerpt._controlled_retrieval_kwargs
for number,turn_id in enumerate(INPUT['turn_ids'],1):
    if INPUT.get('remaining_only') and number == 1:continue
    current={};local.read=None;read_events=[]
    result={'type':'initial','number':number,'turn_id':turn_id}
    try:
        with read_conn() as c:
            persisted=database.fetch_one(c,"SELECT dispatch_context_json->'source_qa' AS f FROM chat_agent_turns WHERE turn_id=%s",(turn_id,))['f']
        # Same question and exact document/version scope. Compare current baseline policies,
        # not the older policy version that happened to be stored for this question.
        base=contract.freeze(question=persisted['question'],actor=persisted['actor_user_id'],
            session_id=persisted['chat_session_id'],context=persisted['context'],history=persisted['history'],scope=persisted['scope'])
        base.pop('model_view_policy');base.pop('read_allocation_policy')
        base['supplement_input_policy']=contract.LEGACY_SUPPLEMENT_INPUT_POLICY
        base['hash']=contract.digest({k:v for k,v in base.items() if k!='hash'})
        new=upgraded(base);query=retrieval_query(base['question'],base['history'],base.get('retrieval_policy'))
        result['question']=base['question'];result['document_count']=len(base['context']['documents'])
        captured={}
        def capture(*a,**kw):
            start=time.monotonic();out=real_retrieve(*a,**kw)
            captured.update(candidates=copy.deepcopy(out[0]),meta=copy.deepcopy(out[1]),seconds=time.monotonic()-start)
            raise Captured()
        dl.retrieve_dual_layer_candidates=capture
        retrieval_start=time.monotonic()
        def capture_kwargs(*a,**kw):
            out=real_kwargs(*a,**kw);captured['kwargs']=copy.deepcopy(out);return out
        excerpt._controlled_retrieval_kwargs=capture_kwargs
        try:qa.retrieve(new,query,reading.ReadingBudget(max_total_bytes=24000,max_actions=3),time.monotonic()+180,lambda:None)
        except Captured:pass
        if 'candidates' not in captured:raise ValueError('query_did_not_retrieve')
        captured['seconds']=time.monotonic()-retrieval_start
        excerpt._controlled_retrieval_kwargs=lambda *a,**kw:copy.deepcopy(captured['kwargs'])
        emit({'type':'retrieval_saved','number':number,'turn_id':turn_id,'calls':current,
            'retrieval_seconds':captured['seconds'],'candidates':captured['candidates'],'meta':captured['meta']})
        result['retrieval_seconds']=captured['seconds'];result['selection']=[c['chunk_id'] for c in captured['candidates']]
        result['retrieval_meta']=captured['meta']
        def cached(*a,**kw):return copy.deepcopy(captured['candidates']),copy.deepcopy(captured['meta'])
        dl.retrieve_dual_layer_candidates=cached
        variants=[('old',old,base),('new',qa,new)] if number%2 else [('new',qa,new),('old',old,base)]
        result['reading_order']=[v[0] for v in variants]
        for name,owner,f in variants:
            read_events=[];local.read=None
            budget=reading.ReadingBudget(max_total_bytes=24000,max_actions=3)
            deadline=time.monotonic()+180-captured['seconds']
            def check():
                if time.monotonic()>=deadline:raise TimeoutError('turn_deadline')
            start=time.monotonic()
            units,trace=owner.retrieve(f,query,budget,deadline,check)
            sources={};owner.admit_units(f,sources,units)
            read_seconds=time.monotonic()-start
            with read_conn() as c:owner.revalidate(c,f,sources,deadline=deadline)
            messages,size=owner.generation_messages(f,sources,[trace],None,True)
            result[name]={'source_count':len(sources),'input_bytes':size,'read_actions':budget.action_count,
                'read_bytes':budget.consumed_bytes,'read_seconds':read_seconds,
                'total_seconds':captured['seconds']+read_seconds,'trace':trace,
                'read_events':copy.deepcopy(read_events),'source_chunk_ids':[s['chunk_id'] for s in sources.values()]}
    except StopMeasurement:raise
    except Exception as e:result.update(error=type(e).__name__+':'+str(e),stack=traceback.format_exc())
    finally:
        dl.retrieve_dual_layer_candidates=real_retrieve
        excerpt._controlled_retrieval_kwargs=real_kwargs
    result['calls']=current;emit(result)
emit({'type':'totals','counts_charged':counts,'initial_first_reranker_actual_unknown_0_or_1':True,'generation':0,'writes':0})
database.close_pool()
