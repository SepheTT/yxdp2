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
    focus=[dict(path='backend/app/services/tool_runtime/document_delivery.py',dependency=False,effect='字符串source命中的return_window/send_window不再被跳过；核对冻结资产实际adapter、当前真实交付范围、旧新同输入差分。'),
      dict(path='backend/app/services/structured_table_result_service.py',dependency=True,effect='append_items时记录host_reference_checks，reference_tool_basis_missing可纠正一次；冻结病历非check_items资产，不把表格合同分支当已真实覆盖。'),
      dict(path='backend/app/services/check_items_contract.py',dependency=False,effect='参考资料缺引新增可纠正gap；同上，不碰PPI资产。'),
      dict(paths=['backend/app/retrieval/pg_fts.py','backend/app/services/document_version_scope_service.py','backend/app/services/document_retrieval_gateway.py','backend/app/core/config.py'],dependency=False,effect='关键词有界探测、文档状态字段投影、检索时限15秒；现有病历KB实际读取/引用重新核对，不扩展性能压测。'),
      dict(paths=['backend/app/services/agent_composable_delivery_service.py','backend/app/services/agent_composable_parent_boundary_service.py','backend/app/services/agent_controlled_excerpt_tool_service.py','backend/app/services/document_source_quote_publication_service.py','backend/app/services/document_evidence_presentation_service.py','backend/app/services/document_source_limited_explanation_service.py'],dependency=False,effect='普通聊天资料覆盖及检索失败投影，不是本轮冻结病历主执行轨；未声称聊天验收。'),
      dict(paths=['backend/app/api/v1/library.py','backend/app/services/library_file_service.py','backend/app/services/library_folder_service.py','backend/app/core/knowledge_reference_policy.py','backend/app/services/authoring_assist_service.py'],dependency=False,effect='资料库目录/界面/参考来源资格、作者审查；不创建/改接线。冻结资产与上下文当前只读核对。'),
      dict(path='backend/app/services/runtime_capability_acceptance.json',dependency=False,effect='上一轮已批准登记为当前基线；本轮不修改。')],
    rationale='只有1/29共享依赖变化导致8项stale。额外交付owner虽不在依赖仍单列核对；全部8项当前成功重新取得，不把历史成功或未命中分支当当前成功。')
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
 case.update(scope='历史局部边界；不计入f7155c884成功数量。',prior_analysis_ref=str((q.BASE/'reused-evidence.json').relative_to(r.ROOT)),reason='相关owner本次逐字节未变，仅沿用原限定解释。当前输入/材料/引用/算术/批量全部重取。')
r.dump('reused-evidence.json',previous)
r.dump('binding-reuse-analysis.json',[dict(binding_ref=b,current_success_reused=False,changed_dependency='structured_table_result_service.py',affected_owner_direct_check='document-delivery-proof.json',historical_scope='仅未变owner的权限/容量/分页历史边界；当前完整成功不复用。') for b in r.BINDINGS])
files=[q.BASE.with_suffix('.md'),q.BASE.with_suffix('.registration-draft.json')]+sorted(q.BASE.glob('*.py'))+[q.BASE/n for n in ('snapshot-after.json','inventory.json','reused-evidence.json','binding-evidence.json','calculation-proof.json')]
r.dump('previous-evidence-read-receipt.json',[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size) for p in files])
print('Diff核对完成；29依赖变化1项；8指纹变化；未变owner',len(proof))
