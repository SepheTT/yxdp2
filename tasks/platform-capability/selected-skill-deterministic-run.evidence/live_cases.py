"""A/B and PPI regression, only synthetic content, persist safe outcome facts."""
import json,time,uuid,hashlib
from pathlib import Path
LABEL='【合成说明书，仅供系统验证】示例片\n【适应症】用于示例病症。\n【禁忌】1. 对本品任何成分过敏者禁用。2. 严重肝功能不全者禁用。3. 妊娠期妇女禁用。\n【用法用量】口服，一次1片，一日2次。'
SP=Path('/private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/adf39573-044a-4822-8b18-bd9f12d6dab4/scratchpad')
def obj(v):return json.loads(v) if isinstance(v,str) else (v or {})
def run_cases(client,api,read,out,target):
 submitted=[];results=[]
 def create(title):
  r=client.post(api+'/chat/sessions',json={'session_type':'chat','title':title});r.raise_for_status()
  return (r.json().get('data') or r.json())['session_id']
 def send(tag,sid,payload,mode='enhanced'):
  body={**payload,'source_qa_mode':mode,'client_message_id':payload.get('client_message_id') or str(uuid.uuid4())}
  submitted.append({'tag':tag,'session_id':sid,'client_message_id':body['client_message_id']})
  (out/'live-submitted.json').write_text(json.dumps(submitted,indent=2))
  print('live turn submitted',tag,flush=True);start=time.monotonic()
  with client.stream('POST',api+f'/chat/sessions/{sid}/messages',json=body) as r:
   status=r.status_code
   if status!=200:raise RuntimeError(f'case {tag} HTTP {status}')
   for _ in r.iter_lines():pass
  turns=read('SELECT turn_id,state,runtime_run_id,error_code,dispatch_context_json FROM chat_agent_turns WHERE chat_session_id=%s AND client_message_id=%s',(sid,body['client_message_id']))
  direct = not turns
  if direct:
   user=read('SELECT created_at,tool_args_json FROM chat_messages WHERE session_id=%s AND client_message_id=%s',(sid,body['client_message_id']))[0]
   frozen=obj(user['tool_args_json']).get('selected_skill_target') or {'skill_id':body.get('requested_skill_id'),'skill_version_id':body.get('requested_skill_version_id')}
   t={'state':'terminal','runtime_run_id':None,'error_code':None}
   run=None;ctx={'execution_request':body['content'],'structured_skill_target':frozen,'answer_mode':'enhanced'}
  else:
   t=turns[0];run=t['runtime_run_id'];ctx=obj(t.pop('dispatch_context_json'))
  tools=read('SELECT i.tool_name,r.status,r.effect_committed,r.error_code,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at',(run,))
  kids=read("SELECT run_id,skill_id,skill_version_id,status,inputs_json FROM general_runs WHERE options_json::jsonb->>'parent_agent_run_id'=%s OR parent_run_id=%s ORDER BY created_at",(run,run)) if not direct else read("SELECT run_id,skill_id,skill_version_id,status,inputs_json FROM general_runs WHERE options_json::jsonb->>'chat_session_id'=%s AND created_at>=%s ORDER BY created_at",(sid,user['created_at']))
  original=ctx.get('execution_request') or body['content']
  safe_children=[{k:v for k,v in kid.items() if k!='inputs_json'}|{'input_matches_execution_request':obj(kid['inputs_json']).get('input_text')==original,'input_contains_execution_request':original in str(obj(kid['inputs_json']).get('input_text') or '')} for kid in kids]
  receipts=read('SELECT completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s',(run,))
  final=read("SELECT content FROM chat_messages WHERE session_id=%s AND role='assistant' AND message_type='text' ORDER BY seq DESC LIMIT 1",(sid,))
  proof={'execution_owner':'existing_pinned_skill_executor' if direct else 'pi_v1','tag':tag,'http_status':status,'seconds':round(time.monotonic()-start,2),'turn':t,'answer_mode':ctx.get('answer_mode'),'structured_skill_target':ctx.get('structured_skill_target'),'source_qa_dispatch_present':'source_qa' in ctx,'tools':[{k:v for k,v in x.items() if k!='result_json'} for x in tools],'children':safe_children,'completion':receipts,'final_text_present':bool(final and final[0]['content']),'execution_request_sha256':hashlib.sha256(original.encode()).hexdigest()}
  if body.get('requested_skill_id'):
   proof['pass']=bool(t['state']=='terminal' and t['error_code'] is None and any(k['skill_id']==body['requested_skill_id'] and k['skill_version_id']==(ctx.get('structured_skill_target') or {}).get('skill_version_id') and k['status']=='success' and k['input_matches_execution_request'] for k in safe_children) and (direct or any(r['qualified'] for r in receipts)))
  results.append(proof);(out/'live-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2,default=str))
  print('live turn result',tag,'children',[(k['status'],k['input_matches_execution_request']) for k in safe_children],'pass',proof.get('pass'),flush=True)
  return t,tools
 sa=create('确定性选择-A-合成说明书')
 send('A',sa,{'content':'使用【走查：说明书禁忌要点摘录】能力，请输入指令：请摘录下面这份说明书的禁忌要点。\n'+LABEL,'requested_skill_id':target['skill_id']},'source_qa')
 sb=create('确定性选择-B-已有会话')
 send('B-hello',sb,{'content':'你好，我等下要整理一份说明书。'})
 send('B',sb,{'content':'使用【走查：说明书禁忌要点摘录】能力，请输入指令：'+LABEL,'requested_skill_id':target['skill_id']})
 if (out/'final-ab-only').exists():return
 sc=create('确定性选择-PPI-合成病历')
 synthetic=(SP/'synthetic-case.txt').read_text()
 first,tools=send('PPI-discovery',sc,{'content':synthetic})
 candidates=[]
 for t in tools:
  selection=obj(t.get('result_json')).get('selection') or {}
  candidates+=selection.get('candidates') or []
 matches=[c for c in candidates if c.get('skill_name')=='PPI处方点评（通用逐项版）']
 if not matches:raise RuntimeError('PPI selection candidate absent')
 c=matches[0]
 if c['action']=='inline':
  origin=(c.get('handoff_context') or {}).get('selection_source_turn_id') or first['turn_id']
  send('PPI-selected',sc,{'content':'使用能力：'+c['skill_name'],'requested_skill_id':c['skill_id'],'requested_skill_version_id':c['skill_version_id'],'selection_source_turn_id':origin})
 else:
  h=c.get('handoff_context') or {}
  r=client.post(api+'/chat/pinned-sessions/fresh',json={'skill_id':c['skill_id'],'skill_version_id':c['skill_version_id'],'client_request_id':'capability-'+first['runtime_run_id']+':'+c['skill_id'],'original_request':synthetic,'file_ids':h.get('file_ids') or [],'referenced_file_ids':h.get('referenced_file_ids') or [],'selected_document_ids':h.get('selected_document_ids') or [],'selected_collection_ids':h.get('selected_collection_ids') or [],'parent_run_id':first['runtime_run_id'],'parent_session_id':sc,'validated_target':c['validated_target'],'archive_existing_active':False})
  r.raise_for_status();fresh=r.json().get('data') or r.json();ft=fresh['first_turn']
  send('PPI-selected',fresh['session_id'],{'content':ft['content'],'client_message_id':ft['submissionId'],'requested_skill_id':ft['requestedSkillId'],'requested_skill_version_id':ft['requestedSkillVersionId'],'selected_document_ids':ft.get('selectedDocumentIds') or [],'selected_collection_ids':ft.get('selectedCollectionIds') or []})
 if not all(r['pass'] for r in results if 'pass' in r):raise RuntimeError('selected execution verification incomplete')
