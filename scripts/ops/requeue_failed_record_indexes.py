#!/usr/bin/env python3
"""List failed record indexes; --execute requires repeated exact --version IDs.

Uses the host's normal app configuration. Does not build indexes or call models.
Only failed rows are reset; the existing worker owns construction and retries.
"""
import argparse
import json
import logging
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))


def inspect_failed(conn, version_ids=()):
    from app.core.database import fetch_all, fetch_one
    from app.services import patient_record_sourceqa_index as index
    from app.services.patient_record_sourceqa_jobs import failure
    rows = fetch_all(conn, """SELECT version_id,projection_id,error_code,attempts,updated_at
        FROM patient_record_sourceqa_indexes WHERE status='failed'
        AND (%s::text[] IS NULL OR version_id=ANY(%s::text[])) ORDER BY version_id""",
        (list(version_ids) or None, list(version_ids) or None))
    result = []
    for row in rows:
        # Do not echo historical arbitrary/provider error strings.
        code = row['error_code']
        if code not in index.ERROR_REASONS and code != 'PATIENT_RECORD_INDEX_BUILD_FAILED':
            code = 'PATIENT_RECORD_INDEX_INVALID_INPUT'
        item = dict(version_id=row['version_id'], error_code=code,
                    attempts=row['attempts'], projection_changed=None, action='repair_input')
        version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s', (row['version_id'],))
        if not version or version['status'] != 'active':
            item['action'] = 'skip_inactive'
        else:
            try:
                stamp = index.metadata_stamp(conn, version)
                context, _ = index.index_context(conn, version)
                projection = index.projection(context)
                item['projection_changed'] = projection != row['projection_id']
                item['action'] = ('requeue_changed_input' if item['projection_changed'] else
                                  'keep_failed_empty' if code == 'PATIENT_RECORD_INDEX_EMPTY' else
                                  'requeue_after_diagnosis')
                # Internal fence data never reaches CLI output.
                item['_snapshot'] = row
                item['_stamp'] = stamp
                item['_projection'] = projection
            except Exception as exc:
                item['inspection_error'] = failure(exc)[0]
        result.append(item)
    return result


def requeue(conn, item):
    from app.core.database import fetch_one
    from app.services import patient_record_sourceqa_index as index
    from app.services import patient_record_job_process as jobs
    if '_snapshot' not in item:
        return False
    version = jobs.locked_version(conn, item['version_id'])
    if not version or index.metadata_stamp(conn, version) != item['_stamp']:
        return False
    row = item['_snapshot']
    # CAS also protects against a worker/operator changing this row during IO.
    return bool(fetch_one(conn, """UPDATE patient_record_sourceqa_indexes SET
        status='pending',attempts=0,error_code=NULL,lease_token=NULL,lease_until=0,
        chunk_count=0,projection_id=%s,updated_at=now()
        WHERE version_id=%s AND status='failed' AND projection_id=%s AND attempts=%s
        AND error_code IS NOT DISTINCT FROM %s AND updated_at=%s RETURNING version_id""",
        (item['_projection'], row['version_id'], row['projection_id'], row['attempts'],
         row['error_code'], row['updated_at'])))


def public(item):
    return {k:v for k,v in item.items() if not k.startswith('_')}


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--version', action='append', default=[], help='exact version ID; repeat to allowlist')
    args = parser.parse_args(argv)
    if args.execute and not args.version:
        parser.error('--execute requires an exact --version allowlist')
    try:
        for value in args.version:
            uuid.UUID(value)
    except ValueError:
        parser.error('--version must be a technical UUID')
    args.version = list(dict.fromkeys(args.version))
    return args


def main(argv=None):
    args = parse_args(argv)
    logging.disable(logging.CRITICAL)  # dependencies may log raw data/provider errors
    from app.core.database import get_conn
    from app.services.patient_record_sourceqa_jobs import failure
    try:
        with get_conn() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            try:
                rows = inspect_failed(conn, args.version)
            finally:
                conn.rollback()
            print(json.dumps(dict(mode='execute' if args.execute else 'read_only',
                                  count=len(rows), rows=[public(row) for row in rows])), flush=True)
            if args.execute:
                changed = 0
                for row in rows:
                    with conn.transaction():
                        done = requeue(conn, row)
                    changed += int(done)
                    print(json.dumps(dict(version_id=row['version_id'], requeued=int(done))), flush=True)
                print(json.dumps(dict(selected=len(args.version), requeued=changed,
                                      skipped=len(args.version)-changed)), flush=True)
        return 0
    except Exception as exc:
        print(json.dumps(dict(error_code=failure(exc)[0])), flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
