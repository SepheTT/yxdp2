import sys,json,logging
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'backend'))
from app.core.database import get_conn,fetch_all,fetch_one
def obj(v):return json.loads(v) if isinstance(v,str) else v or {}
def project(evidence,report):
 rows=[r for r in evidence['ledger'] if r['profile']=='per_check_packet/v1']
 out=[]
 for row in rows:
  f=obj(row['frozen_input_json']);s=obj(row['result_json'])
  i=next(i for i in report['items'] if i['object_id']==f['object']['object_id'] and i['check_id']==f['check']['check_id'])
  from app.services.per_check_packet_service import parse
  from app.services.check_items_contract import CODES,CITATION_CORRECTION_REASONS
  import re,hashlib
  responses=[r for a in obj(row['attempts_json']) for r in a.get('packet_responses',[])]
  raw=[]
  for r in responses:
   try:parsed=parse(r['response'],f)['rows'][0]['cells']
   except ValueError:
    raw.append(dict(round=r.get('round'),conclusion_code='invalid',reason_categories=['submission_shape_error'],primary_reason_category='submission_shape_error',reason_hash=None));continue
   reason=parsed['reason']
   reason_body=re.sub(r'^【[^】]*】','',reason)
   categories=[]
   if re.search(r'表头|列名|停止时间.*(?:确认|不明)|时间.*(?:含义|语义)',reason_body):categories.append('table_header_or_time_semantics_missing')
   if re.search(r'实际.*(?:给药|输注|输液)|护理.*(?:执行|记录)|(?:给药|输注|输液).*(?:时刻|时间|记录)',reason_body):categories.append('actual_administration_time_missing')
   if re.search(r'附录|推荐品种|手术类型.*推荐',reason_body):categories.append('procedure_recommendation_table_missing')
   if re.search(r'切口.*(?:缺|不明|未明确)',reason_body):categories.append('incision_category_missing')
   if re.search(r'未读|不完整|未完整|未覆盖|read_limit|读取上限|指南.*(?:不足|缺失|缺少)|规范.*(?:不足|缺失|缺少)',reason_body):categories.append('reference_incomplete_hint')
   if re.search(r'无法|不足|缺少|缺失|未见|不明|不清|未提供|未明确|无法确认|未记录',reason_body):categories.append('missing_or_ambiguous_information')
   if re.search(r'核实|核对|人工|不能|难以|谨慎',reason_body):categories.append('caution_or_confirmation')
   if not categories:categories=['other']
   raw.append(dict(round=r['round'],conclusion_code=parsed['conclusion_code'] if parsed['conclusion_code'] in CODES else 'invalid',reason_categories=categories,primary_reason_category=categories[0],reason_hash=hashlib.sha256(reason.encode()).hexdigest()))
  rejected=[dict(code=r.get('code') if r.get('code') in CITATION_CORRECTION_REASONS else 'other',role=r.get('role'),page_no=r.get('page_no')) for r in i.get('rejected_citations',[])]
  out.append(dict(object_no=next(n for n,o in enumerate(report['coverage_snapshot']['objects'],1) if o['object_id']==i['object_id']),check_id=f['check']['check_id'],raw_submissions=raw,saved_submission_code=s['submission']['output_object']['items'][0]['conclusion_code'],final=i['conclusion_code'],proposed=i.get('proposed_conclusion_code'),gaps=i['gap_reasons'],input_gaps=f['input']['gaps'],literal_unverified_count=len(i.get('unverified_mentions',[])),rejected=rejected,basis=[dict(role=b['role'],page_no=b.get('page_no')) for b in i['basis']],reference_preparation={k:f['input'].get('reference_preparation',{}).get(k) for k in ('incomplete_section','stop_reason','reads','searches')}))
 return out

if __name__=='__main__':
 run_id=sys.argv[1] if len(sys.argv)>1 else 'bf056927-2634-4250-ac5a-04317f838196'
 with get_conn() as c:
  c.execute('SET TRANSACTION READ ONLY')
  report=obj(fetch_one(c,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(run_id,))['output_object_json'])
  rows=fetch_all(c,"SELECT frozen_input_json,result_json,attempts_json,profile FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(run_id,))
  out=project(dict(ledger=rows),report)
  (HERE/'diagnosis.json').write_text(json.dumps(dict(packets=out),indent=2))
