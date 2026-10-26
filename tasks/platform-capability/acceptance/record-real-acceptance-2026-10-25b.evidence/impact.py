"""冻结变化影响、资产及运行代码身份；仅输出白名单摘要。"""
import safety
import hashlib,json,subprocess
import reproof as r
prior=r.OUT.parent/'record-real-acceptance-2026-10-25.evidence'
before=json.loads((r.OUT/'snapshot-before.json').read_text())
old=json.loads((prior/'snapshot-before.json').read_text())
changed=[p for p,v in before['dependencies'].items() if v!=old['dependencies'].get(p)]
assert changed==['patient_record_result_contract.py']
files=['deep_agent_tool_runtime_service.py','material_blocks/skill_input.py','tool_loop_budget.py','runtime_limits.py',
 'tool_runtime/bound_document_input.py','encounter_skill_run_launch.py','patient_record_skill_input.py',
 'patient_record_access.py','general_task_service.py','skill_runtime_policy.py','batch_check_service.py',
 'workflow_v2_encounter_input.py','patient_record_publish_service.py','patient_record_slim_tools.py']
files=['backend/app/services/'+p for p in files]+['backend/app/api/v1/skill_runs.py',
 'backend/tests/unit/test_record_findings_self_stop.py','backend/app/services/patient_record_result_contract.py']
rows={}
active=r.Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
for name in files:
 raw=(r.ROOT/name).read_bytes()
 h=hashlib.sha256(raw).hexdigest()
 oldraw=subprocess.check_output(['git','show',old['code_revision']+':'+name],cwd=r.ROOT)
 headraw=subprocess.check_output(['git','show',before['code_revision']+':'+name],cwd=r.ROOT)
 rows[name]=dict(sha256=h,matches_head=raw==headraw,matches_active=raw==(active/name).read_bytes(),
  unchanged_since_morning=raw==oldraw)
 assert rows[name]['matches_head'] and rows[name]['matches_active']
 assert rows[name]['unchanged_since_morning'] or name.endswith('/patient_record_result_contract.py')
assets=json.loads((prior/'assets-observed.json').read_text())
with r.db() as c:
 observed=[]
 for oldasset in assets:
  row=c.execute('SELECT s.skill_id,s.status,v.skill_version_id,v.is_published,v.snapshot_digest FROM skills s JOIN skill_versions v USING(skill_id) WHERE v.skill_version_id=%s',
    (oldasset['skill_version_id'],)).fetchone()
  assert dict(row)==oldasset
  observed.append(dict(row))
r.dump('assets-observed.json',observed)
r.dump('change-impact.json',dict(from_revision=old['code_revision'],to_revision=before['code_revision'],
 changed_dependencies=changed,dependency_count=len(before['dependencies']),verified_sources=rows,
 production_diff=subprocess.check_output(['git','diff','--name-only',old['code_revision'],before['code_revision'],'--','backend/'],cwd=r.ROOT,text=True).splitlines(),
 prior_evidence='tasks/platform-capability/acceptance/record-real-acceptance-2026-10-25.evidence',
 decision='报告形状接受条件发生变化，真实报告和精确绑定重跑；未变的入参/权限拒绝、取消、容量拒绝、原文非法页、第7次读取前守卫仅复用相应局部证据，不复用旧报告完成度。'))
print('变化依赖',changed,'代码身份核验',len(rows),'资产一致',len(observed))
