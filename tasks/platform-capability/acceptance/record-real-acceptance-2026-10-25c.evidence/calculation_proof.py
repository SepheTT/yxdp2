"""独立核对计算事实的完整保留、宿主来源、实际交付和算术；不落原文/数值。"""
import safety
import collections
from datetime import datetime
from decimal import Decimal
import hashlib,json,re
import reproof as r

def encoded(value): return json.dumps(value,ensure_ascii=False)
def compact(value): return re.sub(r'[\W_T年月日时分秒]', '',str(value))
items=json.loads((r.OUT/'inventory.json').read_text());proof=[]
with r.db() as c:
 for it in items:
  row=c.execute('SELECT status,output_object_json,agent_trace_json FROM general_runs WHERE run_id=%s',(it['run_id'],)).fetchone()
  if row['status'] in ('running','queued'):continue
  o=r.obj(row['output_object_json']);steps=r.obj(row['agent_trace_json']).get('steps',[])
  reports=[s for s in steps if s.get('step')=='patient_record_result_contract']
  # 根审计是实际合同调用；嵌套 batch_audits 如存在另计，避免合并审计重复计数。
  warnings=collections.Counter(w for s in reports for w in s.get('warnings',[]))
  rejects=collections.Counter(x.get('reason',x.get('code','unknown')) for s in reports for x in s.get('rejections',[]) if isinstance(x,dict))
  calc_calls=[]
  for s in steps:
   if isinstance(s.get('step'),int) and s.get('tool')=='calculate_record_values':
    try: p=json.loads(s.get('result_preview',''))
    except (ValueError,TypeError):p={}
    calc_calls.append(p.get('status'))
  returned={s.get('payload_hash') for s in steps if s.get('step')=='material_tool_return' and s.get('tool')=='calculate_record_values'}
  sent={s.get('payload_hash') for s in steps if s.get('step')=='material_supplement_delivery' and s.get('tool')=='calculate_record_values'}
  facts=[f for f in o.get('facts',[]) if f.get('fact_id','').startswith('calc_')]
  raw_reports=[]
  for step in steps:
   if step.get('step')!='patient_record_final_model_output':continue
   raw=step.get('raw_output','')
   try: draft=json.loads(raw)
   except (ValueError,TypeError):continue
   if not isinstance(draft,dict) or 'facts' not in draft:continue
   assert not step.get('trace_truncated') and hashlib.sha256(raw.encode()).hexdigest()==step.get('raw_output_hash')
   raw_reports.append(draft)
  draft=raw_reports[-1] if raw_reports else {}
  def calc_ids(value):
   if isinstance(value,dict):return set().union(*(calc_ids(v) for v in value.values())) if value else set()
   if isinstance(value,list):return set().union(*(calc_ids(v) for v in value)) if value else set()
   return {value} if isinstance(value,str) and re.fullmatch(r'calc_[a-zA-Z0-9_-]+',value) else set()
  selected=calc_ids(draft);retained={f['fact_id'] for f in facts}
  each=[]
  for index,f in enumerate(facts):
   calc=f.get('calculation') or {};refs=calc.get('record_refs',[]);inputs=calc.get('inputs',[])
   bound=[(x['source_ref'],x['start'],x['end']) for x in refs]==[(x['source_ref'],x['start'],x['end']) for x in f.get('record_refs',[])]
   digest=hashlib.sha256(encoded(calc).encode()).hexdigest()
   all_inputs=True
   for inp in inputs:
    srcrow=c.execute('SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=%s',(inp['source_ref'],)).fetchone();src=r.obj(srcrow['payload_json']) if srcrow else {}
    a,b=inp['subrange']['start'],inp['subrange']['end'];base=src.get('start',0);text=src.get('excerpt','')[a-base:b-base]
    all_inputs &= bool(text) and compact(inp['value']) in compact(text)
    all_inputs &= any(x['source_ref']==inp['source_ref'] and x['start']==a and x['end']==b for x in refs)
   vals=[x['value'] for x in inputs];op=calc.get('operation');verified=False
   if op in ('hours_between','days_between') and len(vals)==2:
    first,last=[datetime.fromisoformat(str(v).replace('/','-')) for v in vals]
    expected=(last-first).total_seconds()/3600 if op=='hours_between' else (last.date()-first.date()).days
    verified=abs(expected-float(calc['result']))<1e-9
   elif op in ('multiply','divide') and len(vals)==2:
    expected=Decimal(str(vals[0]))*Decimal(str(vals[1])) if op=='multiply' else Decimal(str(vals[0]))/Decimal(str(vals[1]))
    verified=abs(expected-Decimal(str(calc['result'])))<Decimal('0.000001')
   e=dict(index=index,operation=op,source_count=len(refs),verified_source_type=f.get('source_type')=='platform_calculation',verified_status=f.get('record_evidence_status')=='verified',host_refs_equal=bound,assertion_from_host=f.get('assertion')==calc.get('text'),inputs_literal_and_bound=bool(all_inputs),payload_hash_matches_tool_return=digest in returned,payload_hash_matches_actual_send=digest in sent,independently_recomputed=verified)
   each.append(e)
  d=dict(run_id=it['run_id'],computed_tool_returns=calc_calls.count('computed'),missing_tool_returns=calc_calls.count('missing'),calculation_facts_retained=len(facts),all_successful_tool_calculations_retained=len(facts)==calc_calls.count('computed'),calculation_refs_from_host=warnings['calculation_refs_from_host'],calculation_rejections=sum(v for k,v in rejects.items() if 'calculation' in k.lower()),calculation_source_binding_mismatch=rejects['calculation_source_binding_mismatch'],all_rejection_reasons=dict(rejects),calculation_facts=each,nested_batch_audits=sum(len(s.get('batch_audits',[])) for s in reports))
  d.update(final_raw_report_available=bool(raw_reports),model_selected_calculations=len(selected),all_model_selected_calculations_retained=selected==retained,successful_tool_calculations_not_selected=max(0,calc_calls.count('computed')-len(selected)),model_selected_calculations_without_refs=sum(f.get('fact_id','').startswith('calc_') and not f.get('record_refs') for f in draft.get('facts',[])))
  assert d['all_model_selected_calculations_retained']
  if calc_calls:assert raw_reports
  assert all(all(v for k,v in e.items() if k not in ('index','operation','source_count')) for e in each)
  proof.append(d)
result=dict(method='根 patient_record_result_contract 审计 warning 逐项计数；calculation_rejections 统计 reason/code 含 calculation 的拒绝，所有拒绝原因另列。计算 payload 精确 hash 同时匹配 tool_return 和 actual-send，逐输入原文字面与宿主引用范围核对，datetime/Decimal 独立复算。',runs=proof,total_computed_tool_returns=sum(d['computed_tool_returns'] for d in proof),total_calculation_facts_retained=sum(d['calculation_facts_retained'] for d in proof),all_calculations_retained=all(d['all_successful_tool_calculations_retained'] for d in proof),calculation_refs_from_host=sum(d['calculation_refs_from_host'] for d in proof),calculation_rejections=sum(d['calculation_rejections'] for d in proof),calculation_source_binding_mismatch=sum(d['calculation_source_binding_mismatch'] for d in proof))
result.update(total_model_selected_calculations=sum(d['model_selected_calculations'] for d in proof),all_model_selected_calculations_retained=all(d['all_model_selected_calculations_retained'] for d in proof),successful_tool_calculations_not_selected=sum(d['successful_tool_calculations_not_selected'] for d in proof),model_selected_calculations_without_refs=sum(d['model_selected_calculations_without_refs'] for d in proof))
r.dump('calculation-proof.json',result)
print(json.dumps({k:v for k,v in result.items() if k not in ('runs','method')},ensure_ascii=False))
