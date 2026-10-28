"""当前diff、29项依赖及部署字节；不加载配置。"""
import safety
import hashlib,subprocess
import current as q
r=q.r
old=q.read(q.BASE/'snapshot-after.json');now=q.read(r.OUT/'snapshot-before.json')
impact=q.read(r.OUT/'change-impact.json')
base_checks=[]
for p,h in old['dependencies'].items():
    raw=subprocess.check_output(['git','show',q.PREVIOUS+':backend/app/services/'+p],cwd=r.ROOT)
    assert hashlib.sha256(raw).hexdigest()==h
    base_checks.append(dict(path=p,previous_evidence_sha256=h,diff_base_sha256=h,equal=True))
assert len(base_checks)==29
assert impact['changed_dependencies']==['structured_table_result_service.py']
assert all(x['changed'] for x in impact['bindings'])
impact.update(previous_evidence_revision=old['code_revision'],dependency_base_checks=base_checks,current_record_successes_reused=0,
    changed_production_files=subprocess.check_output(['git','diff','--name-only',q.PREVIOUS,q.TARGET,'--','backend/app'],cwd=r.ROOT,text=True).splitlines(),
    focus=[dict(path='backend/app/services/structured_table_result_service.py',dependency=True,effect='纠正机会从每项一次放宽为每项每种缺口一次；pending为缺口列表字典、offered按(object,check,gap)去重；offered/attempts/successes仍按缺口计。核对冻结声明及当前真实轨迹是否命中。'),
      dict(path='backend/app/services/check_items_contract.py',dependency=False,effect='item_prompt说明每项每种缺口一次；额外核验部署字节。'),
      dict(pr=1193,dependency=False,effect='前端再跑一次携带原设置，无backend/app变化；本轮沿用冻结请求，不验前端。')],
    rationale='只有1/29共享依赖变化导致8项stale；全部8项成功来自44a22bee1真实运行，不把未命中纠正分支当作真实覆盖。')
r.dump('change-impact.json',impact)
# 沿用历史局部边界前先证明各owner未变。
paths=['backend/app/services/'+p for p in (
 'patient_record_skill_input.py','patient_record_run_context.py','patient_record_access.py','skill_runtime_policy.py',
 'patient_record_slim_tools.py','patient_record_result_contract.py','material_blocks/compute.py','material_blocks/assembly.py',
 'material_blocks/registry.py','material_blocks/templates.py','material_blocks/run_budget.py','tool_loop_budget.py',
 'batch_check_service.py','general_task_service.py','skill_run_router_service.py','general_workflow_v2_service.py',
 'general_workflow_v2_runtime.py','general_workflow_v2_executors.py','tool_runtime/patient_record_tool_catalog.py',
 'tool_runtime/search_skill_kb_tool.py','material_blocks/skill_input.py','material_blocks/runtime.py')]+['backend/app/schemas/skill_runs.py']
proof=[]
for p in paths:
 a=subprocess.check_output(['git','show',q.PREVIOUS+':'+p],cwd=r.ROOT);b=(r.ROOT/p).read_bytes();assert a==b
 proof.append(dict(path=p,previous_sha256=hashlib.sha256(a).hexdigest(),current_sha256=hashlib.sha256(b).hexdigest(),unchanged=True))
r.dump('reused-owner-hashes.json',proof)
previous=q.read(q.BASE/'reused-evidence.json')
for case in previous:
 case.update(scope='历史局部边界；不计入44a22bee1成功数量。',prior_analysis_ref=str((q.BASE/'reused-evidence.json').relative_to(r.ROOT)),reason='相关owner本次逐字节未变，仅沿用原限定解释。当前输入/材料/引用/算术/批量全部重取。')
r.dump('reused-evidence.json',previous)
r.dump('binding-reuse-analysis.json',[dict(binding_ref=b,current_success_reused=False,changed_dependency='structured_table_result_service.py',affected_owner_direct_check='correction-path-proof.json',historical_scope='仅未变owner的权限/容量/分页历史边界；当前完整成功不复用。') for b in r.BINDINGS])
files=[q.BASE.with_suffix('.md'),q.BASE.with_suffix('.registration-draft.json')]+sorted(q.BASE.glob('*.py'))+[q.BASE/n for n in ('snapshot-after.json','inventory.json','reused-evidence.json','binding-evidence.json','calculation-proof.json')]
r.dump('previous-evidence-read-receipt.json',[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in files])
print('Diff核对完成；29依赖变化1项；8指纹变化；未变owner',len(proof))
