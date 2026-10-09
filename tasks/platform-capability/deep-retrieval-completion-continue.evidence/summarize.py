import json,re,hashlib,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
summary={}
for name in ['before','python','platform-missing-deps','platform','node','all']:
 p=OUT/(name+'.log');e=OUT/(name+'-exit.json')
 if not p.exists():continue
 text=p.read_text();data=json.loads(e.read_text()) if e.exists() else {}
 data['unittest_summaries']=re.findall(r'Ran (\d+) tests? in ([\d.]+)s',text)
 data['skipped_tests']=re.findall(r'^(test_.*?\.\.\. skipped .*?)$',text,re.M)
 data['pytest_summaries']=re.findall(r'=+ (\d+ passed.*?) =+',text)
 for key in ['tests','pass','fail','cancelled','skipped','todo']:
  matches=re.findall(r'^# '+key+r' (\d+)$',text,re.M)
  if matches:data['node_'+key]=int(matches[-1])
 summary[name]=data
for q in ['Q10','Q11']:
 p=OUT/(q+'-live.json')
 if not p.exists():continue
 j=json.loads(p.read_text());decisions=[t for t in j['tools'] if t.get('parent_decision')]
 summary[q]={k:j[k] for k in ['run_id','session_id','error_code','turn_seconds','stream_seconds','call_count']}
 summary[q]['parent_decisions']=[t['parent_decision'] for t in decisions]
 summary[q]['qualified']=any(r['qualified'] for r in j['completion_receipts'])
 summary[q]['answer_outcome']=(j.get('artifact') or {}).get('composable_response_parts',{}).get('answer_outcome')
 summary[q]['model_calls']=[{'model':m,'config_version':v,'count':sum(c['model_name']==m and c['config_version']==v for c in j['calls'])} for m,v in sorted(set((c['model_name'],c['config_version']) for c in j['calls']))]
(OUT/'verification-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
files=subprocess.check_output(['git','diff','--name-only'],cwd=ROOT,text=True).splitlines()
files+=['backend/tests/unit/test_deep_retrieval_completion_continue.py','backend/tests/fixtures/deep_retrieval_completion_continue.json']
manifest={f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files}
(OUT/'source-hashes.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(summary,ensure_ascii=False,indent=2))
