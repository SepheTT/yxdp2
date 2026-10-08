"""Local exact transport A/B of the captured middle-machine first request."""
import json, sys, hashlib
from pathlib import Path
from unittest.mock import patch
from app.core.config import _load_env_file
for p in (Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.env'),Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.env')):
 _load_env_file(p)
from app.core.database import get_conn
from app.services.general_authoring_session_service import _WORKFLOW_V2_SYSTEM_PROMPT
from app.services.general_authoring_agent_service import workflow_v2_tool_schemas, _tool_definitions, _V2_TOOL_DESCRIPTIONS, _REPLY_SCHEMA
from app.services.llm_registry_service import resolve_provider_for_model_name
from scripts.validate_general_authoring_fixtures import QualificationClient
import app.llm.client as transport
mode=sys.argv[1]
d=json.loads(Path('tasks/evidence/authoring-empty-tool-20261008/middle-before.json').read_text())
context=d['wire'][0]['context']
if mode=='projected':
 context['runtime_capability_catalog']={key:context['runtime_capability_catalog'][key] for key in ('schema_version','catalog_revision','availability_scope','selection_policy')}
schemas=workflow_v2_tool_schemas(); schemas['respond_authoring_turn']=_REPLY_SCHEMA
schemas['finalize_workflow_candidate']['properties']['open_questions']={'type':'array','items':{'type':'string','minLength':1},'description':'不阻塞构建的可选细节、默认值及待补资料备注；需要决定构建内容时改用 respond_authoring_turn ask。'}
tools=_tool_definitions(list(schemas),schemas,{**_V2_TOOL_DESCRIPTIONS,'respond_authoring_turn':'提一个解决歧义的短问题，或说明不支持；结束本轮，不生成候选。'})
original=transport.guarded_post; wire=[]
def capture(*a, **kw):
 r=original(*a,**kw); body=r.json(); wire.append({'finish_reason':body['choices'][0]['finish_reason'],'message':body['choices'][0]['message'],'usage':body.get('usage'),'request_hash':hashlib.sha256(json.dumps(kw['json'],ensure_ascii=False,sort_keys=True).encode()).hexdigest()}); return r
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 resolved=resolve_provider_for_model_name(conn,model_name='qwen3.8-27b',task_name='general_capability_authoring_v1',capability='chat')
 client=QualificationClient(record_health=False)
 with patch.object(transport,'guarded_post',capture):
  response=client.chat_tools_exact(task_name='general_capability_authoring_v1',resolved=resolved,messages=[{'role':'system','content':_WORKFLOW_V2_SYSTEM_PROMPT},{'role':'user','content':json.dumps(context,ensure_ascii=False)}],tools=tools,budget_seconds=180)
print(json.dumps({'mode':mode,'context_chars':len(json.dumps(context,ensure_ascii=False)),'wire':wire,'response':response,'attempts':client.attempts},ensure_ascii=False,indent=2))
