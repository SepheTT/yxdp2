import json
from pathlib import Path
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict,make_conninfo
from app.core.config import get_settings
out=Path(__file__).parent
parts=conninfo_to_dict(get_settings().pg_dsn);parts['dbname']='postgres'
suffixes=('targeted','related','related_release_final','node','extra','node_refs','reporter','platform','platform_final','platform_spec_final','platform_release_final')
proof={'removed':[],'active_retained':[]}
with psycopg.connect(make_conninfo(**parts),autocommit=True) as conn:
 for suffix in suffixes:
  name='selected_skill_20261012_'+suffix+'_test'
  if not conn.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():continue
  active=conn.execute('SELECT count(*) FROM pg_stat_activity WHERE datname=%s',(name,)).fetchone()[0]
  if active:proof['active_retained'].append(name);continue
  conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
  proof['removed'].append(name)
(out/'test-cleanup.json').write_text(json.dumps(proof,indent=2))
print('owned test databases removed',len(proof['removed']),'active retained',len(proof['active_retained']))
