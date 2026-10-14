"""Real-data read-only route timings with full-content reads forbidden."""
import json
import resource
import time
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_db, get_current_user
from app.api.v1.patient_records import router
from app.core.database import get_conn, fetch_one
from app.schemas.auth import CurrentUser
from app.services import patient_record_snapshots as snapshots

KEEP='5d9a8e1a-d759-48f0-a8b6-15d53c12243e'
with get_conn() as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    principal=fetch_one(conn,"SELECT user_id,role,is_active,access_profile FROM users WHERE user_id='default'")
    conn.rollback()
assert principal and principal['role']=='admin' and principal['is_active']
app=FastAPI()
app.include_router(router,prefix='/api/v1')
app.dependency_overrides[get_current_user]=lambda:CurrentUser('default','admin','local debug','local_debug',principal['access_profile'])
def db():
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL statement_timeout='15s'")
        try:
            yield conn
        finally:
            conn.rollback()
app.dependency_overrides[get_db]=db
client=TestClient(app,raise_server_exceptions=False)
with patch.object(snapshots,'load_snapshot',side_effect=AssertionError('full snapshot')) as load, \
     patch.object(snapshots,'read_original',side_effect=AssertionError('original')):
    for path in ('/versions/'+KEEP,'/versions/'+KEEP+'/progress','/versions?limit=50'):
        start=time.perf_counter()
        response=client.get('/api/v1/patient-records'+path)
        seconds=time.perf_counter()-start
        assert response.status_code==200
        data=response.json()['data']
        if 'items' in data:
            assert any(r['version_id']==KEEP for r in data['items'])
        else:
            assert data['version_id']==KEEP
        print(json.dumps(dict(route=path,http_status=200,seconds=round(seconds,6),
                              load_snapshot_calls=load.call_count,
                              peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1048576,2))),flush=True)
