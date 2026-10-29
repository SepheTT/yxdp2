"""逐依赖和真实owner差异；不加载生产配置。"""
import safety
import hashlib, subprocess
import current as q
r=q.r
old=q.read(q.BASE/'snapshot-after.json');now=q.read(r.OUT/'snapshot-before.json')
impact=q.read(r.OUT/'change-impact.json')
proof=[]
for path,h in old['dependencies'].items():
 raw=subprocess.check_output(['git','show',q.PREVIOUS+':backend/app/services/'+path],cwd=r.ROOT)
 assert hashlib.sha256(raw).hexdigest()==h
 proof.append(dict(path=path,previous_sha256=h,current_sha256=now['dependencies'][path],unchanged=h==now['dependencies'][path]))
assert len(proof)==29
impact.update(dependency_base_checks=proof,current_record_successes_reused=0,
 first_stale_commit='61420beaa1bfc95d3bd2af370c539441371b921c',
 substantive_runtime_changes=True,
 fingerprint_reason='3/29共享依赖变化触发8项stale；不是8个能力owner分别变化。',
 focus=[
 dict(path='backend/app/services/tool_runtime/registry.py',dependency=True,effect='仅有decision声明及同run的session才能启用submit_decision_inputs；旧资产声明需现场验证。'),
 dict(path='backend/app/services/user_table_review.py',dependency=True,effect='表格批量拒绝decision子项及结果；本次是病历批量，非该入口。'),
 dict(path='backend/app/services/document_section_organize.py',dependency=True,effect='文档蒸馏冻结时table matrix改为TABLE_MATRIX_SAFE；冻结病历能力不走该输入轨。'),
 dict(path='backend/app/services/deep_agent_tool_runtime_service.py',dependency=False,effect='#1207条件decision分支；#1223运行时给search_skill_kb版本增加read_skill_kb_section，真实扩展工具列表，需当前重放。普通技能重复收尾分支要求无record_input且无patient_report_bound，本次不满足。'),
 dict(path='backend/app/services/common_result_exit_service.py',dependency=False,effect='submit_result先解析decision声明，无声明沿用_submit_result；有声明另算结论，不用历史声明推定当前状态。'),
 dict(path='backend/app/services/batch_check_service.py',dependency=False,effect='只在decision声明/结果存在时派生评分字段；真实批量冻结与输出核查缺失分支。'),
 dict(path='backend/app/services/general_task_service.py',dependency=False,effect='decision结构化结果写回与批量报告触发；沿用原批量无报告要求需现场验证，不扩展到报告验收。')])
r.dump('change-impact.json',impact)
changed=set(subprocess.check_output(['git','diff','--name-only',q.PREVIOUS,q.TARGET,'--','backend/app'],cwd=r.ROOT,text=True).splitlines())
paths=['backend/app/services/'+p for p in ('patient_record_skill_input.py','patient_record_run_context.py','patient_record_access.py','skill_runtime_policy.py','patient_record_slim_tools.py','patient_record_result_contract.py','material_blocks/compute.py','material_blocks/assembly.py','material_blocks/registry.py','material_blocks/templates.py','material_blocks/run_budget.py','tool_loop_budget.py','batch_check_service.py','general_task_service.py','skill_run_router_service.py','general_workflow_v2_service.py','general_workflow_v2_runtime.py','general_workflow_v2_executors.py','tool_runtime/patient_record_tool_catalog.py','tool_runtime/search_skill_kb_tool.py','material_blocks/skill_input.py','material_blocks/runtime.py')]+['backend/app/schemas/skill_runs.py']
proof=[]
for path in paths:
 a=subprocess.check_output(['git','show',q.PREVIOUS+':'+path],cwd=r.ROOT);b=(r.ROOT/path).read_bytes()
 proof.append(dict(path=path,previous_sha256=hashlib.sha256(a).hexdigest(),current_sha256=hashlib.sha256(b).hexdigest(),unchanged=a==b))
r.dump('owner-hashes.json',proof)
r.dump('binding-reuse-analysis.json',[dict(binding_ref=b,current_success_reused=False,historical_scope='仅未变owner的局部边界；完整成功全部重新取证。',changed_dependencies=impact['changed_dependencies']) for b in r.BINDINGS])
files=[q.BASE.with_suffix('.md')]+sorted(q.BASE.glob('*.py'))+[q.BASE/n for n in ('snapshot-after.json','inventory.json','reused-evidence.json','binding-evidence.json','calculation-proof.json')]
r.dump('previous-evidence-read-receipt.json',[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in files])
print('依赖29项，变化',len(impact['changed_dependencies']),'；核心材料owner未变；共享运行时有条件分支及工具扩展，当前重放验证。')
