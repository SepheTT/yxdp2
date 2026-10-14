"""Explicit local acceptance imports; no LLM, no raw patient output, no DSN construction."""
import json
import os
import time
import uuid
from pathlib import Path
from unittest.mock import patch
from app.core.database import get_conn, fetch_one
from app.services import patient_record_snapshots as his, patient_record_facts_storage as store


def measure(case_id, username):
    started=time.monotonic()
    with get_conn() as conn:
        user=fetch_one(conn,'SELECT user_id,role FROM users WHERE username=%s',(username,))
        if not user or user['role']!='member':raise ValueError('MEMBER_ACCOUNT_REQUIRED')
        op=his.import_snapshot(conn,user['user_id'],case_id,'his-structured-timing-'+uuid.uuid4().hex)
    imported=time.monotonic()
    with patch.object(store,'call_model',side_effect=AssertionError('LLM_FORBIDDEN')):
        his.run_snapshot_sync(op['operation_id'])
        ready=time.monotonic()
        with get_conn() as conn:
            version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(op['version_id'],))
            gid=version['current_fact_generation_id']
            if not gid:raise ValueError('FACTS_NOT_PUBLISHED')
            current=fetch_one(conn,'SELECT status,coverage_json FROM encounter_fact_generations WHERE generation_id=%s',(gid,))
            if current['status']!='published':raise ValueError('FACTS_NOT_PUBLISHED')
            coverage=json.loads(current['coverage_json'])
            counts=conn.execute('SELECT dimension,count(*) n FROM encounter_facts WHERE generation_id=%s GROUP BY dimension',(gid,)).fetchall()
    result=dict(case_id=case_id,version_id=version['version_id'],generation_id=gid,details=coverage['expected_detail_count'],
        import_seconds=round(imported-started,3),total_seconds=round(ready-started,3),verification_seconds=round(time.monotonic()-ready,3),
        fact_counts={r['dimension']:r['n'] for r in counts},model_calls=coverage['model_calls'],
        uncovered=coverage['uncovered'],temporary_duplicates=len(coverage['temporary_duplicates']))
    print(json.dumps(result,ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    from app.services.auth_service import create_user
    username=os.environ['STUDIO_USER']+'-his-timing-'+uuid.uuid4().hex[:8]
    with get_conn() as conn:
        create_user(conn,username=username,password=os.environ['STUDIO_PASS'],role='member',display_name='HIS性能验收')
        conn.commit()
    output=[]
    for cid in ('C01923','C02589'):
        output.append(measure(cid,username))
        Path('tasks/platform-capability/his-structured-timing-2026-10-14.json').write_text(json.dumps(output,ensure_ascii=False,indent=2))
