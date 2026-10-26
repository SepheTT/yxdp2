#!/usr/bin/env python3
"""Repair retained KB searchability flags; no row/file/vector deletion.

Container: PYTHONPATH=/app python scripts/ops/repair_deleted_file_documents.py --scan
Visibility reports the current lifecycle/ACL ceiling for each KB document,
not an actual model query. A false ceiling excludes every actor/run. Vector
contents are not probed: stale vectors cannot bypass the same gateway ceiling.
"""
import argparse
import json

from app.core.database import fetch_all, get_conn
from app.retrieval.pg_fts import get_retrieval_chunks_table
from app.services.library_access_service import resolve_readable_doc_ids
from app.services.library_file_service import mark_deleted_file_documents_unsearchable


def scan(conn):
    table = get_retrieval_chunks_table()
    rows = fetch_all(conn, f"""SELECT d.doc_id,d.source_file_id,d.doc_type,
        d.is_searchable,d.index_status,f.lifecycle_status,
        (SELECT COUNT(*) FROM {table} c WHERE c.doc_id=d.doc_id
            AND c.source_scope='kb') AS retrieval_chunk_count,
        (SELECT COUNT(*) FROM {table} c WHERE c.doc_id=d.doc_id
            AND c.source_scope='kb' AND c.is_searchable IS TRUE
            AND c.lifecycle_status='active') AS active_retrieval_chunk_count
        FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
        WHERE f.lifecycle_status='deleted' AND d.is_searchable IS TRUE
        ORDER BY d.source_file_id,d.doc_id""")
    readable = set(resolve_readable_doc_ids(conn, user_id='', is_admin=True,
        requested_doc_ids=[r['doc_id'] for r in rows]))
    for row in rows:
        # Both gateway channels and both catalogue channels reuse this resolver.
        # All scan candidates are deleted; even the admin ceiling must be false.
        visible = row['doc_id'] in readable
        row['channel_visibility'] = dict(source_qa=visible, search_skill_kb=visible,
            label_catalog_inventory=visible, catalog_completeness=visible,
            label_directory_statistics=visible)
        row['qdrant'] = 'not_probed; gateway_excludes_deleted_file'
    return rows


def repair(conn, rows):
    changed = []
    for file_id in sorted({row['source_file_id'] for row in rows}):
        changed.extend(mark_deleted_file_documents_unsearchable(conn, file_id=file_id))
    return sorted(changed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--scan', action='store_true', help='read-only inventory')
    mode.add_argument('--execute', action='store_true', help='mark documents unsearchable')
    args = parser.parse_args(argv)
    with get_conn() as conn:
        if args.scan:
            conn.execute('SET TRANSACTION READ ONLY')
        before = scan(conn)
        changed = repair(conn, before) if args.execute else []
        after = scan(conn) if args.execute else before
        if args.execute:
            conn.commit()
        print(json.dumps(dict(mode='execute' if args.execute else 'scan',
            before_count=len(before), after_count=len(after), changed_count=len(changed),
            changed_doc_ids=changed, records=before), ensure_ascii=False))


if __name__ == '__main__':
    main()
