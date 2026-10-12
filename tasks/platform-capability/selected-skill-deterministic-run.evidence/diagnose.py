import json
from pathlib import Path
from app.core.database import get_conn,fetch_all
out=Path(__file__).parent
rows=json.loads((out/'live-results.json').read_text())
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 for r in rows:
  calls=fetch_all(c,'SELECT r.result_json FROM domain_tool_receipts r JOIN domain_tool_invocations i USING(invocation_id) WHERE i.run_id=%s',(r['turn']['runtime_run_id'],))
  print(r['tag'], [{k:v for k,v in x['result_json'].items() if k in ('ok','code','error_code','terminal_reason','status','error','child_run_id','output')} for x in calls])
