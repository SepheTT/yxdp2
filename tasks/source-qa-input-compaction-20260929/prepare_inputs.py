"""Offline reconstruction and semantic equality proof; no model/network calls."""
import backend.tests
import ast, copy, hashlib, json, subprocess
from pathlib import Path
from app.services import source_qa_service as qa
from app.services import source_qa_contract as contract
from app.services.source_qa_model_view import VERSION
from app.services.document_evidence_status_service import POLICY
P=Path(__file__).parent
OLD=Path('/Users/ryan/.codex/worktrees/source-qa-read-allocation/yxdp2/tasks/source-qa-read-allocation-20260929')
def save(name,x): (P/name).write_text(json.dumps(x,ensure_ascii=False,indent=2))
def sha(x): return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
scopes={}
for file in ['two-pass-q1.jsonl','two-pass-remaining.jsonl']:
 for line in (OLD/file).open():
  r=json.loads(line)
  if r['type']=='fresh_scope': scopes[r['number']]=r['frozen']
rows={r['number']:r for r in map(json.loads,(OLD/'action24-results.jsonl').open()) if r['type']=='initial'}
items=[];proof=[]
for n in [1,2,3,10,17]:
 r=rows[n];arm=r['old'];snap=json.loads((OLD/f'action24-snapshots/Q{n:02}.json').read_text())['groups']['old']['generation_messages']
 assert snap==arm['generation_messages']
 frozen=copy.deepcopy(scopes[n]);frozen.pop('read_allocation_policy',None);frozen.pop('model_view_policy',None);frozen['hash']=contract.digest({k:v for k,v in frozen.items() if k!='hash'})
 contract.validate_frozen(frozen)
 sources=arm['sources'];traces=[arm['trace']];prior=copy.deepcopy((sources,traces))
 payload=json.loads(snap[1]['content'])
 before,bsize=qa.generation_messages(frozen,sources,traces,payload['feedback'],payload['can_lookup'])
 after_frozen=copy.deepcopy(frozen);after_frozen['model_view_policy']=VERSION;after_frozen['hash']=contract.digest({k:v for k,v in after_frozen.items() if k!='hash'})
 contract.validate_frozen(after_frozen)
 after,asize=qa.generation_messages(after_frozen,sources,traces,payload['feedback'],payload['can_lookup'])
 assert after==snap, f'compact snapshot mismatch Q{n}'
 assert prior==(sources,traces)
 a=json.loads(before[1]['content']);b=json.loads(after[1]['content'])
 assert before[0]==after[0]
 changes=[]
 def compare(x,y,path=''):
  if isinstance(x,dict):
   assert isinstance(y,dict)
   for k,v in x.items():
    if k not in y:
     assert k.endswith(('_id','_ids','_hash','_sha256')) or k in {'document_version','schema_version','contract_version','review_receipts','recognition_policy'} or (k=='scope' and path.endswith('/evidence_recognition')), (path,k)
     changes.append({'path':path+'/'+k,'change':'removed'})
    else: compare(v,y[k],path+'/'+k)
   for k in y.keys()-x.keys():
    assert k in {'notice','empty_cell_count','recognition_policy'},(path,k)
    changes.append({'path':path+'/'+k,'change':'added','value':y[k]})
  elif isinstance(x,list):
   assert len(x)==len(y),path
   for i,(xx,yy) in enumerate(zip(x,y)):compare(xx,yy,path+'/'+str(i))
  else:assert x==y,(path,x,y)
 compare(a,b)
 manifest=[]
 for x,y in zip(a['sources'],b['sources']):
  for key in ['citation','unit_ref','document_title','page_no','locator','source_type','text','evidence_role']:
   assert x.get(key)==y.get(key),(n,key)
  manifest.append({k:x.get(k) for k in ['citation','unit_ref','document_title','page_no','source_type'] }|{'text_sha256':sha(x['text'])})
 assert [x['citation'] for x in a['sources']]==list(sources)
 assert sum(m['content'].count(POLICY) for m in after)==1
 item={'number':n,'question':r['question'],'frozen':frozen,'compact_frozen':after_frozen,'sources':sources,'traces':traces,'before':before,'after':after}
 items.append(item)
 proof.append({'number':n,'sources':len(sources),'manifest':manifest,'changes':changes,'system_identical':True,'all_non_allowlisted_fields_identical':True,'raw_sources_trace_unmodified':True,'compact_equals_saved_snapshot':True,'snapshot_was_already_compact':True,'before_bytes':bsize,'after_bytes':asize,'before_sha256':sha(before),'after_sha256':sha(after),'compact_policy_occurrences':1})
save('inputs.json',items);save('input-proof.json',proof)
base=subprocess.check_output(['git','show','f84a3a07:backend/app/services/source_qa_service.py'],text=True)
current=Path('backend/app/services/source_qa_service.py').read_text()
def functions(s):return {n.name:ast.dump(n,include_attributes=False) for n in ast.parse(s).body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
a,b=functions(base),functions(current)
checks={n:a[n]==b[n] for n in ['retrieve','model_sources','admit_units','revalidate']};assert all(checks.values())
assert 'read_allocation_policy' not in Path('backend/app/services/source_qa_contract.py').read_text()
save('code-proof.json',{'baseline':'f84a3a07','unchanged_ast':checks,'freeze_has_no_read_allocation_policy':True,'head':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()})
print(json.dumps([{k:r[k] for k in ['number','sources','before_bytes','after_bytes']} for r in proof]))
