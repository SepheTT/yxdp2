"""Read-only manual-reason taxonomy; patient text never leaves memory."""
import sys,json,logging,re
from pathlib import Path
from collections import Counter
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'backend'))
from app.core.database import get_conn,fetch_one,fetch_all
from app.services.per_check_packet_service import parse
from diagnose import obj
patterns={
 'reference_partial':r'未读|不完整|未完整|未覆盖|read_limit|读取上限|规范.*(?:缺少|不足|缺失)|指南.*(?:缺少|不足|缺失)',
 'object_or_context_information_missing':r'(?:缺少|缺失|不明|不清|未明确|无法确认|未提供|无法确定|不能确定|无法精确).*(?:时间|剂量|体重|年龄|给药|品种|途径|医嘱|手术|切口|感染|诊断)|(?:时间|剂量|给药|品种|途径|医嘱|感染).*(?:缺少|不明|不清|未明确|无法确认|未记录)',
 'reference_applicability':r'适用|适应|对应|匹配|覆盖|针对|具体.*(?:指南|规范|条款)',
 'negative_inference_requires_more':r'不能.*(?:排除|合理|无问题|未见)|无法.*(?:排除|合理|符合)|不足.*(?:排除|合理|证明)',
 'issue_signal':r'不合理|不符合|超出|超长|过长|问题提示|偏长|违反|不推荐',
 'caution_confirmation':r'核对|核实|人工|不确定|谨慎|待确认',
}
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 identity=json.loads((HERE/'real-identity.json').read_text());run=identity['run_id']
 report=obj(fetch_one(c,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(run,))['output_object_json'])
 rows=fetch_all(c,"SELECT frozen_input_json,attempts_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(run,))
 output=[]
 for row in rows:
  f=obj(row['frozen_input_json']);responses=[r for a in obj(row['attempts_json']) for r in a.get('packet_responses',[])]
  cells=parse(responses[-1]['response'],f)['rows'][0]['cells'];body=re.sub(r'^【[^】]*】','',cells['reason'])
  cats=[k for k,p in patterns.items() if re.search(p,body)]
  output.append(dict(object_no=next(n for n,o in enumerate(report['coverage_snapshot']['objects'],1) if o['object_id']==f['object']['object_id']),check_id=f['check']['check_id'],reason_categories=cats))
 (HERE/'real-reason-categories.json').write_text(json.dumps(dict(packets=output,counts=dict(Counter(k for r in output for k in r['reason_categories']))),indent=2))
