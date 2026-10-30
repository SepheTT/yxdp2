"""只读定位两轮partial的依据拒绝是否来自实际返回的整节读取。"""
import safety
import collections,json,re
import current as q
r=q.r
rows=[]
with r.db() as c:
 for it in q.read(r.OUT/'inventory.json'):
  row=c.execute('SELECT status,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
  steps=r.obj(row['agent_trace_json']).get('steps',[]);out=r.obj(row['output_object_json'])
  if out.get('analysis_completion')!='partial':continue
  supplied={};delivered=set();first_delivery={};raws=[]
  for s in steps:
   if isinstance(s.get('step'),int) and s.get('tool') in ('search_skill_kb','read_skill_kb_section','read_skill_rules'):
    try:p=json.loads(s.get('result_preview',''))
    except (ValueError,TypeError):continue
    for hit in p.get('results',[]):
     if isinstance(hit,dict) and hit.get('source_ref'):supplied[hit['source_ref']]=s['tool']
   if s.get('step') in ('material_supplement_delivery','material_model_delivery'):
    refs=[v if isinstance(v,str) else v.get('source_ref') for v in s.get('basis_refs',[])]
    for ref in refs:first_delivery.setdefault(ref,s.get('tool') or 'prefetch')
    delivered.update(refs)
   if s.get('step')=='patient_record_final_model_output':
    try:raws.append(json.loads(s.get('raw_output','')))
    except (ValueError,TypeError):pass
  rejected=[]
  for s in steps:
   if s.get('step')!='patient_record_result_contract':continue
   for x in s.get('rejections',[]):
    if x.get('reason')!='basis_not_returned_this_run':continue
    # Rejection keeps a path; use the frozen raw report to find its claimed ref.
    ref=x.get('source_ref');path=x.get('path','')
    matches=re.findall(r'issues\[(\d+)\](?:\.basis_refs\[(\d+)\])?',path)
    candidate=[]
    for draft in raws[-1:]:
     if not isinstance(draft,dict):continue
     for i,j in matches:
      issue=(draft.get('issues') or [])[int(i)]
      candidate.extend(v.get('source_ref') for v in issue.get('basis_refs',[]) if isinstance(v,dict))
    if ref:candidate.append(ref)
    rejected.append(dict(path=path,rejection_field_names=sorted(x),candidate_count=len(set(candidate)),claims=[dict(ref_sha256=q.digest(ref),returned_by=supplied.get(ref),first_actual_delivery_tool=first_delivery.get(ref),in_actual_delivery=ref in delivered) for ref in sorted(set(candidate))]))
  rows.append(dict(run_id=it['run_id'],completion=out['analysis_completion'],basis_not_returned=rejected,source_counts=dict(collections.Counter(supplied.values())),delivered_basis_count=len(delivered)))
r.dump('section-basis-diagnosis.json',dict(runs=rows,limitation='仅能从未截断且可解析的result_preview与最终raw模型输出追踪；缺失时不推定未返回。'))
print(json.dumps(rows,ensure_ascii=False))
