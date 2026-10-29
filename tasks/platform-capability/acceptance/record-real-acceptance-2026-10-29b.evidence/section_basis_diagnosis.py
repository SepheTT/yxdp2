"""两轮旧回归与当前重放：原输入、整节实际交付、最终保留及拒绝分开核查。"""
import safety
import collections,json,re
import current as q
r=q.r
proof=[]
def examine(c,it,phase):
 row=c.execute('SELECT status,inputs_json,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
 steps=r.obj(row['agent_trace_json']).get('steps',[]);out=r.obj(row['output_object_json'])
 supplied={};delivered=set();first={};raws=[]
 for s in steps:
  if isinstance(s.get('step'),int) and s.get('tool') in ('search_skill_kb','read_skill_kb_section','read_skill_rules'):
   try:p=json.loads(s.get('result_preview',''))
   except (ValueError,TypeError):continue
   for hit in p.get('results',[]):
    if isinstance(hit,dict) and hit.get('source_ref'):supplied.setdefault(hit['source_ref'],s['tool'])
  if s.get('step') in ('material_supplement_delivery','material_model_delivery'):
   refs=[v if isinstance(v,str) else v.get('source_ref') for v in s.get('basis_refs',[])]
   for ref in refs:first.setdefault(ref,s.get('tool') or 'prefetch')
   delivered.update(refs)
  if s.get('step')=='patient_record_final_model_output':
   try:raws.append(json.loads(s.get('raw_output','')))
   except (ValueError,TypeError):pass
 rejected=[]
 reasons=collections.Counter()
 for s in steps:
  if s.get('step')!='patient_record_result_contract':continue
  for x in s.get('rejections',[]):
   reasons[x.get('reason',x.get('code','unknown'))]+=1
   if x.get('reason')!='basis_not_returned_this_run':continue
   candidate=[]
   for draft in raws[-1:]:
    if not isinstance(draft,dict):continue
    for i,j in re.findall(r'issues\[(\d+)\](?:\.basis_refs\[(\d+)\])?',x.get('path','')):
     issue=(draft.get('issues') or [])[int(i)]
     candidate.extend(v.get('source_ref') for v in issue.get('basis_refs',[]) if isinstance(v,dict))
   if x.get('source_ref'):candidate.append(x['source_ref'])
   rejected.append(dict(path=x.get('path'),claims=[dict(ref_sha256=q.digest(ref),first_actual_delivery_tool=first.get(ref),in_actual_delivery=ref in delivered) for ref in sorted(set(candidate))]))
 retained=[]
 for issue in out.get('issues',[]):
  for b in issue.get('basis_refs',[]):
   ref=b.get('source_ref');tool=first.get(ref)
   retained.append(dict(ref_sha256=q.digest(ref),first_actual_delivery_tool=tool,in_actual_delivery=ref in delivered,same_run=b.get('origin_run_id')==it['run_id']))
   assert ref in delivered and b.get('origin_run_id')==it['run_id']
 return dict(phase=phase,run_id=it['run_id'],attempt=it.get('attempt'),status=row['status'],completion=out.get('analysis_completion'),version_prefix=c.execute('SELECT left(version_id,8) prefix FROM encounter_run_bindings WHERE run_id=%s',(it['run_id'],)).fetchone()['prefix'],basis_not_returned=rejected,rejection_reasons=dict(reasons),section_read_calls=sum(isinstance(s.get('step'),int) and s.get('tool')=='read_skill_kb_section' for s in steps),delivered_basis_by_first_tool=dict(collections.Counter(first.values())),retained_basis=retained,retained_section_first_count=sum(x['first_actual_delivery_tool']=='read_skill_kb_section' for x in retained),general_input_sha256=q.digest(r.obj(row['inputs_json']).get('general_input')))
with r.db() as c:
 for it in q.read(q.BASE/'inventory.json'):
  if it['run_id'] in ('4bcc109c-ae37-40a5-a6e6-4c64e966d604','27b98fa4-ecdc-47d7-a724-5b2e3f1c4110'):proof.append(examine(c,it,'previous'))
 for it in q.read(r.OUT/'inventory.json'):
  if it['name']=='批量子项':proof.append(examine(c,it,'current'))
 old=[x for x in proof if x['phase']=='previous'];now=[x for x in proof if x['phase']=='current' and x['version_prefix']=='4459ee6d']
 assert len(old)==len(now)==2
 assert all(x['basis_not_returned'] for x in old)
 assert all(x['general_input_sha256']==old[0]['general_input_sha256'] for x in old+now)
 assert all(x['status']=='success' and x['completion']=='completed' and not x['basis_not_returned'] for x in now)
result=dict(previous_revision=q.PREVIOUS,current_revision=q.TARGET,runs=proof,previous_two_failures_confirmed=True,current_two_4459_inputs_identical=True,current_two_4459_complete=True,current_basis_not_returned_count=sum(len(x['basis_not_returned']) for x in proof if x['phase']=='current'),current_retained_section_first_count=sum(x['retained_section_first_count'] for x in proof if x['phase']=='current'),method='完整原输入与最终引用只在内存比较；basis source_ref仅hash落盘；实际交付来源按首次material交付事件认定，引用回源逐字另见check文件。模型选择可能不同，不把未选择工具当作该工具成功覆盖。')
r.dump('section-basis-diagnosis.json',result)
print('旧两轮误拒已确认；当前两轮4459原输入完整成功；当前basis_not_returned',result['current_basis_not_returned_count'],'；首次由整节交付且保留依据',result['current_retained_section_first_count'])
