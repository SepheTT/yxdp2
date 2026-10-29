"""Verify honest blocked disposition, privacy, hashes and unchanged production files."""
import safety
import hashlib,json,subprocess,sys
import current as q
r=q.r
report=r.OUT.with_suffix('.md');formal=r.ROOT/'backend/app/services/runtime_capability_acceptance.json'
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(q.read(formal))
assert formal.read_bytes()==subprocess.check_output(['git','show',q.TARGET+':'+str(formal.relative_to(r.ROOT))],cwd=r.ROOT)
assert q.read(r.OUT/'snapshot-before.json')==q.read(r.OUT/'snapshot-after.json')
assert q.read(r.OUT/'assets-before.json')==q.read(r.OUT/'assets-after.json')
assert q.read(r.OUT/'listener-before.json')==q.read(r.OUT/'listener-after.json')
bindings=q.read(r.OUT/'binding-evidence.json');assert len(bindings)==8
assert {b['binding_ref'] for b in bindings}==set(r.BINDINGS)
assert sum(b['conclusion']=='READY' for b in bindings)==6
assert {b['binding_ref'] for b in bindings if b['conclusion']=='NOT READY'}=={'input.list<encounter>:workflow_v2','template.check_one_record:v1:general_record_check'}
items=q.read(r.OUT/'inventory.json');ids=[x['run_id'] for x in items]
assert len(ids)==11 and len(set(ids))==11
for b in bindings:
 assert b['code_revision']==q.TARGET and not b['reused_success_run_ids']
 for rid in b['fresh_success_run_ids']:
  it=next(x for x in items if x['run_id']==rid);assert it['code_revision']==q.TARGET
  check=q.read(r.OUT/('check-'+rid+'.json'))
  assert check['status']=='success' and check['completion']=='completed' and check['binding_matches_output'] and not check['citation_failures']
 if b['binding_ref']=='tool.patient_record_read_original:deep_agent':
  assert len(b['fresh_success_run_ids'])>=3
  for rid in b['fresh_success_run_ids']:
   check=q.read(r.OUT/('check-'+rid+'.json'))
   assert check['exact_template'] and check['read_original']['calls'] and check['citations']['read_original_citations']
   assert not any(e['tool']=='patient_record_read_original' for e in check['tool_errors'])
proof=q.read(r.OUT/'section-basis-diagnosis.json')
confirmed=[x for x in proof['runs'] if x['run_id']=='27b98fa4-ecdc-47d7-a724-5b2e3f1c4110']
assert len(confirmed)==1
claims=confirmed[0]['basis_not_returned'][0]['claims']
assert len(claims)==1 and claims[0]['in_actual_delivery'] and claims[0]['first_actual_delivery_tool']=='read_skill_kb_section'
contract=q.read(r.OUT/'section-basis-contract-proof.json')
assert contract['cases'][0]['basis_accepted'] and contract['cases'][1]['error_code']=='basis_not_returned_this_run'
assert q.read(r.OUT/'registration-disposition.json')['written'] is False
stale=q.read(r.OUT/'stale-after.json');assert stale['stale_count']==8 and stale['all_binding_hashes_match_live_api']
assert set(stale['stale_bindings'])==set(r.BINDINGS)
assert q.read(r.OUT/'unit-tests.json')['successful']
identifiers=set();private_text=set()
with r.db() as c:
 rows=c.execute('SELECT DISTINCT v.encounter_id,v.version_id,v.document_id,v.file_id,v.parse_run_id FROM encounter_versions v JOIN encounter_run_bindings b USING(version_id) WHERE b.run_id=ANY(%s)',(ids,)).fetchall()
 for row in rows:identifiers.update(x for x in row.values() if isinstance(x,str) and x)
 rows=c.execute('SELECT confirmed_values_json FROM encounter_identity_confirmations WHERE version_id IN (SELECT version_id FROM encounter_run_bindings WHERE run_id=ANY(%s))',(ids,)).fetchall()
 for row in rows:
  for field in r.obj(row['confirmed_values_json']) or []:
   value=field.get('value')
   if field.get('field') in ('patient_name','name','inpatient_no','patient_id','id_number') and isinstance(value,str) and len(value)>=2:private_text.add(value)
files=[report]+[p for p in r.OUT.rglob('*') if p.is_file()]
assert all(not any(value in p.read_text() for value in identifiers) for p in files),'private identifier leak'
def strings(v):
 if isinstance(v,dict):return [s for x in v.values() for s in strings(x)]
 if isinstance(v,list):return [s for x in v for s in strings(x)]
 return [v] if isinstance(v,str) else []
for p in files:
 values=strings(q.read(p)) if p.suffix=='.json' else p.read_text().splitlines()
 assert not any(v==identity for v in values for identity in private_text),'private identity leak'
assert subprocess.check_output(['git','diff','--name-only'],cwd=r.ROOT,text=True)==''
assert subprocess.check_output(['git','diff','--cached','--name-only'],cwd=r.ROOT,text=True)==''
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r.ROOT,text=True).strip()==q.TARGET
assert subprocess.check_output(['git','branch','--show-current'],cwd=r.ROOT,text=True).strip()=='chore/capability-reproof-c666'
untracked=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=r.ROOT,text=True).splitlines()
prefix=str(r.OUT.relative_to(r.ROOT))+'/'
assert all(x==str(report.relative_to(r.ROOT)) or x.startswith(prefix) for x in untracked)
link=r.ROOT/'frontend/node_modules'
assert link.is_symlink() and str(link.readlink())=='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'
assert report.read_text().splitlines()[-1]=='verdict: NOT READY；READY 6/8，NOT READY 2/8'
result=dict(verdict='NOT READY',ready_bindings=6,not_ready_bindings=2,stale_before=8,stale_after=8,formal_acceptance_unchanged=True,production_diff_empty=True,staged_diff_empty=True,head_branch_unchanged=True,frontend_symlink_unchanged=True,new_files_confined_to_task=True,privacy_scans_passed=True,schema_valid=True,front_back_snapshot_equal=True,frozen_assets_unchanged=True,listener_unchanged=True,report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),formal_sha256=hashlib.sha256(formal.read_bytes()).hexdigest(),test_result=q.read(r.OUT/'unit-tests.json'),created_run_count=len(ids),model_totals=q.read(r.OUT/'summary.json')['model_totals'])
r.dump('delivery-check.json',result)
files=[report]+[p for p in r.OUT.rglob('*') if p.is_file() and p.name!='manifest.json']
r.dump('manifest.json',dict(method='Final task files excluding manifest itself; formal index unchanged and separately hashed.',files=[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in sorted(files)]))
print(json.dumps(result,ensure_ascii=False))
