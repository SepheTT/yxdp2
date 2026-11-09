#!/usr/bin/env python3
"""Restore this exact environment seed's source scope; never write the source DB.

Default is read-only. --apply changes only the isolated file/KB scope fields.
Content, index rows, files, parse runs and projections are never rewritten.
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
import traceback

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from common import DB, HERE, PRIVATE, ROOT, config, digest, install_env, save, source_conn
from admin_evidence import Stop, load, now, require, safe_usage, usage_snapshot
from copy_reference import DOC_ID, TABLES

FILE_ID = '0c54cee6-2ead-48c3-973a-081b9eb6f63c'
OUT = HERE / 'e4-evidence'
SCOPE_FIELDS = {
    'files': ('owner_user_id', 'uploaded_by', 'visibility_scope', 'department_id', 'folder_id'),
    'kb_documents': ('owner_user_id', 'visibility_scope', 'department_id', 'kb_tier'),
}


def source_scope(accounts):
    """Map the original admin principal to the isolated admin, not the member."""
    from app.services.library_access_service import resolve_readable_doc_ids
    with source_conn() as conn:
        conn.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        require(conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on', 'source_read_only_required')
        file = conn.execute('SELECT * FROM files WHERE file_id=%s', (FILE_ID,)).fetchone()
        doc = conn.execute('SELECT * FROM kb_documents WHERE doc_id=%s', (DOC_ID,)).fetchone()
        require(file and doc and doc['source_file_id'] == FILE_ID, 'exact_source_pair_required')
        parsed = conn.execute('SELECT * FROM document_parse_runs WHERE parse_run_id=%s', (doc['active_parse_run_id'],)).fetchone()
        projection = conn.execute('SELECT * FROM document_retrieval_projections WHERE projection_id=%s', (doc['active_retrieval_projection_id'],)).fetchone()
        require(parsed and projection, 'source_active_material_required')
        owner = conn.execute('SELECT user_id,role,department FROM users WHERE user_id=%s', (file['owner_user_id'],)).fetchone()
        require(owner and owner['role'] == 'admin' and owner['department'] is None, 'observed_source_admin_semantics_changed')
        require(file['owner_user_id'] == file['uploaded_by'] == doc['owner_user_id'], 'source_owner_relationship_changed')
        require(file['folder_id'] is None and file['department_id'] is None and doc['department_id'] is None, 'source_affiliation_changed_reinspect')
        original = {table: {key: row[key] for key in fields} for table, fields in SCOPE_FIELDS.items()
                    for row in [file if table == 'files' else doc]}
        expected = json.loads(json.dumps(original))
        for table in expected:
            expected[table]['owner_user_id'] = accounts['admin']['user_id']
        expected['files']['uploaded_by'] = accounts['admin']['user_id']
        readable = {
            'admin': resolve_readable_doc_ids(conn, user_id=owner['user_id'], is_admin=True, requested_doc_ids=[DOC_ID]) == [DOC_ID],
            # This is the same non-owner, no-department principal as our member.
            'member': resolve_readable_doc_ids(conn, user_id=accounts['member']['user_id'], is_admin=False, requested_doc_ids=[DOC_ID]) == [DOC_ID],
        }
        require(conn.execute('SELECT department FROM users WHERE user_id=%s', (accounts['member']['user_id'],)).fetchone() is None,
                'isolated_member_id_collides_with_source_user')
        result = dict(checked_at=now(), source_read_only=True, original_scope=original,
            expected_scope=expected, expected_readability=readable,
            owner_mapping=dict(source_user_id=owner['user_id'], source_role=owner['role'], isolated_role='admin',
                               isolated_user_id=accounts['admin']['user_id']),
            file_id=FILE_ID, doc_id=DOC_ID, source_pdf_sha256=file['file_sha256'],
            parse_run_id=doc['active_parse_run_id'], projection_id=doc['active_retrieval_projection_id'],
            parse_hashes={k: v for k, v in parsed.items() if k.endswith('_hash')},
            projection_hashes={k: v for k, v in projection.items() if k.endswith('_hash')},
            active_projection_hash=doc['active_projection_hash'], folder_id=None,
            kb_affiliation=dict(kb_tier=doc['kb_tier'], department_id=doc['department_id']))
        conn.rollback()
    return result


def material_hashes(conn, receipt):
    """Hash every copied non-scope row without exposing any source text."""
    projection = conn.execute('SELECT * FROM document_retrieval_projections WHERE projection_id=%s', (receipt['projection_id'],)).fetchone()
    require(projection is not None, 'projection_missing')
    hashes = {}
    for table in TABLES:
        if table in SCOPE_FIELDS:
            continue
        if table == 'documents':
            where, params = 'document_id=%s', (DOC_ID,)
        elif table in ('document_structure_annotations', 'document_structure_nodes'):
            where, params = 'annotation_id=%s', (projection['structure_annotation_id'],)
        elif table == 'document_retrieval_projections':
            where, params = 'projection_id=%s', (receipt['projection_id'],)
        elif table in ('kb_chunks', 'retrieval_chunks'):
            where, params = 'doc_id=%s AND projection_id=%s', (DOC_ID, receipt['projection_id'])
        else:
            where, params = 'parse_run_id=%s', (receipt['parse_run_id'],)
        rows = conn.execute(sql.SQL('SELECT * FROM {} WHERE ' + where).format(sql.Identifier(table)), params).fetchall()
        hashes[table] = dict(count=len(rows), sha256=digest(sorted(digest(dict(row)) for row in rows)))
    return hashes


def snapshot(conn, accounts, receipt):
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.general_authoring_service import bindable_file_where, _resolve_resources, ResourceBindingError
    from app.services.library_access_service import resolve_readable_doc_ids
    file = conn.execute('SELECT * FROM files WHERE file_id=%s', (FILE_ID,)).fetchone()
    doc = conn.execute('SELECT * FROM kb_documents WHERE doc_id=%s', (DOC_ID,)).fetchone()
    require(file and doc and doc['source_file_id'] == FILE_ID, 'isolated_seed_pair_required')
    require(doc['active_parse_run_id'] == receipt['parse_run_id'] and doc['active_retrieval_projection_id'] == receipt['projection_id'], 'seed_active_identity_changed')
    require(Path(file['stored_path']).resolve().is_relative_to(ROOT / 'storage'), 'isolated_pdf_path_required')
    ir = load_document_ir(conn, receipt['parse_run_id'])
    parsed = conn.execute('SELECT * FROM document_parse_runs WHERE parse_run_id=%s', (receipt['parse_run_id'],)).fetchone()
    projection = conn.execute('SELECT * FROM document_retrieval_projections WHERE projection_id=%s', (receipt['projection_id'],)).fetchone()
    require(ir['document_ir']['ir_hash'] == receipt['document_ir_hash'], 'seed_ir_hash_changed')
    require(file['file_sha256'] == receipt['source_pdf_sha256'] == digest(Path(file['stored_path']).read_bytes()), 'seed_pdf_hash_changed')
    assets = {p: digest((ROOT / 'storage' / p).read_bytes()) for p in receipt['files']}
    require(all(sha == receipt['files'][p]['sha256'] for p, sha in assets.items()), 'seed_asset_hash_changed')
    roles = {}
    for role in ('admin', 'member'):
        uid = accounts[role]['user_id']
        predicate, params = bindable_file_where(user_id=uid, is_admin=role == 'admin')
        bindable = conn.execute('SELECT EXISTS(SELECT 1 FROM files f WHERE file_id=%s AND ' + predicate + ') AS allowed',
                               (FILE_ID, *params)).fetchone()['allowed']
        try:
            resources = _resolve_resources(conn, resources=[dict(file_id=FILE_ID, role='reference')], user_id=uid, is_admin=role == 'admin')
            resolved = len(resources) == 1 and resources[0]['doc_id'] == DOC_ID and resources[0]['readable']
        except ResourceBindingError:
            resolved = False
        roles[role] = dict(bindable=bindable, resource_resolver_allowed=bool(resolved),
            kb_readable=resolve_readable_doc_ids(conn, user_id=uid, is_admin=role == 'admin', requested_doc_ids=[DOC_ID]) == [DOC_ID])
    return dict(scope={table: {key: row[key] for key in fields} for table, fields in SCOPE_FIELDS.items()
                      for row in [file if table == 'files' else doc]},
        non_scope_row_hashes={table: digest({k: v for k, v in row.items() if k not in SCOPE_FIELDS[table]})
                             for table, row in [('files', file), ('kb_documents', doc)]},
        roles=roles, asset_hashes=assets, material_hashes=material_hashes(conn, receipt),
        document_ir_hash=ir['document_ir']['ir_hash'], pdf_sha256=file['file_sha256'],
        parse_hashes={k: v for k, v in parsed.items() if k.endswith('_hash')},
        projection_hashes={k: v for k, v in projection.items() if k.endswith('_hash')},
        active_projection_hash=doc['active_projection_hash'], usage=safe_usage(usage_snapshot(conn)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    install_env()
    def local_only(event, values):
        if event == 'socket.connect':
            address = values[1]
            require(isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1') and address[1] in (8111, 5432, 6391), 'isolated_loopback_required')
    sys.addaudithook(local_only)
    accounts = load(PRIVATE / 'accounts.json')
    effective = load(ROOT / 'pids/effective-backend.json')
    require(effective['models_enabled'] is False and effective['mock'] is False, 'zero_model_stack_required')
    source = source_scope(accounts)
    save(OUT / 'source-scope.json', source)
    receipt = load(PRIVATE / 'reference-receipt.json')
    require(all(source[k] == receipt[k] for k in ('parse_run_id', 'projection_id', 'source_pdf_sha256')), 'source_exact_material_changed')
    options = '-c statement_timeout=30000 -c lock_timeout=1000 -c application_name=b2_e4_environment_seed'
    if not args.apply:
        options += ' -c default_transaction_read_only=on'
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row, options=options) as conn:
        identity = conn.execute('SELECT current_database() AS db,current_user AS role').fetchone()
        require(identity == dict(db=DB, role=DB), 'isolated_restricted_seed_database_required')
        if args.apply:
            conn.execute('SELECT file_id FROM files WHERE file_id=%s FOR UPDATE', (FILE_ID,))
            conn.execute('SELECT doc_id FROM kb_documents WHERE doc_id=%s FOR UPDATE', (DOC_ID,))
        before = snapshot(conn, accounts, receipt)
        require(before['parse_hashes'] == source['parse_hashes'], 'source_parse_hashes_changed')
        require(before['projection_hashes'] == source['projection_hashes'], 'source_projection_hashes_changed')
        require(before['active_projection_hash'] == source['active_projection_hash'], 'source_projection_hash_changed')
        require(before['usage']['audit_count'] == before['usage']['run_count'] == 0, 'unrun_fixture_required')
        if args.apply:
            for table, fields in SCOPE_FIELDS.items():
                assignments = sql.SQL(',').join(sql.SQL('{}=%s').format(sql.Identifier(key)) for key in fields)
                id_column = 'file_id' if table == 'files' else 'doc_id'
                cursor = conn.execute(sql.SQL('UPDATE {} SET {} WHERE {}=%s').format(sql.Identifier(table), assignments, sql.Identifier(id_column)),
                    [source['expected_scope'][table][key] for key in fields] + [FILE_ID if table == 'files' else DOC_ID])
                require(cursor.rowcount == 1, 'exactly_one_seed_row_required')
        after = snapshot(conn, accounts, receipt)
        for key in ('non_scope_row_hashes', 'asset_hashes', 'material_hashes', 'document_ir_hash', 'pdf_sha256', 'active_projection_hash', 'parse_hashes', 'projection_hashes'):
            require(before[key] == after[key], 'immutable_seed_material_changed:' + key)
        matched = after['scope'] == source['expected_scope']
        binding_ready = all(r['bindable'] and r['resource_resolver_allowed'] for r in after['roles'].values())
        acl_matches = all(after['roles'][role]['kb_readable'] == allowed for role, allowed in source['expected_readability'].items())
        if args.apply:
            require(matched and binding_ready and acl_matches, 'source_scope_acceptance_failed_rollback')
        result = dict(checked_at=now(), mode='apply' if args.apply else 'read_only', source=source,
            before=before, after=after, source_scope_matched=matched, binding_ready=binding_ready,
            kb_acl_matches_source=acl_matches, material_unchanged=True,
            changed_fields={table: [key for key in fields if before['scope'][table][key] != after['scope'][table][key]] for table, fields in SCOPE_FIELDS.items()})
    # The write transaction has committed before recording a successful seed.
    save(OUT / ('reference-seed-apply.json' if args.apply else 'reference-seed-verify.json'), result)
    if args.apply:
        save(PRIVATE / 'e4-reference-scope-receipt.json', source)
    print(json.dumps(dict(source_scope_matched=matched, binding_ready=binding_ready,
        kb_acl_matches_source=acl_matches, roles=after['roles'], changed_fields=result['changed_fields'],
        material_unchanged=True, usage=after['usage']), ensure_ascii=False))
    if not (matched and binding_ready and acl_matches):
        raise SystemExit(2)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        save(PRIVATE / 'e4-reference-error.json', dict(exception_type=type(exc).__name__,
            code=str(exc) if isinstance(exc, Stop) else 'inspect_private_frames',
            frames=[dict(file=f.filename, line=f.lineno, name=f.name) for f in traceback.extract_tb(exc.__traceback__)]))
        print('E4_REFERENCE_STOP: ' + (str(exc) if isinstance(exc, Stop) else type(exc).__name__))
        raise SystemExit(2)
