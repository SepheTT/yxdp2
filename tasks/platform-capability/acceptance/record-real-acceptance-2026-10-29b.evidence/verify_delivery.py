"""最终核验：8项当前证据、正式hash/元数据、旧证据不变、隐私与范围。"""
import safety
import hashlib,json,subprocess,sys
import current as q
r=q.r
report=r.OUT.with_suffix('.md');formal=r.ROOT/'backend/app/services/runtime_capability_acceptance.json'
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
index=q.read(formal);AcceptanceIndex.model_validate(index)
assert q.read(r.OUT/'snapshot-before.json')==q.read(r.OUT/'snapshot-after.json')
assert q.read(r.OUT/'assets-before.json')==q.read(r.OUT/'assets-after.json')
assert q.read(r.OUT/'listener-before.json')==q.read(r.OUT/'listener-after.json')
bindings=q.read(r.OUT/'binding-evidence.json');assert len(bindings)==8
assert {b['binding_ref'] for b in bindings}==set(r.BINDINGS) and all(b['conclusion']=='READY' for b in bindings)
items=q.read(r.OUT/'inventory.json');ids=[x['run_id'] for x in items]
assert len(ids)>=10 and len(ids)==len(set(ids))
for b in bindings:
 assert b['code_revision']==q.TARGET and b['fresh_success_run_ids'] and not b['reused_success_run_ids']
 for rid in b['fresh_success_run_ids']:
  it=next(x for x in items if x['run_id']==rid);assert it['code_revision']==q.TARGET
  if b['binding_ref']=='input.list<encounter>:workflow_v2':
   batch=q.read(r.OUT/('batch-'+rid+'.json'))
   assert batch['all_input_matching'] and len(batch['items'])==3
   assert sum(x['status']=='failed' and not x['child_run_id'] and x['error_code']=='workflow_batch_record_unavailable' for x in batch['items'])==1
   assert all(x['status']=='success' and x['analysis_completion']=='completed' for x in batch['items'] if x['child_run_id'])
  else:
   check=q.read(r.OUT/('check-'+rid+'.json'))
   assert check['status']=='success' and check['completion']=='completed' and check['binding_matches_output'] and not check['citation_failures']
 if b['binding_ref']=='tool.patient_record_read_original:deep_agent':
  assert len(b['fresh_success_run_ids'])>=3
  for rid in b['fresh_success_run_ids']:
   check=q.read(r.OUT/('check-'+rid+'.json'))
   assert check['exact_template'] and check['read_original']['calls'] and check['citations']['read_original_citations']
   assert not any(e['tool']=='patient_record_read_original' for e in check['tool_errors'])
proof=q.read(r.OUT/'section-basis-diagnosis.json')
assert proof['previous_two_failures_confirmed'] and proof['current_two_4459_inputs_identical'] and proof['current_two_4459_complete']
assert proof['current_basis_not_returned_count']==0 and proof['current_retained_section_first_count']>0
contract=q.read(r.OUT/'section-basis-contract-proof.json')
assert len(contract['cases'])==6 and all(x['current_accepted']==x['expected'] for x in contract['cases'])
identity=q.read(r.OUT/'runtime-identity-supplement.json')
assert identity['current_file_count']==104 and identity['runtime_files_equal']==103 and identity['all_runtime_workspace_main_git_bytes_equal']
assert len(identity['intentionally_changed_metadata'])==1
assert q.read(r.OUT/'registration-disposition.json')['written']
stale=q.read(r.OUT/'stale-after.json');assert stale['stale_count']==0 and stale['raw_stdout']=='\n' and stale['all_binding_hashes_match_live_api']
assert q.read(r.OUT/'unit-tests.json')['successful'] and q.read(r.OUT/'registration-unit-tests.json')['successful']
original=json.loads(subprocess.check_output(['git','show',q.TARGET+':'+str(formal.relative_to(r.ROOT))],cwd=r.ROOT))
assert len(index['records'])==len(original['records'])
report_hash=hashlib.sha256(report.read_bytes()).hexdigest();snap=q.read(r.OUT/'snapshot-before.json')
count=0
for row,old in zip(index['records'],original['records']):
 assert row['record_id']==old['record_id']
 if row.get('binding_ref') not in r.BINDINGS:assert row==old;continue
 count+=1;b=row['binding_ref']
 assert row['status']=='passed' and row['code_revision']==q.TARGET
 assert row['result_hash']==report_hash and row['result_ref']==str(report.relative_to(r.ROOT))
 assert row['implementation_hash']==snap['bindings'][b]['implementation_hash'] and row['dependencies']==snap['dependencies']
 assert row['approved_by']=='Ryan（Claude 代审，10-24 用户授权）' and row['approved_at']
 assert row['metrics']['fresh_success_run_ids']==next(x for x in bindings if x['binding_ref']==b)['fresh_success_run_ids']
 assert row['metrics']['current_tests_run']==q.read(r.OUT/'unit-tests.json')['tests_run']
assert count==8
preserved=q.read(r.OUT/'original-29-preservation.json')
assert all(hashlib.sha256((r.ROOT/p).read_bytes()).hexdigest()==h for p,h in preserved.items())
identifiers=set();private_text=set()
with r.db() as c:
 rows=c.execute('SELECT DISTINCT v.encounter_id,v.version_id,v.document_id,v.file_id,v.parse_run_id FROM encounter_versions v JOIN encounter_run_bindings b USING(version_id) WHERE b.run_id=ANY(%s)',(ids,)).fetchall()
 for row in rows:identifiers.update(x for x in row.values() if isinstance(x,str) and x)
 rows=c.execute('SELECT confirmed_values_json FROM encounter_identity_confirmations WHERE version_id IN (SELECT version_id FROM encounter_run_bindings WHERE run_id=ANY(%s))',(ids,)).fetchall()
 for row in rows:
  for field in r.obj(row['confirmed_values_json']) or []:
   value=field.get('value')
   if field.get('field') in ('patient_name','name','inpatient_no','patient_id','id_number') and isinstance(value,str) and len(value)>=2:private_text.add(value)
files=[report,formal]+[p for p in r.OUT.rglob('*') if p.is_file()]
assert all(not any(value in p.read_text() for value in identifiers) for p in files),'private identifier leak'
def strings(v):
 if isinstance(v,dict):return [s for x in v.values() for s in strings(x)]
 if isinstance(v,list):return [s for x in v for s in strings(x)]
 return [v] if isinstance(v,str) else []
for p in files:
 values=strings(q.read(p)) if p.suffix=='.json' else p.read_text().splitlines()
 assert not any(v==identity for v in values for identity in private_text),'private identity leak'
assert subprocess.check_output(['git','diff','--name-only'],cwd=r.ROOT,text=True).splitlines()==[str(formal.relative_to(r.ROOT))]
assert subprocess.check_output(['git','diff','--cached','--name-only'],cwd=r.ROOT,text=True)==''
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r.ROOT,text=True).strip()==q.TARGET
assert subprocess.check_output(['git','rev-parse','origin/main'],cwd=r.ROOT,text=True).strip()==q.TARGET
assert subprocess.check_output(['git','branch','--show-current'],cwd=r.ROOT,text=True).strip()=='chore/capability-reproof-566'
assert subprocess.check_output(['git','-C',str(q.ACTIVE),'rev-parse','HEAD'],text=True).strip()==q.TARGET
assert subprocess.check_output(['git','-C',str(q.ACTIVE),'show','HEAD:backend/app/services/runtime_capability_acceptance.json'])==(q.ACTIVE/'backend/app/services/runtime_capability_acceptance.json').read_bytes()
untracked=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=r.ROOT,text=True).splitlines()
prefix=str(r.OUT.relative_to(r.ROOT))+'/'
oldprefix=str(q.BASE.relative_to(r.ROOT))+'/'
assert all(x in (str(report.relative_to(r.ROOT)),str(q.BASE.with_suffix('.md').relative_to(r.ROOT))) or x.startswith((prefix,oldprefix)) for x in untracked)
link=r.ROOT/'frontend/node_modules'
assert link.is_symlink() and str(link.readlink())=='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'
assert report.read_text().splitlines()[-1]=='verdict: READY；READY 8/8，NOT READY 0/8'
result=dict(verdict='READY',ready_bindings=8,not_ready_bindings=0,stale_before=8,stale_after=0,formal_updated_record_count=count,other_acceptance_records_unchanged=True,old_29_preserved_file_count=len(preserved),old_29_all_hashes_unchanged=True,production_logic_diff_empty=True,staged_diff_empty=True,head_branch_unchanged=True,frontend_symlink_unchanged=True,new_files_confined_to_task=True,privacy_scans_passed=True,schema_valid=True,front_back_snapshot_equal=True,frozen_assets_unchanged=True,listener_unchanged=True,main_checkout_registry_unchanged=True,report_sha256=report_hash,formal_sha256=hashlib.sha256(formal.read_bytes()).hexdigest(),test_result=q.read(r.OUT/'unit-tests.json'),registration_tests=q.read(r.OUT/'registration-unit-tests.json'),created_run_count=len(ids),model_totals=q.read(r.OUT/'summary.json')['model_totals'])
r.dump('delivery-check.json',result)
files=[report]+[p for p in r.OUT.rglob('*') if p.is_file() and p.name!='manifest.json']
r.dump('manifest.json',dict(method='Final task files excluding manifest itself; formal index separately hashed in delivery-check.',files=[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in sorted(files)]))
print(json.dumps(result,ensure_ascii=False))
