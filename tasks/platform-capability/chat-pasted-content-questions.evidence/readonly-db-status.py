import json,time
from pathlib import Path
import psycopg
from app.core.config import get_settings
out=Path(__file__).resolve().parent
try:
 with psycopg.connect(get_settings().pg_dsn,connect_timeout=5) as conn:
  total=conn.execute("SELECT count(*) FROM pg_stat_activity").fetchone()[0]
  records=[json.loads(p.read_text()) for p in out.glob('*offline-summary*.json')]
  names=list({r['database'] for r in records})
  own=conn.execute('SELECT count(*) FROM pg_database WHERE datname=ANY(%s)',(names,)).fetchone()[0]
  prefixed=conn.execute("SELECT datname FROM pg_database WHERE datname ~ '^pasteqa_[0-9]+_test$'").fetchall()
  tests=conn.execute("SELECT count(*) FROM pg_stat_activity WHERE datname LIKE '%_test'").fetchone()[0]
 result={'at':time.time(),'pg_stat_activity':total,'recorded_task_test_databases_remaining':own,'matching_prefix_databases_not_assumed_owned':[r[0] for r in prefixed if r[0] not in names],'test_database_connections':tests}
except Exception as exc:
 result={'at':time.time(),'error_type':type(exc).__name__}
with (out/'readonly-db-status.jsonl').open('a') as log:log.write(json.dumps(result)+'\n')
print(json.dumps(result))
