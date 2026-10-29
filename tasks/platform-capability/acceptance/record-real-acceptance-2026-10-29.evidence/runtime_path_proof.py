"""对真实冻结快照和轨迹判定新增运行分支，非仅凭共享指纹推断。"""
import safety
import collections,sys
from types import SimpleNamespace
from unittest.mock import patch
import current as q
r=q.r
sys.path.insert(0,str(r.ROOT/'backend'))
from app.core import config
proof=[]
with patch.object(config,'get_settings',return_value=SimpleNamespace()),patch.object(config,'_load_env_file',side_effect=AssertionError('禁止真实配置')),patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'):
 from app.services.decision_rules_lifecycle import declaration
 from app.services.check_items_contract import declaration as items_declaration
 from app.services.document_section_organize import section_version
 with r.db() as c:
  inventory=q.read(r.OUT/'inventory.json')
  for it in inventory:
   row=c.execute('SELECT status,inputs_json,skill_version_snapshot_json,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
   snap=r.obj(row['skill_version_snapshot_json']);steps=r.obj(row['agent_trace_json']).get('steps',[]);out=r.obj(row['output_object_json']);inputs=r.obj(row['inputs_json'])
   assert declaration(snap) is None
   counts=dict(collections.Counter(s['tool'] for s in steps if isinstance(s.get('step'),int) and isinstance(s.get('tool'),str)))
   bind=c.execute('SELECT count(*) n FROM encounter_run_bindings WHERE run_id=%s',(it['run_id'],)).fetchone()['n']
   parent=bool(inputs.get('_batch_check'))
   reports=c.execute('SELECT status,count(*) n FROM batch_reports WHERE parent_run_id=%s GROUP BY status',(it['run_id'],)).fetchall()
   assert not reports,'批量报告新路径被触发，需另分析'
   assert not out.get('decision') and not counts.get('submit_decision_inputs')
   if bind:assert items_declaration(snap) is None and not section_version(snap)
   proof.append(dict(run_id=it['run_id'],status=row['status'],encounter_bound=bool(bind),batch_parent=parent,decision_declared=False,decision_output_present=False,submit_decision_inputs_calls=0,check_items_declared=items_declaration(snap) is not None,document_section_profile=bool(section_version(snap)),record_reading_contract=(snap.get('_material_plan_snapshot') or {}).get('record_reading_contract'),read_skill_kb_section_calls=counts.get('read_skill_kb_section',0),original_read_calls=counts.get('patient_record_read_original',0),ordinary_repeat_branch_eligible=not bind and not parent,batch_report_rows=0))
result=dict(previous_revision=q.PREVIOUS,current_revision=q.TARGET,runs=proof,all_frozen_versions_without_decision=True,
 conclusion='共享运行路径确有变化。29依赖中registry新增decision工具门禁，另外两项属表格批量/文档蒸馏输入，当前未走。#1207评分分支在真实冻结快照均无decision声明时不激活；#1223可扩展search-only的工具列表，真实调用次数另列，不假称无改动或已覆盖全部新功能。核心输入/材料/计算/引用合同以当前重放检查为准。',
 owner_refs=['backend/app/services/tool_runtime/registry.py:345','backend/app/services/document_section_organize.py:218','backend/app/services/user_table_review.py:190','backend/app/services/deep_agent_tool_runtime_service.py:2503','backend/app/services/deep_agent_tool_runtime_service.py:3897','backend/app/services/deep_agent_tool_runtime_service.py:5549','backend/app/services/common_result_exit_service.py:181'],
 limitations=['无decision声明时真实评分分支不适用；不改资产强行命中。','新整节工具可用性与完整业务路径不是同一个结论；已列本轮调用次数。','普通技能重复调用收尾、表格批量、文档蒸馏和汇总报告不在本次8项验收范围。'])
r.dump('runtime-path-proof.json',result)
print('运行路径核对',len(proof),'次；decision未声明，调用整节读取',sum(x['read_skill_kb_section_calls'] for x in proof),'次。')
