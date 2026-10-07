#!/usr/bin/env python3
"""Explicit admin draft import. Does not publish, run models, or configure routes."""
import argparse
import json
from app.core.database import get_conn, fetch_one
from app.services.patient_record_run_context import load_user
from app.services.skill_service import create_skill, create_skill_version
from app.services.ppi_review_workflow import fixed_definition
from app.services.general_workflow_v2_service import DbDependencyResolver
from app.services.kb_service import bind_existing_doc


def import_draft(conn, *, user_id, doc_ids, skill_code, content_version='v7', max_concurrency=None, skill_id=None):
    actor = load_user(conn, user_id)
    if actor.role != 'admin': raise ValueError('admin_required')
    existing = None
    if skill_id:
        # Add a new version to the existing PPI workflow instead of creating a
        # same-named copy (2026-10-06: copies cluttered the capability list).
        existing = fetch_one(conn, "SELECT skill_id, skill_name, skill_kind, archived_at FROM skills WHERE skill_id=%s", (skill_id,))
        if not existing or existing['skill_kind'] != 'workflow' or existing['archived_at'] or not str(existing['skill_name']).startswith('PPI处方表点评'):
            raise ValueError('skill_id_not_an_active_ppi_workflow')
    elif fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_code=%s', (skill_code,)):
        raise ValueError('skill_code_exists_choose_another')
    definition = fixed_definition(doc_ids, content_version=content_version, max_concurrency=max_concurrency)
    from app.services.general_workflow_v2_registry import authoring_node_issues
    if authoring_node_issues(definition):
        raise ValueError('workflow_legacy_node_read_only: fixed PPI import retired; call a published ordinary skill')
    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=True)
    for doc_id in doc_ids: resolver._readable_document(doc_id)
    sid = existing['skill_id'] if existing else create_skill(conn, {'skill_name': 'PPI处方表点评（模型初评）', 'skill_code': skill_code,
        'skill_category': 'workflow', 'applicable_review_type': 'general', 'execution_profile': 'general_flexible',
        'skill_scope': 'general', 'skill_kind': 'workflow', 'domain_engine': 'general',
        'owner_user_id': user_id, 'updated_by': user_id, 'visibility_scope': 'user'})
    bound = {r['doc_id'] for r in (conn.execute('SELECT doc_id FROM skill_kb_bindings WHERE skill_id=%s', (sid,)).fetchall() if existing else [])}
    for doc_id in sorted(set(doc_ids) - bound): bind_existing_doc(conn, sid, doc_id)
    vid = create_skill_version(conn, sid, {'version_label': 'ppi-v10-20261006' if content_version == 'v10' else 'ppi-v9-20261006' if content_version == 'v9' else 'ppi-v8-20261006' if content_version == 'v8' else 'ppi-v7-20261005' if content_version == 'v7' else 'ppi-gastritis-20261005-v6' if content_version == 'v6' else 'ppi-run8-followup-20261005-v5' if content_version == 'v5' else 'ppi-run7-followup-20261005-v4' if content_version == 'v4' else 'ppi-io-control-20261005-r2', 'runtime_mode': 'workflow',
        'workflow_definition': definition, 'clinical_intent': '逐处方PPI模型初评，待药师审核',
        'input_schema': {'fields': definition['nodes'][0]['config']['fields']},
        'output_schema': {}, 'updated_by': user_id}, caller_is_admin=True, caller_user_id=user_id)
    return {'skill_id': sid, 'skill_version_id': vid, 'published': False,
        'editor_url': f'/skill-studio/flow/{sid}?format=general_workflow_v2&version_id={vid}',
        'run_url_after_publish': f'/skills/{sid}/run?version_id={vid}'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--admin-user-id', required=True)
    parser.add_argument('--doc-id', action='append', required=True)
    parser.add_argument('--skill-code', default='ppi_review_20261005_v7')
    parser.add_argument('--skill-id', default=None, help='add a new version to this existing PPI workflow instead of creating a copy')
    parser.add_argument('--content-version', choices=['v3', 'v4', 'v5', 'v6', 'v7', 'v8', 'v9', 'v10'], default='v7')
    parser.add_argument('--max-concurrency', type=int, default=None, help='v7/v8/v9/v10 default to 6; 1-60; legacy versions require 1')
    args = parser.parse_args()
    with get_conn() as conn:
        result = import_draft(conn, user_id=args.admin_user_id, doc_ids=args.doc_id, skill_code=args.skill_code, content_version=args.content_version, max_concurrency=args.max_concurrency, skill_id=args.skill_id)
        conn.commit()
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__': main()
