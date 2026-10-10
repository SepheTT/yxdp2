import sys,json,logging,re,hashlib
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'backend'))
from app.core.database import get_conn,fetch_all
from diagnose import obj
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 rows=fetch_all(c,"SELECT frozen_input_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(json.loads((HERE/'real-identity.json').read_text())['run_id'],))
 output=[]
 for row in rows:
  f=obj(row['frozen_input_json'])
  fields={'shared':f.get('shared_instructions'),'instruction':f['check'].get('instruction'),'local':f['check'].get('local_instructions')}
  for kind,value in fields.items():
   text=json.dumps(value,ensure_ascii=False)
   output.append(dict(check_id=f['check']['check_id'],field=kind,text_hash=hashlib.sha256(text.encode()).hexdigest(),unconditional_gap_manual=bool(re.search(r'(?:缺口|未读全|不完整|读取上限|read_limit).{0,40}(?:必须|须|一律).{0,10}(?:人工|manual_required)',text)),missing_manual=bool(re.search(r'(?:不足|缺失|缺少).{0,40}(?:人工|manual_required)',text))))
 (HERE/'instruction-flags.json').write_text(json.dumps(output,indent=2))
