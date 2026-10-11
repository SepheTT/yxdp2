import json,hashlib
from pathlib import Path
out=Path(__file__).resolve().parent;root=out.parents[2]
original=(root/'.codex-out/synthetic-case.txt').read_text();body=original.rstrip()[:-len('点评PPI')].rstrip()
rows=[]
for phase in ['before','after','final']:
 cases={}
 for p in (out/phase).glob('*message-*.json'):
  if 'submitted' not in p.name:
   d=json.loads(p.read_text())
   for t in d['turns']:cases[t['runtime_run_id']]=d['case']
 for p in (out/phase/'captures').glob('*.json'):
  request=json.loads(p.read_text())['request'];messages=request.get('messages',[])
  preflight=None
  for m in messages:
   content=m.get('content')
   if not isinstance(content,str): continue
   try: value=json.loads(content)
   except (json.JSONDecodeError,TypeError):continue
   if isinstance(value,dict) and str(value.get('schema_version','')).startswith('default-agent-composable-completion-preflight/'):
    preflight=value;break
  if preflight is None:continue
  sources=preflight.get('conversation_user_messages') or []
  rows.append({'phase':phase,'case':cases.get(request['run_id']),'capture':p.name,'source_messages':len(sources),'complete_pasted_body_delivered':any(body in s for s in sources),'source_lengths':[len(s) for s in sources],'candidate_chars':len(preflight.get('candidate_text','')),'body_sha256':hashlib.sha256(body.encode()).hexdigest(),'question_request_chars':len(preflight.get('user_request',''))})
(out/'model-visible-user-inputs.json').write_text(json.dumps(rows,indent=2));print(json.dumps(rows))
