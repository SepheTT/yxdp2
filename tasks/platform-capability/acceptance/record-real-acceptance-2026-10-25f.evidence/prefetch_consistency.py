"""同一冻结输入对照上一轮预取计算；不落正文或数值。"""
import safety
import reproof as r
import json,hashlib,collections

def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def checks(output):
 return sorted([{k:v for k,v in x.items() if k!='fact_ids'} for x in output.get('deterministic_checks',[])],key=lambda x:json.dumps(x,ensure_ascii=False,sort_keys=True))
old=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-25e.evidence/inventory.json').read_text())
now=json.loads((r.OUT/'inventory.json').read_text());proof=[]
with r.db() as c:
 for current in [x for x in now if x['name'] in ['材料计算-7e68b798','材料计算-ddacf3e9']]:
  name=current['name'];previous=next(x for x in old if x['name']==name)
  rows=[c.execute('SELECT inputs_json,skill_version_snapshot_json,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s',(x['run_id'],)).fetchone() for x in [previous,current]]
  a,b=rows;ia,ib=[r.obj(x['inputs_json'])['general_input'] for x in rows]
  sa,sb=[r.obj(x['skill_version_snapshot_json']).get('_material_plan_snapshot') for x in rows]
  pa,pb=[next(s for s in r.obj(x['agent_trace_json']).get('steps',[]) if s.get('step')=='material_prefetch') for x in rows]
  ca,cb=[checks(r.obj(x['output_object_json'])) for x in rows]
  d=dict(name=name,previous_run_id=previous['run_id'],current_run_id=current['run_id'],same_skill_version=previous['skill_version_id']==current['skill_version_id'],same_general_input=ia==ib,input_sha256=digest(ib),same_material_declaration=sa==sb,material_declaration_sha256=digest(sb),prefetch_declaration_hash_equal=pa.get('declaration_hash')==pb.get('declaration_hash'),prefetch_input_hash_equal=pa.get('input_hash')==pb.get('input_hash'),previous_result_sha256=digest(ca),current_result_sha256=digest(cb),same_results=ca==cb,previous_count=len(ca),current_count=len(cb),computed=sum(x['status']=='computed' for x in cb),missing=sum(x['status']=='missing' for x in cb),kinds=dict(collections.Counter(x['kind'] for x in cb if x['status']=='computed')))
  assert all(d[k] for k in ['same_skill_version','same_general_input','same_material_declaration','prefetch_declaration_hash_equal','prefetch_input_hash_equal','same_results'])
  proof.append(d)
r.dump('prefetch-consistency.json',dict(method='同一技能版本、general_input、材料声明、prefetch输入hash；deterministic_checks仅去掉跨运行fact_ids后按内容排序，全部计算结果及缺口逐字段比较，数值仅输出摘要hash。当前8项computed另由checks.py对来源独立复算。',runs=proof,all_same=all(x['same_results'] for x in proof),computed=sum(x['computed'] for x in proof),unique_sample_computed=sum(next(x['computed'] for x in proof if x['name']==name) for name in sorted({x['name'] for x in proof}))))
print('预取结果逐字段一致；computed',sum(x['computed'] for x in proof),'missing',sum(x['missing'] for x in proof))
