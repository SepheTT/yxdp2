"""Read-only inventory / exact single-case reproduction; no health or audit writes."""
import json, sys, hashlib
from unittest.mock import patch
from app.core.database import get_conn, fetch_all
from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog, catalog_for_authoring_session
from app.services.llm_registry_service import resolve_provider_for_model_name
from scripts.validate_general_authoring_fixtures import QualificationClient, _fixture_actor, _workflow_skill, case_workflow_v2_build

with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 actor = _fixture_actor(conn)
 catalog = catalog_for_authoring_session(build_runtime_capability_catalog(conn, user_id=actor, role='admin'), {'resources': []})
 resolved = resolve_provider_for_model_name(conn,model_name='qwen3.8-27b',task_name='general_capability_authoring_v1',capability='chat')
 # No endpoints, keys, user inventory or documents in output.
 result = {'catalog':catalog,'selected_skill':_workflow_skill(conn,actor), 'route':{key:getattr(resolved,key,None) for key in ('model_name','model_id','config_version')}, 'health':fetch_all(conn,"SELECT health_id,model_id,case_results,created_at FROM llm_capability_health WHERE health_id LIKE %s OR health_id LIKE %s",('llmh_b010e201%','llmh_b51aa051%'))}
 result['audit'] = fetch_all(conn,"SELECT request_hash,status_code,prompt_tokens,completion_tokens,generation_params_json,created_at FROM llm_call_audit WHERE task_name='general_capability_authoring_v1' AND created_at BETWEEN '2026-10-08 05:30:00+00' AND '2026-10-08 05:43:00+00' ORDER BY created_at")
 if '--live' in sys.argv:
  client = QualificationClient(record_health=False)
  import app.llm.client as transport
  original = transport.guarded_post
  wire=[]
  def capture(*args, **kwargs):
   payload=kwargs['json']
   response=original(*args, **kwargs)
   body=response.json()
   wire.append({'finish_reason':body.get('choices',[{}])[0].get('finish_reason'),'message':body.get('choices',[{}])[0].get('message'), 'usage':body.get('usage'), 'request':{key:payload.get(key) for key in ('temperature','top_p','max_tokens','seed','enable_thinking','chat_template_kwargs')}, 'messages_hash':hashlib.sha256(json.dumps(payload['messages'],ensure_ascii=False,sort_keys=True).encode()).hexdigest(), 'context':json.loads(payload['messages'][1]['content']) if len(wire)==0 else None})
   return response
  try:
   with patch.object(transport,'guarded_post',capture):
    result['detail']=case_workflow_v2_build(conn,client,resolved)
   result['status']='pass'
  except Exception as exc:
   result['status']='fail'; result['error']=f'{type(exc).__name__}: {exc}'
  result['wire']=wire; result['rounds']=client.rounds; result['attempts']=client.attempts
 print(json.dumps(result,ensure_ascii=False,default=str,indent=2))
