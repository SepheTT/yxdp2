"""最终schema、真实成功门槛、文件hash、隐私及Git边界核验。"""
import safety
import hashlib
import subprocess
import sys
from pathlib import Path
import current as q
r=q.r
report=r.OUT.parent/'record-real-acceptance-2026-10-28b.md'
draft_path=r.OUT.parent/'record-real-acceptance-2026-10-28b.registration-draft.json'
draft=q.read(draft_path);snap=q.read(r.OUT/'snapshot-before.json');summary=q.read(r.OUT/'summary.json')
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(dict(schema_version='runtime_capability_acceptance_v1',records=draft['records']))
assert snap==q.read(r.OUT/'snapshot-after.json') and draft['code_revision']==q.TARGET
assert len(draft['records'])==8 and {x['binding_ref'] for x in draft['records']}==set(r.BINDINGS)
assert all(x['approved_by'] is None and x['approved_at'] is None for x in draft['records'])
assert all(x['implementation_hash']==snap['bindings'][x['binding_ref']]['implementation_hash'] and x['dependencies']==snap['dependencies'] and x['code_revision']==q.TARGET and x['result_hash']==hashlib.sha256(report.read_bytes()).hexdigest() for x in draft['records'])
assert all(x['status']=='passed' and x['metrics']['fresh_success_run_ids'] and not x['metrics']['reused_success_run_ids'] for x in draft['records'])
# 重新核验草稿引用的每项当前运行，不只检查字段存在。
binding_rows={x['binding_ref']:x for x in q.read(r.OUT/'binding-evidence.json')}
created={x['run_id']:x for x in q.read(r.OUT/'inventory.json')}
for record in draft['records']:
    binding=record['binding_ref'];fresh=record['metrics']['fresh_success_run_ids']
    assert fresh==binding_rows[binding]['fresh_success_run_ids'] and binding_rows[binding]['conclusion']=='passed'
    assert all(rid in created and created[rid]['code_revision']==q.TARGET for rid in fresh)
    for rid in fresh:
        check=q.read(r.OUT/('check-'+rid+'.json'))
        assert check['status']=='success'
        if binding!='input.list<encounter>:workflow_v2':
            assert check['completion']=='completed' and check['binding_matches_output'] and not check['citation_failures']
    if binding in ('template.check_one_record:v1:general_record_check','tool.patient_record_read_original:deep_agent'):
        assert len(set(fresh))>=3
        for rid in fresh:
            check=q.read(r.OUT/('check-'+rid+'.json'));assert check['exact_template']
            if binding=='tool.patient_record_read_original:deep_agent':
                assert check['read_original']['calls'] and check['citations'].get('read_original_citations')
                assert not any(e['tool']=='patient_record_read_original' for e in check['tool_errors'])
context=q.read(r.OUT/'context-consistency.json');frozen=q.read(r.OUT/'frozen-consistency.json')
assert context['all_contexts_and_contracts_equal'] and all(x['old_sha256']==x['current_sha256'] for x in context['context_cases']+context['contract_cases'])
assert frozen['all_general_inputs_equal'] and frozen['all_material_context_contract_fields_equal']
assert all(x['old_projection_sha256']==x['current_projection_sha256'] for x in frozen['runs'])
delivery=q.read(r.OUT/'document-delivery-proof.json')
assert delivery['all_previous_windows_preserved'] and delivery['real_initial_packet_unchanged']
assert len(delivery['real_runs'])==summary['report_count'] and len(delivery['synthetic_differential_cases'])==7
assert all(x['expected_current_range'] for x in delivery['synthetic_differential_cases'])
correction=q.read(r.OUT/'correction-path-proof.json')
assert correction['all_real_record_runs_outside_correction_path'] and correction['count_method_ast_identical']
assert len(correction['runs'])==summary['report_count']
assert q.read(r.OUT/'calculation-proof.json')['all_model_selected_calculations_retained']
assert q.read(r.OUT/'prefetch-consistency.json')['all_same']
stale=q.read(r.OUT/'stale-before.json')['stale_bindings'];assert stale==q.read(r.OUT/'stale-after.json')['stale_bindings']==sorted(r.BINDINGS)
assert q.read(r.OUT/'assets-before.json')==q.read(r.OUT/'assets-after.json') and q.read(r.OUT/'listener-before.json')==q.read(r.OUT/'listener-after.json')
ids=[x['run_id'] for x in q.read(r.OUT/'inventory.json')]
identifiers=set();private_text=set()
with r.db() as c:
    rows=c.execute('SELECT DISTINCT v.encounter_id,v.version_id,v.document_id,v.file_id,v.parse_run_id FROM encounter_versions v JOIN encounter_run_bindings b USING(version_id) WHERE b.run_id=ANY(%s)',(ids,)).fetchall()
    for row in rows:identifiers.update(x for x in row.values() if isinstance(x,str) and x)
    # Identity values are inspected in memory only; no identity or match printed.
    rows=c.execute('''SELECT confirmed_values_json FROM encounter_identity_confirmations
      WHERE version_id IN (SELECT version_id FROM encounter_run_bindings WHERE run_id=ANY(%s))''',(ids,)).fetchall()
    for row in rows:
        for field in r.obj(row['confirmed_values_json']) or []:
            value=field.get('value')
            if field.get('field') in ('patient_name','name','inpatient_no','patient_id','id_number') and isinstance(value,str) and len(value)>=2:private_text.add(value)
files=[report,draft_path]+[p for p in r.OUT.rglob('*') if p.is_file()]
assert all(not any(value in p.read_text() for value in identifiers) for p in files),'内部病历标识泄露'
# Very short names/numeric IDs can occur in hashes or code; scan standalone text lines/JSON values.
def strings(v):
    if isinstance(v,dict):return [s for x in v.values() for s in strings(x)]
    if isinstance(v,list):return [s for x in v for s in strings(x)]
    return [v] if isinstance(v,str) else []
for p in files:
    values=strings(q.read(p)) if p.suffix=='.json' else p.read_text().splitlines()
    assert not any(v==identity for v in values for identity in private_text),'身份内容泄露'
formal='backend/app/services/runtime_capability_acceptance.json'
assert (r.ROOT/formal).read_bytes()==subprocess.check_output(['git','show',q.TARGET+':'+formal],cwd=r.ROOT)
assert subprocess.check_output(['git','diff','--name-only'],cwd=r.ROOT,text=True)==''
assert subprocess.check_output(['git','diff','--cached','--name-only'],cwd=r.ROOT,text=True)==''
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=r.ROOT,text=True).strip()==q.TARGET
assert subprocess.check_output(['git','branch','--show-current'],cwd=r.ROOT,text=True).strip()=='chore/record-capability-reproof-1028b'
untracked=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=r.ROOT,text=True).splitlines()
allowed={str(x.relative_to(r.ROOT)) for x in (report,draft_path)};prefix=str(r.OUT.relative_to(r.ROOT))+'/'
assert all(x in allowed or x.startswith(prefix) for x in untracked)
active=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
assert (active/formal).read_bytes()==(r.ROOT/formal).read_bytes()
assert report.read_text().splitlines()[-1]=='verdict: READY 8/8'
result=dict(schema_valid=True,report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),draft_records=8,passed_records=8,pending_records=0,approved_by_empty=True,approved_at_empty=True,result_hashes_match=True,front_back_snapshot_equal=True,all_binding_implementation_hashes_match=True,dependencies_unchanged=True,listener_unchanged=True,frozen_assets_unchanged=True,full_record_identifier_scan_passed=True,identity_exact_value_scan_passed=True,formal_acceptance_unchanged=True,formal_acceptance_sha256=hashlib.sha256((r.ROOT/formal).read_bytes()).hexdigest(),tracked_diff_empty=True,staged_diff_empty=True,untracked_files_confined_to_task=True,head_and_branch_unchanged=True,model_calls=summary['model_totals']['calls'],minimax_calls=0,stale_before=8,stale_after=8,fresh_bindings=8,reused_binding_success_count=0)
r.dump('delivery-check.json',result)
files=[report,draft_path]+[p for p in r.OUT.rglob('*') if p.is_file() and p.name!='manifest.json']
r.dump('manifest.json',dict(method='最终全部交付字节，不含manifest自身；历史证据保留在原路径并有读入hash回执。',files=[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in sorted(files)]))
print(result)
