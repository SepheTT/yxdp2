"""上轮边界仅局部引用；本轮全部成功必须是当前真实运行。"""
import safety
import hashlib
import subprocess
import current as q
r=q.r
paths=['backend/app/services/'+p for p in (
 'patient_record_skill_input.py','patient_record_run_context.py','patient_record_access.py',
 'skill_runtime_policy.py','patient_record_slim_tools.py','patient_record_result_contract.py',
 'material_blocks/compute.py','material_blocks/assembly.py','material_blocks/registry.py','material_blocks/templates.py',
 'material_blocks/run_budget.py','tool_loop_budget.py','batch_check_service.py','general_task_service.py',
 'skill_run_router_service.py','general_workflow_v2_service.py','general_workflow_v2_runtime.py','general_workflow_v2_executors.py',
 'tool_runtime/patient_record_tool_catalog.py','tool_runtime/search_skill_kb_tool.py')]+['backend/app/schemas/skill_runs.py']
owners=[]
for path in paths:
    a=subprocess.check_output(['git','show',q.PREVIOUS+':'+path],cwd=r.ROOT)
    b=subprocess.check_output(['git','show',q.TARGET+':'+path],cwd=r.ROOT)
    assert a==b
    owners.append(dict(path=path,previous_sha256=hashlib.sha256(a).hexdigest(),current_sha256=hashlib.sha256(b).hexdigest(),unchanged=True))
r.dump('reused-owner-hashes.json',owners)
previous=q.read(q.BASE/'reused-evidence.json')
for case in previous:
    case['scope']='历史局部边界；不计入257d19a82成功数量。'
    case['prior_analysis_ref']=str((q.BASE/'reused-evidence.json').relative_to(r.ROOT))
    case['reason']='上一轮边界的相关owner本次逐字节未变；沿用原限定解释。当前真实输入/材料/引用/算术/批量仍独立重取。'
r.dump('reused-evidence.json',previous)
reasons=[
 '输入解析、归属和授权owner未变；当前宿主绑定重取，旧权限负例只作局部边界。',
 '工作流及批量owner未变；当前正式三项顺序、绑定、有效子项completed及不存在项失败重取。',
 '算术、宿主来源和结果合同owner未变；当前预取及动态模型选入、保留、实际交付和独立复算重取。',
 '基本信息registry/assembly未变；当前冻结原版首包完整交付重取。',
 '诊断registry/assembly未变；当前冻结原版首包完整交付重取。',
 '用药材料和词表owner未变；当前29项台账完整成功及8项计算/缺口重取。',
 '精确模板/结果合同未变；至少三例257d19a82完整成功重新取得。',
 '原文执行/观测owner未变；至少三例257d19a82原文完整成功及来源重取；不存在页/续读只沿用历史局部证据。']
r.dump('binding-reuse-analysis.json',[dict(binding_ref=b,current_success_reused=False,historical_scope=why,changed_dependency='agent_controlled_excerpt_contract_service.py',affected_owner_direct_check='context-consistency.json') for b,why in zip(r.BINDINGS,reasons)])
r.dump('historical-contract-evidence.json',dict(current_tests_run=0,reason='变化的owner用真实只读资料快照逐字段回归；其他owner字节未变，不重复历史合成测试，不将旧测试记作当前通过。',previous_ref=str((q.BASE/'historical-contract-evidence.json').relative_to(r.ROOT)),previous_sha256=hashlib.sha256((q.BASE/'historical-contract-evidence.json').read_bytes()).hexdigest()))
files=[q.BASE.with_suffix('.md'),q.BASE.with_suffix('.registration-draft.json')]
files += [q.BASE/n for n in ('inventory.json','snapshot-before.json','snapshot-after.json','binding-evidence.json','calculation-proof.json','prefetch-consistency.json','reused-evidence.json','reused-owner-hashes.json','historical-contract-evidence.json')]
files += sorted(q.BASE.glob('*.py'))
r.dump('previous-evidence-read-receipt.json',[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=len(p.read_bytes())) for p in files])
print('未变owner',len(owners),'；历史边界',len(previous),'；当前成功复用0')
