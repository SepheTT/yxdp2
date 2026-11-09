#!/usr/bin/env python3
"""Copy one exact approved PPI document version/IR; no ingest or model call."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import traceback

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from common import PRIVATE, ROOT, config, digest, install_env, save, source_conn

DOC_ID = 'd11fb7ad-f11f-446b-a295-f939817dfc5d'
TABLES = ['files', 'documents', 'document_parse_runs', 'kb_documents',
          'document_parse_pages', 'document_content_units', 'document_structure_annotations',
          'document_structure_nodes', 'document_blocks', 'document_tables',
          'document_table_cells', 'document_figures', 'document_figure_nodes',
          'document_figure_edges', 'document_coverage_units', 'document_projection_assets',
          'document_retrieval_projections', 'kb_chunks', 'retrieval_chunks']


def main():
    member = json.loads((PRIVATE / 'accounts.json').read_text())['member']['user_id']
    rows = {}
    with source_conn() as source:
        source.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        assert source.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        doc = source.execute('SELECT * FROM kb_documents WHERE doc_id=%s', (DOC_ID,)).fetchone()
        assert doc and doc['index_status'] == 'success'
        parse_id = doc['active_parse_run_id']
        projection_id = doc['active_retrieval_projection_id']
        projection = source.execute('SELECT * FROM document_retrieval_projections WHERE projection_id=%s', (projection_id,)).fetchone()
        assert projection and projection['status'] == 'active'
        file = source.execute('SELECT * FROM files WHERE file_id=%s', (doc['source_file_id'],)).fetchone()
        old_root = Path(file['stored_path']).parent.parent
        assert old_root.name.startswith('storage') and old_root != ROOT / 'storage'
        for table in TABLES:
            columns = {r['column_name'] for r in source.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s', ('public', table))}
            if table == 'files':
                where, params = 'file_id=%s', (file['file_id'],)
            elif table == 'documents':
                where, params = 'document_id=%s', (DOC_ID,)
            elif table == 'kb_documents':
                where, params = 'doc_id=%s', (DOC_ID,)
            elif table == 'document_structure_annotations':
                where, params = 'annotation_id=%s', (projection['structure_annotation_id'],)
            elif table == 'document_structure_nodes':
                where, params = 'annotation_id=%s', (projection['structure_annotation_id'],)
            elif table == 'document_retrieval_projections':
                where, params = 'projection_id=%s', (projection_id,)
            elif table in ('kb_chunks', 'retrieval_chunks'):
                where, params = 'doc_id=%s AND projection_id=%s', (DOC_ID, projection_id)
            elif 'parse_run_id' in columns:
                where, params = 'parse_run_id=%s', (parse_id,)
            else:
                raise RuntimeError('Unsupported reference table shape: ' + table)
            rows[table] = [dict(r) for r in source.execute(sql.SQL('SELECT * FROM {} WHERE ' + where).format(sql.Identifier(table)), params).fetchall()]
        source.rollback()
    save(PRIVATE / 'reference-source-rows.json', rows)
    copied = {}

    def copy_path(raw):
        original = Path(raw)
        assert original.is_absolute() and original.is_relative_to(old_root)
        relative = original.relative_to(old_root)
        target = ROOT / 'storage' / relative
        if original.is_dir():
            for child in original.rglob('*'):
                assert not child.is_symlink(), 'Refuse linked reference assets'
                if child.is_file():
                    copy_path(str(child))
        else:
            assert original.is_file() and not original.is_symlink(), 'Missing exact reference dependency'
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(original, target)
            assert digest(original.read_bytes()) == digest(target.read_bytes())
            copied[str(relative)] = {'sha256': digest(target.read_bytes()), 'bytes': target.stat().st_size}
        return str(target)

    def rewrite(value):
        if isinstance(value, dict):
            return {k: rewrite(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rewrite(v) for v in value]
        if isinstance(value, str):
            if value.startswith(str(old_root) + '/') and Path(value).exists():
                return copy_path(value)
            # JSON-valued text columns can contain nested pinned artifact paths.
            if value.startswith(('{', '[')):
                try:
                    return json.dumps(rewrite(json.loads(value)), ensure_ascii=False)
                except json.JSONDecodeError:
                    pass
            return value.replace(str(old_root) + '/', str(ROOT / 'storage') + '/')
        return value

    rewritten = {table: [rewrite(row) for row in records] for table, records in rows.items()}
    # Historical ingestion jobs are not runtime material and may reference many
    # older versions. Keep their source provenance in the private export, while
    # leaving job pointers empty in this minimal material-only copy.
    for row in rewritten['document_parse_runs']:
        row['origin_ingest_request_id'] = None
    # The private copy belongs to the acceptance member. Preserve document,
    # parse/projection identities and hashes; do not copy any business skill.
    for table in ('files', 'kb_documents'):
        for row in rewritten[table]:
            row.update(owner_user_id=member, visibility_scope='user', department_id=None)
            if table == 'files':
                row.update(uploaded_by=member, folder_id=None, storage_status='available')
            else:
                row.update(kb_tier='personal', graph_status='pending', graph_built_at=None, graph_entity_count=0)
                # Publish the existing active pointer only after its exact
                # annotation/projection dependencies satisfy the normal guard.
                row['active_retrieval_projection_id'] = None
                row['current_ingest_request_id'] = None
                row['active_job_id'] = None
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row) as dest:
        assert dest.execute('SELECT current_database() AS db').fetchone()['db'] == 'yxdp2_b2_accept'
        for table in TABLES:
            types = {r['column_name']: r['data_type'] for r in dest.execute('SELECT column_name,data_type FROM information_schema.columns WHERE table_schema=%s AND table_name=%s', ('public', table))}
            for row in rewritten[table]:
                row = {k: v for k, v in row.items() if k in types}
                keys = list(row)
                values = [Jsonb(v) if types[k] in ('jsonb', 'json') and not isinstance(v, str) and v is not None else v for k, v in row.items()]
                try:
                    dest.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING').format(sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, keys)), sql.SQL(',').join(sql.Placeholder() for _ in keys)), values)
                except psycopg.Error as exc:
                    save(PRIVATE / 'reference-insert-error.json', {'table': table, 'constraint': exc.diag.constraint_name, 'sqlstate': exc.sqlstate})
                    raise
        dest.execute('UPDATE kb_documents SET active_retrieval_projection_id=%s WHERE doc_id=%s', (projection_id, DOC_ID))
    install_env()
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.library_access_service import resolve_readable_doc_ids
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row) as dest:
        ir = load_document_ir(dest, parse_id)
        assert ir['document_ir']['ir_hash'] == rows['document_parse_runs'][0]['document_ir_hash']
        assert resolve_readable_doc_ids(dest, user_id=member, is_admin=False, requested_doc_ids=[DOC_ID]) == [DOC_ID]
    receipt = {'doc_id': DOC_ID, 'parse_run_id': parse_id, 'projection_id': projection_id, 'document_ir_hash': ir['document_ir']['ir_hash'], 'source_pdf_sha256': file['file_sha256'], 'files': copied, 'counts': {k: len(v) for k, v in rows.items()}, 'member_acl': True, 'qdrant_used': False, 'vector_search_verified': False}
    save(PRIVATE / 'reference-receipt.json', receipt)
    print(json.dumps({k: receipt[k] for k in ('doc_id', 'parse_run_id', 'counts', 'member_acl', 'qdrant_used')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        save(PRIVATE / 'reference-error.json', {'exception_type': type(exc).__name__, 'frames': [{'file': f.filename, 'line': f.lineno, 'name': f.name} for f in traceback.extract_tb(exc.__traceback__)]})
        print('FAILED: ' + type(exc).__name__ + '; inspect private reference-error.json')
        raise SystemExit(1)
