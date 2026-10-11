import json
from pathlib import Path
from app.core.database import get_conn,fetch_one
from app.services.material_blocks.run_budget import estimate_tokens
root=Path('.codex-out/pastefollow/baseline3')
r=json.loads((root/'oversize-baseline.json').read_text())
with get_conn() as conn:
 h=fetch_one(conn,'SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s',(r['turns'][0]['runtime_run_id'],))
f=h['frozen_target_json'];print('has_composable_contract',isinstance(f.get('composable_qfo_contract'),dict));print('model_capacity',f.get('model_capacity'))
for p in root.rglob('*.json'):
 if 'capture' in str(p):
  capture=json.loads(p.read_text())['request']
  from app.llm.chat_stream import _build_payload
  from app.services.agent_model_gateway_service import _dispatch_target
  with get_conn() as conn:
   binding=fetch_one(conn,'SELECT route_fingerprint FROM agent_model_route_bindings WHERE session_id=%s ORDER BY binding_epoch DESC LIMIT 1',(capture['session_id'],))
  target=_dispatch_target(capture,binding)
  messages=capture['messages']; original=messages[-1]['content']
  def measure(n):
   messages[-1]['content']='x'*n+'\n仅确认收到。'
   payload,_=_build_payload(target,messages=messages,tools=capture['tools'],temperature=capture.get('temperature'),max_tokens=capture.get('max_tokens'),parallel_tool_calls=capture.get('parallel_tool_calls'),tool_choice=capture.get('tool_choice'))
   return estimate_tokens(payload)
  low,high=0,200000
  maximum=f['model_capacity']['S']
  while low<high:
   mid=(low+high+1)//2
   if measure(mid)<=maximum:low=mid
   else:high=mid-1
  metadata={'ascii_repeat_max':low,'total_chars_at_max':low+7,'estimate_at_max':measure(low),'estimate_just_over':measure(low+1),'capacity':maximum,'system_chars':len(messages[0]['content'])}
  Path('tasks/platform-capability/chat-pasted-content-followups.evidence/length-boundary.json').write_text(json.dumps(metadata,indent=2));print(metadata)
