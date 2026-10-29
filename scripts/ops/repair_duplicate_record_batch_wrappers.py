#!/usr/bin/env python3
"""Archive duplicate generated record wrappers; dry-run unless --execute.

Pass --dsn explicitly. No dotenv, credential files or credential environment
variables are read by this script. Dry-run uses a read-only PG transaction.
"""
import argparse
import builtins
import json
from pathlib import Path
import sys


REASON = '重复的病历批量入口；由跟随当前单份已发布版本的入口替代'


def scan(conn, skill_id=None):
    from app.core.database import fetch_all
    from app.services.authoring_record_batch_service import (
        generated_record_batch_child, published_record_batch, record_batch_wrapper_versions,
    )
    from app.services.patient_record_publish_service import has_encounter_input
    singles = fetch_all(conn, '''SELECT sv.*,s.skill_name,s.visibility_scope,s.department_id,s.owner_user_id
        FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
        WHERE s.status='published' AND NULLIF(s.archived_at,'') IS NULL
        AND NULLIF(s.replaced_by_skill_id,'') IS NULL AND sv.is_published=1
        AND sv.runtime_mode='deep_agent' AND (%s::text IS NULL OR s.skill_id=%s)
        ORDER BY s.skill_id''', (skill_id, skill_id))
    plans = []
    for single in singles:
        if not has_encounter_input(single):
            continue
        wrappers = record_batch_wrapper_versions(conn, skill_id=single['skill_id'])
        if len(wrappers) < 2:
            continue
        keep = published_record_batch(conn, skill_id=single['skill_id'],
            version_id=single['skill_version_id'], visibility_scope=single['visibility_scope'],
            owner=single['owner_user_id'])
        latest = next((w for w in wrappers if keep and w['skill_id'] == keep['skill_id']), None)
        plan = dict(skill_id=single['skill_id'], skill_name=single['skill_name'],
            single_version_id=single['skill_version_id'], keep=None, archive=[], skipped=[])
        if not latest or latest['skill_version_id'] != keep['skill_version_id'] or not generated_record_batch_child(conn, latest):
            plan['skipped'].append(dict(reason='no_unedited_current_published_wrapper'))
            plans.append(plan)
            continue
        plan['keep'] = dict(skill_id=keep['skill_id'], version_id=keep['skill_version_id'])
        for wrapper in wrappers:
            if wrapper['skill_id'] == keep['skill_id']:
                continue
            child = generated_record_batch_child(conn, wrapper)
            reason = None
            if not child or child['skill_id'] != single['skill_id']:
                reason = 'author_edited_or_not_generated'
            elif wrapper['status'] != 'published' or not wrapper['is_published']:
                reason = 'latest_version_not_published'
            elif any(wrapper.get(key) != single.get(key) for key in ('visibility_scope', 'department_id', 'owner_user_id')):
                reason = 'distribution_or_owner_mismatch'
            if reason:
                plan['skipped'].append(dict(skill_id=wrapper['skill_id'], reason=reason))
                continue
            plan['archive'].append(dict(skill_id=wrapper['skill_id'], version_id=wrapper['skill_version_id'],
                single_version_id=child['skill_version_id'], status='archived',
                archived_reason=REASON, replaced_by_skill_id=keep['skill_id']))
        plans.append(plan)
    return plans


def repair(conn, skill_id):
    """Recheck under the same source/wrapper locks as follow-publish; no commit."""
    from app.core.database import fetch_one, execute, utc_now_iso
    from app.services.authoring_record_batch_service import record_batch_wrapper_versions
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    for wrapper in sorted(record_batch_wrapper_versions(conn, skill_id=skill_id), key=lambda w: w['skill_id']):
        fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (wrapper['skill_id'],))
        fetch_one(conn, '''SELECT skill_version_id FROM skill_versions WHERE skill_id=%s
            ORDER BY created_at DESC,skill_version_id DESC LIMIT 1 FOR UPDATE''', (wrapper['skill_id'],))
    plans = scan(conn, skill_id)
    now = utc_now_iso()
    for plan in plans:
        for item in plan['archive']:
            execute(conn, '''UPDATE skills SET status='archived',archived_at=%s,archived_reason=%s,
                replaced_by_skill_id=%s,replaced_at=%s,replacement_reason=%s,updated_at=%s
                WHERE skill_id=%s AND status='published' AND NULLIF(archived_at,'') IS NULL''',
                (now, REASON, item['replaced_by_skill_id'], now, REASON, now, item['skill_id']))
    return plans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True, help='Explicit target PostgreSQL connection string')
    parser.add_argument('--skill-id', help='Limit to one single skill')
    parser.add_argument('--execute', action='store_true', help='Apply archives (default: read-only dry-run)')
    args = parser.parse_args()
    # Config owner skips dotenv even if an imported service later needs settings.
    builtins._yxdp2_test_mode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(args.dsn, row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        try:
            plans = scan(conn, args.skill_id)
        finally:
            conn.rollback()
        print(json.dumps(dict(mode='execute' if args.execute else 'dry_run', plans=plans), ensure_ascii=False))
        if args.execute:
            for plan in plans:
                with conn.transaction():
                    applied = repair(conn, plan['skill_id'])
                print(json.dumps(dict(applied=applied), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
