"""Serial, guarded product-route fallback; no server or background worker starts.

The unchanged port-8000 code reproduces the unbounded display path. Use the
worktree's exact HTTP router in-process, real DB, existing local debug admin,
and normal lifecycle logic. Default is read-only; --execute authorizes four IDs.
"""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_db, get_current_user
from app.api.v1.patient_records import router
from app.core.database import get_conn, fetch_one, fetch_all
from app.schemas.auth import CurrentUser

KEEP='5d9a8e1a-d759-48f0-a8b6-15d53c12243e'
TARGETS=['20dde55e-e6cb-4dba-aebc-b91567dd8f3a','0bc54294-7be6-47b6-b8e8-4feab724aea2',
         'd9b1361d-16fa-4e26-8417-7aec785c3b71','b8baeb95-ff5b-47bb-9d18-1c08cd6ef9e8']

def states(conn):
    return fetch_all(conn, '''SELECT version_id,status,revision,file_sha256,parse_run_id,encounter_id,
        source_metadata_json->'source'->>'source_record_key' AS source_key
        FROM encounter_versions WHERE version_id=ANY(%s) ORDER BY version_id''',([KEEP,*TARGETS],))

with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    before=states(conn)
    principal=fetch_one(conn,"SELECT user_id,role,is_active,access_profile FROM users WHERE user_id='default'")
    event_counts={v:fetch_one(conn,"SELECT count(*) AS n FROM encounter_lifecycle_events WHERE target_version_id=%s AND action='void'",(v,))['n'] for v in TARGETS}
    conn.rollback()
assert len(before)==5 and all(r['source_key']=='C02589' for r in before)
assert principal and principal['role']=='admin' and principal['is_active']
keep_before=next(r for r in before if r['version_id']==KEEP)
assert keep_before['status']=='active' and keep_before['revision']==1
for row in before:
    print(json.dumps({k:row[k] for k in ('version_id','status','revision','source_key')}),flush=True)
for module in ('patient_record_versions','patient_record_snapshots'):
    relative='backend/app/services/'+module+'.py'
    original=subprocess.run(['git','show','cb74fe863:'+relative],check=True,capture_output=True).stdout
    main=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')/relative
    print(json.dumps(dict(main_module=module, main_equals_baseline=hashlib.sha256(main.read_bytes()).digest()==hashlib.sha256(original).digest())),flush=True)
if '--execute' not in sys.argv:
    sys.exit(0)
assert all(r['status']=='active' and r['revision']==1 for r in before)

app=FastAPI()
app.include_router(router,prefix='/api/v1')
actor=CurrentUser('default','admin','local debug','local_debug',principal['access_profile'])
app.dependency_overrides[get_current_user]=lambda:actor
def db():
    with get_conn() as conn:
        try:
            conn.execute("SET LOCAL lock_timeout='1s'")
            conn.execute("SET LOCAL statement_timeout='15s'")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
app.dependency_overrides[get_db]=db
client=TestClient(app,raise_server_exceptions=False)
for version_id in TARGETS:
    start=time.perf_counter()
    response=client.post('/api/v1/patient-records/versions/'+version_id+'/void',json={'revision':1})
    seconds=time.perf_counter()-start
    assert response.status_code==200, 'product route failed; inspect status without dumping response'
    assert response.json()['data']['status']=='voided'
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        row=fetch_one(conn,'SELECT status,revision FROM encounter_versions WHERE version_id=%s',(version_id,))
        events=fetch_all(conn,"""SELECT action,actor_id,before_state_json,after_state_json
            FROM encounter_lifecycle_events WHERE target_version_id=%s AND action='void'
            ORDER BY created_at""",(version_id,))
        conn.rollback()
    assert row==dict(status='voided',revision=2) and len(events)==event_counts[version_id]+1
    event=events[-1]
    assert event['actor_id']=='default'
    assert json.loads(event['before_state_json'])[version_id]==dict(status='active',revision=1)
    assert json.loads(event['after_state_json'])[version_id]==dict(status='voided',revision=2)
    print(json.dumps(dict(version_id=version_id,http_status=200,seconds=round(seconds,6),**row,
                          new_void_events=1,actor_id='default')),flush=True)
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    after=states(conn)
    conn.rollback()
assert next(r for r in after if r['version_id']==KEEP)==keep_before
assert all(r['status']=='voided' and r['revision']==2 for r in after if r['version_id']!=KEEP)
print(json.dumps(dict(kept_version_unchanged=True,voided_versions=4)),flush=True)
