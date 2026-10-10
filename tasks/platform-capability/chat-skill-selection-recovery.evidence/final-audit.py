import fcntl, json, os, subprocess
from pathlib import Path
import psycopg
from psycopg import sql
from app.core.config import get_settings
ROOT=Path(__file__).resolve().parents[3];OUT=Path(__file__).resolve().parent
lock=open('/tmp/yxdp2-test-all.lock','w');fcntl.flock(lock,fcntl.LOCK_EX)
failed=[('agent_runtime_skillselect_20261010','startup-failure-live-cleanup.json'),('agent_runtime_skillselect_20261011','auth-config-failure-live-cleanup.json'),('agent_runtime_skillselect_20261011b','login-shape-failure-live-cleanup.json'),('agent_runtime_skillselect_20261011c','node-auth-failure-live-cleanup.json')]
removed=[]
with psycopg.connect(get_settings().pg_dsn,autocommit=True) as conn:
    for old,proof_name in failed:
        proof=json.loads((OUT/proof_name).read_text())
        assert proof['schema_retained_for_audit']==old and proof['completed_cases']==0
        exists=bool(conn.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(old,)).fetchone())
        table=conn.execute('SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s',(old,'agent_sessions')).fetchone()
        sessions=conn.execute(sql.SQL('SELECT count(*) FROM {}.agent_sessions').format(sql.Identifier(old))).fetchone()[0] if table else 0
        if exists and sessions==0: conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(old)))
        absent=not bool(conn.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(old,)).fetchone())
        removed.append({'schema':old,'sessions':sessions,'removed':absent})
    dbs=[r[0] for r in conn.execute("SELECT datname FROM pg_database WHERE datname LIKE 'skillselect_%_test'").fetchall()]
def listeners(port):
    p=subprocess.run(['lsof','-tiTCP:'+str(port),'-sTCP:LISTEN'],capture_output=True,text=True)
    return sorted(set(p.stdout.split()))
before=json.loads((OUT/'canonical-services-before.json').read_text());after={str(p):listeners(p) for p in [8000,3000]}
private={str(p):listeners(p) for p in [8018,8118,6418]}
result={'failed_startup_empty_schema_removed':all(r['removed'] for r in removed),'failed_startup_schemas':removed,'remaining_task_test_databases':dbs,'canonical_before':before,'canonical_after':after,'canonical_listener_pids_unchanged':all(sorted(before[k])==after[k] for k in before),'private_listeners_after_cleanup':private,'private_ports_closed':all(not v for v in private.values())}
(OUT/'final-audit.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:result[k] for k in ['failed_startup_empty_schema_removed','remaining_task_test_databases','canonical_listener_pids_unchanged','private_ports_closed']}))
