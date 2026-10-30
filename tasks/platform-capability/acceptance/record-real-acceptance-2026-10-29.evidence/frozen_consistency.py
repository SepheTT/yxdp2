"""当前真实重放与上一轮原请求及冻结材料合同逐字段核对。"""
import safety
import current as q
r=q.r
proof=[]
with r.db() as c:
    for it in q.read(r.OUT/'inventory.json'):
        rid=it['run_id']
        current=c.execute('SELECT inputs_json,skill_version_snapshot_json,status,parent_run_id FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        assert current['status'] not in ('running','queued')
        previous_id=it.get('source_run_id')
        if not previous_id:
            parent=next(x for x in q.read(r.OUT/'inventory.json') if x['run_id']==current['parent_run_id'])
            binding=c.execute('SELECT version_id FROM encounter_run_bindings WHERE run_id=%s',(rid,)).fetchone()
            previous=c.execute('''SELECT g.run_id FROM general_runs g JOIN encounter_run_bindings b USING(run_id)
                WHERE g.parent_run_id=%s AND b.version_id=%s''',(parent['source_run_id'],binding['version_id'])).fetchall()
            assert len(previous)==1;previous_id=previous[0]['run_id']
        old=c.execute('SELECT inputs_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(previous_id,)).fetchone()
        a,b=[r.obj(x['skill_version_snapshot_json']) for x in (old,current)]
        ia,ib=[r.obj(x['inputs_json']).get('general_input') for x in (old,current)]
        keys=sorted(set(a)|set(b));changed=[k for k in keys if a.get(k)!=b.get(k)]
        material_fields=[k for k in keys if any(t in k.lower() for t in ('material','kb','context','contract'))]
        assert ia==ib,'原输入变化'
        assert all(a.get(k)==b.get(k) for k in material_fields),'冻结合同/上下文字段变化'
        # 运行级时限由宿主按当前病历及模型冻结；checks.py另独立核对公式和绑定文本长度。
        proof.append(dict(run_id=rid,source_run_id=previous_id,same_general_input=True,
            same_material_context_contract_fields=True,field_names=material_fields,
            old_projection_sha256=q.digest({k:a.get(k) for k in material_fields}),current_projection_sha256=q.digest({k:b.get(k) for k in material_fields}),
            whole_snapshot_equal=a==b,changed_top_level_fields=changed))
r.dump('frozen-consistency.json',dict(method='显式source_run_id；批量子项按旧父运行+同病历版本唯一匹配。输入及material/kb/context/contract字段逐字段相等；完整快照差异另列，不归一化原始字段。',runs=proof,all_general_inputs_equal=all(x['same_general_input'] for x in proof),all_material_context_contract_fields_equal=all(x['same_material_context_contract_fields'] for x in proof)))
print('冻结材料/上下文/合同一致',len(proof),'次；整快照一致',sum(x['whole_snapshot_equal'] for x in proof))
