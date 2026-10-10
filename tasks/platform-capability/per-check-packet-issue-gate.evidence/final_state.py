"""Final read-only counts plus owned temporary dependency link cleanup."""
import sys,json,logging,hashlib,subprocess
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[2]
sys.path.insert(0,str(ROOT/'backend'))
from app.core.database import get_conn,fetch_one
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 databases=fetch_one(c,"SELECT count(*) AS n FROM pg_database WHERE datname=%s",('packet_issue_gate_20261011_test',))['n']
 schemas=fetch_one(c,"SELECT count(*) AS n FROM pg_namespace WHERE nspname LIKE 'packissue_eval_%%'")['n']
 draft=fetch_one(c,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',('48a93a9a-a6d1-49ad-8640-da8209224c5c',))
links_removed=0
for rel in ('backend/.venv','frontend/node_modules','agent-runtime/node_modules'):
 p=ROOT/rel;expected=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')/rel
 if p.is_symlink() and p.readlink()==expected:p.unlink();links_removed+=1
frozen=json.loads((HERE/'platform-source-hashes.json').read_text())
drift=[p for p,h in frozen.items() if hashlib.sha256((ROOT/p).read_bytes()).hexdigest()!=h]
result=dict(test_database_count=databases,owned_runtime_schema_prefix_count=schemas,draft_published=bool(draft['is_published']),private_root_exists=(ROOT/'.private-run').exists(),temporary_links_removed=links_removed,source_hash_drift_count=len(drift))
(HERE/'final-state.json').write_text(json.dumps(result,indent=2))
print('final_state_saved')
