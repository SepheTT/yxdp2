import sys,json,logging
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/'backend'))
from app.core.database import get_conn,fetch_one
run=json.loads((HERE/'real-identity.json').read_text())['run_id']
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 r=fetch_one(c,'SELECT status,duration_ms FROM general_runs WHERE run_id=%s',(run,))
 n=fetch_one(c,'SELECT count(*) AS n FROM llm_call_audit WHERE run_id=%s',(run,))['n']
 k=fetch_one(c,"SELECT count(*) AS n FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' AND status='success'",(run,))['n']
 (HERE/'real-status.json').write_text(json.dumps(dict(status=r['status'],duration_ms=r['duration_ms'],calls=n,sealed_packets=k)))
