"""Read-only replay of the four proven split containers, no publication or re-run."""
import sys,json,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
from app.core.database import get_conn,fetch_all,loads_json
from app.services.per_check_packet_service import parse
OUT=Path(__file__).resolve().parent
try:
 with get_conn() as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  rows=fetch_all(conn,"SELECT frozen_input_json,attempts_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND error_code='packet_submission_shape'",('c599c20e-ffb4-422d-9e4c-38bd9b53558b',))
  total=0;equal=0
  for row in rows:
   resource=loads_json(row['frozen_input_json'],{})
   for h in loads_json(row['attempts_json'],[]):
    for attempt in h.get('packet_responses',[]):
     response=attempt['response'];args=json.loads(response['tool_calls'][0]['function']['arguments'])
     parsed=parse(response,resource)
     expected=[dict(cells=args['rows'][0]['cells'],basis=args['rows'][1]['basis'])]
     total+=1;equal+=parsed['rows']==expected
 result=dict(failed_packets=len(rows),replayed_submissions=total,accepted_submissions=total,values_unchanged=equal==total)
 (OUT/'shape-replay.json').write_text(json.dumps(result,indent=2))
 print('shape_replay',total,'values_unchanged',equal==total)
except Exception as exc:print('shape_replay_stopped',type(exc).__name__);sys.exit(1)
