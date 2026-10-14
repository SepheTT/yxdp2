"""One-shot timing: import C01923 once; reuse the retained large version.

No worker starts. Journal prevents repeated imports. Void timing-only versions
through the product handler, with revision checks and lifecycle audit.
"""
import gc
import json
import logging
import os
import re
import resource
import time
import uuid
from pathlib import Path
from unittest.mock import patch
from app.core.database import get_conn, fetch_one
from app.services import patient_record_snapshots as his, patient_record_facts_storage as store

LARGE_VERSION = '5d9a8e1a-d759-48f0-a8b6-15d53c12243e'
MEDIAN_VERSION = '3b9cc058-7094-4d94-b234-d7e9dc79eddf'
OUTPUT = Path('tasks/platform-capability/his-structured-timing-resumed-2026-10-14.json')


def save(report):
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')


def peak():
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024/1024, 1)


def inspect(version_id):
    with get_conn() as conn:
        version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (version_id,))
        gid = version['current_fact_generation_id']
        row = fetch_one(conn, 'SELECT status,coverage_json FROM encounter_fact_generations WHERE generation_id=%s', (gid,))
        if not row or row['status'] != 'published':
            raise ValueError('FACTS_NOT_PUBLISHED')
        cov = json.loads(row['coverage_json'])
        counts = conn.execute('SELECT dimension,count(*) n FROM encounter_facts WHERE generation_id=%s GROUP BY dimension', (gid,)).fetchall()
    return dict(generation_id=gid, details=cov['expected_detail_count'],
                fact_counts={r['dimension']:r['n'] for r in counts},
                model_calls=cov['model_calls'], uncovered=cov['uncovered'],
                temporary_duplicates=len(cov['temporary_duplicates']))


def project_existing(version_id, case_id):
    started = time.monotonic()
    with patch.object(store, 'call_model', side_effect=AssertionError('LLM_FORBIDDEN')) as model:
        with get_conn() as conn:
            version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (version_id,))
            if version['status'] != 'active' or version['source_metadata_json']['source']['source_record_key'] != case_id:
                raise ValueError('ACTIVE_VERSION_REQUIRED')
            store.schedule(conn, version)
            conn.commit()
        ready = time.monotonic()
        result = inspect(version_id)
        model.assert_not_called()
    return dict(**result, case_id=case_id, version_id=version_id,
                measurement='existing_version_to_published_no_import',
                facts_available_seconds=round(ready-started,3),
                verification_seconds=round(time.monotonic()-ready,3), script_peak_rss_mib=peak())


def void_test_version(version_id):
    from app.api.v1.patient_records import void_version, RevisionBody
    from app.schemas.auth import CurrentUser
    with get_conn() as conn:
        v = fetch_one(conn, 'SELECT uploaded_by,status,revision FROM encounter_versions WHERE version_id=%s', (version_id,))
        if v['status'] != 'voided':
            user = CurrentUser(v['uploaded_by'], 'member', 'HIS性能验收', 'debug')
            void_version(version_id, RevisionBody(revision=v['revision']), user, conn)
        return fetch_one(conn, "SELECT version_id,status,created_at,source_metadata_json->'source'->>'source_record_key' case_id FROM encounter_versions WHERE version_id=%s", (version_id,))


def main():
    logging.disable(logging.CRITICAL)
    report = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {'new_versions': [], 'measurements': []}
    save(report)
    if not report.get('median_import_attempted'):
        from app.services.auth_service import create_user
        username = os.environ['STUDIO_USER']+'-his-resumed-'+uuid.uuid4().hex[:8]
        with get_conn() as conn:
            actor = create_user(conn, username=username, password=os.environ['STUDIO_PASS'], role='member', display_name='HIS性能验收')
            conn.commit()
        report.update(median_import_attempted=True, actor_id=actor,
                      idempotency_key='his-structured-resumed-'+uuid.uuid4().hex)
        save(report)
        started = time.monotonic()
        with get_conn() as conn:
            op = his.import_snapshot(conn, actor, 'C01923', report['idempotency_key'])
            version = fetch_one(conn, 'SELECT version_id,created_at FROM encounter_versions WHERE version_id=%s', (op['version_id'],))
        report['new_versions'].append({**version, 'case_id':'C01923', 'purpose':'timing_only'})
        report['median_import_seconds'] = round(time.monotonic()-started,3)
        save(report)
        try:
            with patch.object(store, 'call_model', side_effect=AssertionError('LLM_FORBIDDEN')) as model:
                his.run_snapshot_sync(op['operation_id'])
                ready = time.monotonic()
                result = inspect(op['version_id'])
                model.assert_not_called()
            report['measurements'].append(dict(**result, case_id='C01923', version_id=op['version_id'],
                measurement='single_import_to_published', total_seconds=round(ready-started,3),
                import_seconds=report['median_import_seconds'], script_peak_rss_mib=peak()))
        finally:
            report['new_versions'][0].update(void_test_version(op['version_id']))
            save(report)
    gc.collect()
    if not any(x['case_id']=='C01923' for x in report['measurements']):
        # A failed one-shot import is never retried. Reuse the pre-existing
        # median case and label this narrower measurement explicitly.
        report['measurements'].append(project_existing(MEDIAN_VERSION, 'C01923'))
        save(report)
    if not any(x['case_id']=='C02589' for x in report['measurements']):
        report['measurements'].append(project_existing(LARGE_VERSION, 'C02589'))
        save(report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        code = str(exc) if re.fullmatch('[A-Z_]+', str(exc)) else None
        print(json.dumps({'error_type':type(exc).__name__, 'error_code':code}))
        raise SystemExit(1)
