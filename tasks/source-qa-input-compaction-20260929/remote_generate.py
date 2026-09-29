"""Isolated stdin diagnostic: read-only route resolution, direct HTTP, no audit writes."""
import ast, contextlib, hashlib, inspect, json, time
import httpx
from app.core import config
config._load_env_file=lambda path:None
from app.core import database
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row
settings=config.get_settings()
database._pool=ConnectionPool(conninfo=settings.pg_dsn,min_size=1,max_size=1,
 kwargs={'row_factory':dict_row,'options':'-c default_transaction_read_only=on'})
original_get_conn=database.get_conn
@contextlib.contextmanager
def read_conn():
 with original_get_conn() as c:
  c.execute('SET TRANSACTION READ ONLY')
  assert c.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']=='on'
  yield c
database.get_conn=read_conn
from app.llm.registry_runtime import resolve_chat_completion_target
from app.llm.request_options import apply_llm_request_options
from app.core.forbidden_models import assert_model_allowed,assert_api_base_allowed

def emit(x): print(json.dumps(x,ensure_ascii=False),flush=True)
from app.services import source_qa_service as production_qa
from app.services.source_qa_contract import parse_answer, CITATION_FORMAT_POLICY
production_source=inspect.getsource(production_qa)
job=next(n for n in ast.parse(production_source).body if isinstance(n,ast.AsyncFunctionDef) and n.name=='run_source_qa_job')
assignments={}
for node in ast.walk(job):
 if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id in {'payload','messages','input_bytes'}:
  name=node.targets[0].id
  assert name not in assignments
  assignments[name]=node
assert set(assignments)=={'payload','messages','input_bytes'}
construction=ast.Module(body=[assignments[k] for k in ['payload','messages','input_bytes']],type_ignores=[])
construction_code=compile(ast.fix_missing_locations(construction),'<production-message-construction>','exec')
def generation_messages(frozen,sources,traces,feedback,can_lookup):
 scope=dict(frozen=frozen,sources=sources,traces=traces,feedback=feedback,can_lookup=can_lookup)
 exec(construction_code,production_qa.__dict__,scope)
 return scope['messages'],scope['input_bytes']
for item in INPUT['items']:
 assert 'model_view_policy' not in item['frozen']
 p=json.loads(item['before'][1]['content'])
 actual,size=generation_messages(item['frozen'],item['sources'],item['traces'],p['feedback'],p['can_lookup'])
 assert actual==item['before'], 'production_before_input_mismatch'
 emit({'type':'production_input_verified','number':item['number'],'identical':True,'input_bytes':size,
  'production_generation_construction_sha256':hashlib.sha256(ast.dump(construction).encode()).hexdigest(),
  'production_generation_construction':ast.unparse(construction),
  'production_service_sha256':hashlib.sha256(production_source.encode()).hexdigest(),
  'production_parser_sha256':hashlib.sha256(inspect.getsource(parse_answer).encode()).hexdigest()})
targets=[]
for item in INPUT['items']:
 f=item['frozen'];sid=f['chat_session_id']
 t=resolve_chat_completion_target(task_name='default_agent_turn_v1',source_context={
  'source_kind':'chat_session','source_id':sid,'session_id':sid})
 assert t.model_name.lower()=='qwen3.8-27b'
 assert t.qwen36_thinking_mode in {'off','disabled'}
 assert t.registry_mode=='true'
 assert_model_allowed(t.model_name,where='isolated compaction evaluation')
 assert_api_base_allowed(t.api_base,where='isolated compaction evaluation')
 targets.append(t)
 emit({'type':'route','number':item['number'],'model':t.model_name,'thinking':t.qwen36_thinking_mode,
  'registry_mode':t.registry_mode,'provider_id':str(t.resolved.provider_id),
  'config_version':t.resolved.config_version,'endpoint_sha256':hashlib.sha256(t.api_base.encode()).hexdigest(),
  'temperature':0.1,'max_tokens':4096,'enable_thinking':False,'sql_read_only':True,'dotenv':False})
if not INPUT['execute']:raise SystemExit(0)
count=0
with httpx.Client(timeout=httpx.Timeout(180.0,connect=15.0),transport=httpx.HTTPTransport(retries=0),follow_redirects=False) as client:
 for item,t in zip(INPUT['items'],targets):
  for arm in item['arms']:
   payload={'model':t.model_name,'messages':arm['messages'],'temperature':0.1,'max_tokens':4096,
            'stream':True,'stream_options':{'include_usage':True}}
   apply_llm_request_options(payload,model_name=t.model_name,qwen36_thinking_mode=t.qwen36_thinking_mode,
     reasoning_split=t.settings.llm_reasoning_split,legacy_enable_thinking=False)
   assert payload.get('enable_thinking') is False
   assert count<10;count+=1
   emit({'type':'call_started','number':item['number'],'label':arm['label'],'ordinal':count,
     'request_sha256':hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
     'enable_thinking':False,'temperature':payload['temperature'],'max_tokens':payload['max_tokens']})
   start=time.monotonic();raw='';usage={};finish=None;done=False;error=None;reasoning_chars=0;first=None
   try:
    with client.stream('POST',t.url,headers={'Authorization':'Bearer '+t.api_key,'Content-Type':'application/json'},json=payload) as response:
     response.raise_for_status()
     for line in response.iter_lines():
      if not line.startswith('data:'):continue
      data=line[5:].strip()
      if data=='[DONE]':done=True;continue
      event=json.loads(data)
      if event.get('usage'):usage=event['usage']
      for choice in event.get('choices',[]):
       delta=choice.get('delta') or {}
       if delta.get('content'):
        if first is None:first=time.monotonic()-start
        raw+=delta['content']
       reasoning_chars+=len(delta.get('reasoning_content') or '')
       if choice.get('finish_reason'):finish=choice['finish_reason']
   except Exception as e:error=type(e).__name__  # Do not leak endpoint/key from exception text.
   parsed=None;parse_error=None
   try:
    parsed=parse_answer(raw,item['sources'],transport_complete=done and finish=='stop' and error is None,
      normalize_citation_ranges=item['frozen'].get('citation_format_policy')==CITATION_FORMAT_POLICY)
   except Exception as e:parse_error=type(e).__name__+': '+str(e)
   emit({'type':'result','number':item['number'],'label':arm['label'],'raw':raw,'usage':usage,
     'parsed':parsed,'parse_error':parse_error,
     'seconds':time.monotonic()-start,'first_content_seconds':first,'finish_reason':finish,'done':done,
     'error':error,'reasoning_chars':reasoning_chars,'transport_complete':done and finish=='stop' and error is None})
emit({'type':'complete','generation_calls':count,'embedding':0,'retrieval':0,'rerank':0,'writes':0})
