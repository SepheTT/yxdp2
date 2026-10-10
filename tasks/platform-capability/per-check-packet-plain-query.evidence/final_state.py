"""Read-only cleanup verification; code/count/hash projection only."""
import json, logging, sys, hashlib, re, os
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path[:0]=[str(ROOT/'backend')]
logging.disable(logging.CRITICAL)
from app.core.database import get_conn,fetch_one
import redis
summary=json.loads((HERE/'real-summary.json').read_text())
schema=summary['runtime_schema']
if not re.fullmatch(r'packplain_eval_[0-9a-f]{12}',schema):raise RuntimeError('schema_identity_invalid')
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    schemas=fetch_one(conn,'SELECT count(*) AS n FROM pg_namespace WHERE nspname=%s',(schema,))['n']
    databases=fetch_one(conn,'SELECT count(*) AS n FROM pg_database WHERE datname=%s',('packet_plain_20261010_test',))['n']
u=urlsplit(os.environ['REDIS_URL'])
client=redis.Redis.from_url(urlunsplit(u._replace(path='/9')))
remaining=client.dbsize();client.close()
frozen=json.loads((HERE/'platform-verified-source-hashes.json').read_text())
drift=sum(hashlib.sha256((ROOT/n).read_bytes()).hexdigest()!=h for n,h in frozen.items())
result=dict(runtime_schema_count=schemas,test_database_count=databases,redis_db=9,redis_remaining_keys=remaining,
    private_run_exists=(ROOT/'.private-run').exists(),frozen_source_drift_count=drift)
(HERE/'final-state.json').write_text(json.dumps(result,indent=2))
print('final_state_saved')
if schemas or databases or remaining or drift or result['private_run_exists']:raise SystemExit(1)
