import json,socket,subprocess
from pathlib import Path
from psycopg import connect
from app.core.config import get_settings
out=Path(__file__).resolve().parent
with connect(get_settings().pg_dsn) as conn:
    names=[r[0] for r in conn.execute("SELECT datname FROM pg_database WHERE datname LIKE 'pastefollow_%_test'").fetchall()]
    schemas=[r[0] for r in conn.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'agent_runtime_pastefollow_%' ORDER BY nspname").fetchall()]
    count=conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
ports={}
for port in [8000,3000,8036,8136,6436]:
    with socket.socket() as sock:ports[str(port)]=sock.connect_ex(('127.0.0.1',port))==0
record={'pg_stat_activity':count,'task_test_databases':names,'retained_private_runtime_schemas':schemas,'ports_listening':ports}
try:
    pids={}
    for port in [8000,3000]:
        proc=subprocess.run(['/usr/sbin/lsof','-nP','-t',f'-iTCP:{port}','-sTCP:LISTEN'],capture_output=True,text=True)
        pids[str(port)]=[int(n) for n in proc.stdout.split() if n.isdecimal()]
    record['shared_listener_pids']=pids
except PermissionError:record['shared_listener_pid_inventory_unavailable']=True
(out/'isolation-current.json').write_text(json.dumps(record,indent=2))
print('test_databases_present',len(names),'private_ports_closed',all(not ports[str(p)] for p in [8036,8136,6436]))
