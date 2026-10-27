"""核对上一轮证据的基线与本次diff起点；不把旧revision默认为新基线。"""
import safety
import hashlib
import subprocess
import current as q
r=q.r
previous=q.read(q.BASE/'snapshot-after.json');current=q.read(r.OUT/'snapshot-before.json')
impact=q.read(r.OUT/'change-impact.json')
checks=[]
for p,h in previous['dependencies'].items():
    raw=subprocess.check_output(['git','show',q.PREVIOUS+':backend/app/services/'+p],cwd=r.ROOT)
    actual=hashlib.sha256(raw).hexdigest();assert actual==h
    checks.append(dict(path=p,previous_evidence_sha256=h,diff_base_sha256=actual,equal=True))
assert impact['changed_dependencies']==['agent_controlled_excerpt_contract_service.py']
assert len(impact['bindings'])==8 and all(x['changed'] for x in impact['bindings'])
impact.update(previous_evidence_revision=previous['code_revision'],previous_evidence_dependencies_match_e90302afd=True,
    dependency_base_checks=checks,
    affected_production_files=['backend/app/api/v1/chat.py','backend/app/services/agent_controlled_excerpt_contract_service.py','backend/app/services/library_document_chat_service.py'],
    current_record_successes_reused=0,
    current_replay_scope=['正式批量原三项输入','粘连时刻原单元算术','原版单跑','29项预取材料','8项预取计算'],
    qfo_call_sites=[dict(path='backend/app/services/source_qa_service.py',line=41),dict(path='backend/app/services/agent_runtime_phase6_host_service.py',line=642)],
    qfo_owner_direct_record_runtime_call=False,
    unchanged_record_owner_proof_ref='reused-owner-hashes.json',context_owner_regression_ref='context-consistency.json',
    rationale='共享指纹依赖变化令8项stale，不等于8个业务owner都变。成功计数仍按用户门槛全部重取；未变化权限/容量/分页边界只历史局部复用。')
r.dump('change-impact.json',impact)
r.dump('collection-limitations.json',[dict(action='只读ps pid/lstart/comm补充进程启动时间',result='operation_not_permitted',permission_escalation=False,impact='不改变原验收口径；监听PID/cwd和HEAD/字节可核，启动时间仅用户11:42重启说明。')])
print('旧证据到e90302afd依赖一致',len(checks),'项；本次依赖变化1项/绑定变化8项')
