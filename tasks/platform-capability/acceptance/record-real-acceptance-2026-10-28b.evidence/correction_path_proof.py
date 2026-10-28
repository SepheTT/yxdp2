"""#1194实际命中证明；真实轨迹与旧轨迹分列，缺失字段不当作已记录的0。"""
import safety
import ast,collections,hashlib,subprocess,sys
from types import SimpleNamespace
from unittest.mock import patch
import current as q
r=q.r
sys.path.insert(0,str(r.ROOT/'backend'))
from app.core import config
path='backend/app/services/structured_table_result_service.py'
old_raw=subprocess.check_output(['git','show',q.PREVIOUS+':'+path],cwd=r.ROOT)
new_raw=(r.ROOT/path).read_bytes()
def method(raw,name):
    tree=ast.parse(raw)
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='TableRowAccumulator')
    return next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==name)
assert ast.dump(method(old_raw,'_count_item_correction'))==ast.dump(method(new_raw,'_count_item_correction'))
proof=[]
with patch.object(config,'get_settings',return_value=SimpleNamespace()), patch.object(config,'_load_env_file',side_effect=AssertionError('禁止配置加载')), patch.object(config,'_auto_jwt_secret',return_value='synthetic-inert-value'):
    from app.services.check_items_contract import declaration
    with r.db() as c:
        items=q.read(r.OUT/'inventory.json')
        for it in items:
            row=c.execute('SELECT skill_version_snapshot_json,agent_trace_json,output_object_json,parent_run_id FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
            bind=c.execute('SELECT version_id FROM encounter_run_bindings WHERE run_id=%s',(it['run_id'],)).fetchone()
            if not bind:continue
            previous_id=it.get('source_run_id')
            if not previous_id:
                parent=next(x for x in items if x['run_id']==row['parent_run_id'])
                prevs=c.execute('SELECT g.run_id FROM general_runs g JOIN encounter_run_bindings b USING(run_id) WHERE g.parent_run_id=%s AND b.version_id=%s',(parent['source_run_id'],bind['version_id'])).fetchall()
                assert len(prevs)==1;previous_id=prevs[0]['run_id']
            previous=c.execute('SELECT skill_version_snapshot_json,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s',(previous_id,)).fetchone()
            states=[]
            for observed in (previous,row):
                snap=r.obj(observed['skill_version_snapshot_json']);trace=r.obj(observed['agent_trace_json']);steps=trace.get('steps',[]);output=r.obj(observed['output_object_json'])
                contract=declaration(snap)
                def count_fields(v,key):
                    if isinstance(v,dict):return int(key in v)+sum(count_fields(x,key) for x in v.values())
                    if isinstance(v,list):return sum(count_fields(x,key) for x in v)
                    return 0
                state=dict(check_items_declared=contract is not None,check_items_snapshot_events=sum(s.get('step')=='check_items_snapshot' for s in steps),
                    check_items_audit_present='check_items_audit' in trace,
                    append_table_rows_calls=sum(isinstance(s.get('step'),int) and s.get('tool')=='append_table_rows' for s in steps),
                    correction_events=sum(s.get('tool')=='check_item_correction' for s in steps),
                    correction_counts_field_occurrences=count_fields(trace,'correction_counts')+count_fields(output,'correction_counts'),
                    record_finding_calls=sum(isinstance(s.get('step'),int) and s.get('tool')=='record_finding' for s in steps),
                    record_reading_contract=(snap.get('_material_plan_snapshot') or {}).get('record_reading_contract'),
                    prefetch_events=sum(s.get('step')=='material_prefetch' for s in steps))
                assert not any(state[k] for k in ('check_items_declared','check_items_snapshot_events','check_items_audit_present','append_table_rows_calls','correction_events','correction_counts_field_occurrences'))
                states.append(state)
            proof.append(dict(run_id=it['run_id'],source_run_id=previous_id,previous=states[0],current=states[1],correction_path_entered=False,
                correction_semantics_applicable=False,reason='生产declaration返回None，未创建item累积器；无快照/append_table_rows/纠正事件/计数字段。record_finding拒绝和预取report repair是其他路径。'))
result=dict(previous_revision=q.PREVIOUS,previous_evidence_revision=q.read(q.BASE/'snapshot-after.json')['code_revision'],current_revision=q.TARGET,
    runs=proof,all_real_record_runs_outside_correction_path=all(not x['correction_path_entered'] for x in proof),
    count_method_ast_identical=True,previous_owner_sha256=hashlib.sha256(old_raw).hexdigest(),current_owner_sha256=hashlib.sha256(new_raw).hexdigest(),
    code_semantics='offered/attempts/successes仍按gap统计；success=本次纠正后该gap消失。_count_item_correction AST完全相同；#1194把资格从object/check扩展到object/check/gap，新出现的gap可另给一次，已提供的gap不再提供。未放宽引用/身份/证据校验，不增加预算。',
    owner_refs=['backend/app/services/deep_agent_tool_runtime_service.py:3872','backend/app/services/deep_agent_tool_runtime_service.py:4117','backend/app/services/deep_agent_tool_runtime_service.py:4254','backend/app/services/deep_agent_tool_runtime_service.py:4277','backend/app/services/structured_table_result_service.py:737','backend/app/services/structured_table_result_service.py:749','backend/app/services/structured_table_result_service.py:895'],
    limitations=['本轮冻结资产未经过#1194纠正路径；无真实运行的每缺口纠正效果证明。','计数字段缺失明确记录为缺失，不伪称offered/attempts/successes曾被持久化为0。','未修改冻结资产强行命中，不访问PPI表格技能，不将静态比较计为当前真实成功。'])
r.dump('correction-path-proof.json',result)
print('纠正路径专项：真实病历',len(proof),'份均未进入；旧新计数方法AST相同；每缺口新机会仅静态确认。')
