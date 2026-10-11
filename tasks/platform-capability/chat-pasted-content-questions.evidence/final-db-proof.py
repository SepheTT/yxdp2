import json,re
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict,make_conninfo
from app.core.config import get_settings
out=Path(__file__).resolve().parent
names=set()
for p in out.glob('*summary*.json'):
 d=json.loads(p.read_text())
 if isinstance(d,dict) and isinstance(d.get('database'),str):
  assert re.fullmatch(r'pasteqa_[0-9]+_test',d['database'])
  names.add(d['database'])
parts=conninfo_to_dict(get_settings().pg_dsn);parts['dbname']='postgres'
with psycopg.connect(make_conninfo(**parts)) as conn:
 remaining=conn.execute('SELECT datname FROM pg_database WHERE datname=ANY(%s)',(sorted(names),)).fetchall()
result={'exact_recorded_test_database_count':len(names),'remaining_recorded_test_databases':len(remaining),'all_recorded_test_databases_absent':not remaining,'method':'Read-only exact names from this task summaries; no prefix scan or deletion.'}
(out/'final-database-proof.json').write_text(json.dumps(result,indent=2)+'\n')
assert not remaining
print(json.dumps(result))
