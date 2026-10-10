"""Verify owned resource cleanup and frozen source hashes; no secrets/PHI."""
import sys,json,hashlib,logging,socket
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[2];sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from app.core.database import get_conn,fetch_one,fetch_all
summary=json.loads((HERE/'real-summary.json').read_text());draft=json.loads((HERE/'test-draft.json').read_text())
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 test_db_count=fetch_one(c,'SELECT count(*) AS n FROM pg_database WHERE datname=%s',('packet_headers_context_20261011_test',))['n']
 schema_count=fetch_one(c,'SELECT count(*) AS n FROM pg_namespace WHERE nspname=%s',(summary['runtime_schema'],))['n']
 versions=fetch_all(c,'SELECT skill_version_id,is_published FROM skill_versions WHERE skill_version_id=ANY(%s)',([draft['version_id'],draft['base_version_id']],))
 pids=[]
for rel in ['backend/.venv','frontend/node_modules','agent-runtime/node_modules']:
 link=ROOT/rel;expected=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')/rel
 if link.is_symlink() and link.resolve()==expected.resolve():link.unlink()
base=json.loads((HERE/'platform-source-hashes.json').read_text())
state=dict(test_database_count=test_db_count,owned_runtime_schema_count=schema_count,private_body_exists=(ROOT/'.private-run').exists(),draft_versions_found=len(versions),drafts_unpublished=all(not v['is_published'] for v in versions),temporary_dependency_links_remaining=sum((ROOT/rel).is_symlink() for rel in ['backend/.venv','frontend/node_modules','agent-runtime/node_modules']),platform_source_hash_drift_count=sum(hashlib.sha256((ROOT/n).read_bytes()).hexdigest()!=h for n,h in base.items()),isolated_port_open=False)
with socket.socket() as s:
 s.settimeout(1);state['isolated_port_open']=s.connect_ex(('127.0.0.1',8017))==0
(HERE/'final-state.json').write_text(json.dumps(state,indent=2));print('final_state_saved')
