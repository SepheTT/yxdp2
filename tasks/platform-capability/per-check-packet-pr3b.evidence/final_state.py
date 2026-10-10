"""Readonly runtime cleanup and draft status; counts/hashes only."""
import sys,json,socket,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
from app.core.database import get_conn,fetch_one
OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
try:
 cleanup=json.loads((OUT/'real-cleanup.json').read_text());summary=json.loads((OUT/'real-summary.json').read_text())
 with get_conn() as c:
  c.execute('SET TRANSACTION READ ONLY')
  draft=fetch_one(c,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',('ce28bd00-d308-4a8b-aad4-0b8bc275a260',))
  n=fetch_one(c,'SELECT count(*) AS n FROM pg_namespace WHERE nspname=%s',(summary['runtime_schema'],))['n']
  db=fetch_one(c,'SELECT count(*) AS n FROM pg_database WHERE datname=%s',('packet_pr3b_20261010_test',))['n']
 with socket.socket() as s:closed=s.connect_ex(('127.0.0.1',8017))!=0
 hashes=json.loads((OUT/'platform-source-hashes.json').read_text())
 drift=[p for p,h in hashes.items() if hashlib.sha256((ROOT/p).read_bytes()).hexdigest()!=h]
 result=dict(draft_unpublished=draft is not None and not draft['is_published'],runtime_schema_count=n,test_database_count=db,isolated_port_closed=closed,private_capture_exists=(ROOT/'.private-run').exists(),source_drift_count=len(drift),remaining_redis_keys=cleanup['remaining_keys'])
 (OUT/'final-state.json').write_text(json.dumps(result,indent=2))
 print('final_state_saved source_drift_count',len(drift))
except Exception as exc:print('final_state_stopped',type(exc).__name__);sys.exit(1)
