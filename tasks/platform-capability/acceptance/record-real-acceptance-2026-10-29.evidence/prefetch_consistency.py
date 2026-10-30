"""同一原始输入重放的材料及确定性计算对照，不输出原文和数值。"""
import safety
import collections
import current as q
r=q.r
def normalized(output):return sorted([{k:v for k,v in x.items() if k!='fact_ids'} for x in output.get('deterministic_checks',[])],key=q.digest)
proof=[]
with r.db() as c:
    for it in q.read(r.OUT/'inventory.json'):
        if it['name'] not in ('用药材料补证-29项','材料计算-ddacf3e9'):continue
        old=q.source(it['name'])
        rows=[c.execute('SELECT status,inputs_json,skill_version_snapshot_json,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone() for rid in (old['run_id'],it['run_id'])]
        if rows[1]['status'] in ('running','queued'):continue
        a,b=rows
        ia,ib=[r.obj(x['inputs_json'])['general_input'] for x in rows]
        sa,sb=[r.obj(x['skill_version_snapshot_json']).get('_material_plan_snapshot') for x in rows]
        pa,pb=[next(s for s in r.obj(x['agent_trace_json']).get('steps',[]) if s.get('step')=='material_prefetch') for x in rows]
        ca,cb=[normalized(r.obj(x['output_object_json'])) for x in rows]
        same=dict(same_general_input=ia==ib,same_material_declaration=sa==sb,same_prefetch_input_hash=pa.get('input_hash')==pb.get('input_hash'),same_prefetch_declaration_hash=pa.get('declaration_hash')==pb.get('declaration_hash'),same_deterministic_results=ca==cb)
        assert all(same.values()),'冻结输入或确定性结果变化，需分析'
        proof.append(dict(run_id=it['run_id'],source_run_id=old['run_id'],request_sha256=it['request_sha256'],**same,normalized_results_sha256=q.digest(cb),computed=sum(x['status']=='computed' for x in cb),missing=sum(x['status']=='missing' for x in cb),computed_kinds=dict(collections.Counter(x['kind'] for x in cb if x['status']=='computed'))))
r.dump('prefetch-consistency.json',dict(method='deterministic_checks仅去跨运行fact_ids后排序逐字段比较；原文/数值不落盘；computed另用checks.py回到实际交付来源独立复算。',all_same=all(x['same_deterministic_results'] for x in proof),runs=proof))
print('预取一致性核对',len(proof),'次，computed',sum(x['computed'] for x in proof))
