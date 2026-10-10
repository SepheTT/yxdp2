import sys,json,logging
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parents[2]/'backend')]
from app.core.database import get_conn,fetch_one
run=json.loads((HERE/'real-identity.json').read_text())['run_id']
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 r=fetch_one(conn,"SELECT status FROM general_runs WHERE run_id=%s",(run,))
 a=fetch_one(conn,"SELECT count(*) AS n FROM llm_call_audit WHERE run_id=%s",(run,))
 p=fetch_one(conn,"SELECT count(*) AS n FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' AND status='success'",(run,))
 print('s4_status',r['status'],'calls',a['n'],'sealed_packets',p['n'])
