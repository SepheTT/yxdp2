#!/usr/bin/env python3
"""Scan by default; --execute repairs through the normal record follow publisher.

Configuration is explicit environment/arguments only; never loads dotenv or a
JWT file. Run on the target host after backup, using its canonical storage root.
"""
import argparse
import json
import os
from pathlib import Path
import sys


def scan(conn, skill_id=None):
    from app.core.database import fetch_all
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.authoring_record_batch_service import published_record_batch
    rows = fetch_all(conn, '''SELECT sv.*,s.skill_name,s.owner_user_id,s.visibility_scope
        FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
        WHERE s.status='published' AND sv.is_published=1 AND sv.runtime_mode='deep_agent'
        AND (%s::text IS NULL OR s.skill_id=%s) ORDER BY s.skill_id,sv.skill_version_id''', (skill_id, skill_id))
    return [dict(skill_id=r['skill_id'], version_id=r['skill_version_id'], skill_name=r['skill_name'])
        for r in rows if has_encounter_input(r) and not published_record_batch(conn,
            skill_id=r['skill_id'], version_id=r['skill_version_id'],
            visibility_scope=r['visibility_scope'], owner=r['owner_user_id'])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--skill-id')
    parser.add_argument('--storage-root', type=Path)
    args = parser.parse_args()
    if not os.environ.get('PG_DSN'):
        parser.error('PG_DSN must be explicitly supplied in the environment')
    if args.execute and not args.storage_root:
        parser.error('--execute requires --storage-root (the target canonical storage directory)')
    os.environ['YXDP2_TEST_MODE'] = '1'  # config owner skips both dotenv files
    os.environ['JWT_SECRET'] = 'record-wrapper-ops-synthetic-unused-jwt-secret'
    os.environ['LLM_MOCK_MODE'] = 'true'
    os.environ['MODEL_REGISTRY_ENABLED'] = 'false'
    if args.storage_root:
        os.environ['STORAGE_ROOT'] = str(args.storage_root.resolve())
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    import psycopg
    from psycopg.rows import dict_row
    from app.services.authoring_record_batch_service import reconcile_record_batch_after_publish
    with psycopg.connect(os.environ['PG_DSN'], row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        try:
            missing = scan(conn, args.skill_id)
        finally:
            conn.rollback()
        print(json.dumps(dict(mode='execute' if args.execute else 'read_only', missing=missing), ensure_ascii=False))
        if not args.execute:
            return 0
        failed = False
        for item in missing:
            # One source per transaction; the shared owner lock rechecks replay.
            with conn.transaction():
                result = reconcile_record_batch_after_publish(conn, skill_id=item['skill_id'], version_id=item['version_id'])
            failed |= result['status'] != 'published'
            print(json.dumps(dict(**item, result=result), ensure_ascii=False))
        return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
