"""Batch acceptance preserves single-file contexts with bounded SQL work."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import library_document_chat_service as service
from app.services import agent_controlled_excerpt_contract_service as contracts
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit.test_library_document_chat_service import _ready_row


class SourceConnection:
    """SQL-boundary fixture: run the real ACL, source, count and limit helpers."""

    def __init__(self, count=12):
        self.calls = []
        self.rows = []
        for i in range(count):
            self.rows.append({**_ready_row(), 'file_id': f'f{i}', 'doc_id': f'd{i}',
                'active_parse_run_id': f'p{i}', 'active_retrieval_projection_id': f'r{i}',
                'parse_source_file_id': f'f{i}', 'original_name': f'资料{i}.pdf'})
        self.unreadable = set()
        self.no_chunks = set()
        self.incomplete = set()
        self.missing = set()
        self.limited = set()

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        if 'SELECT department FROM users' in sql:
            rows = [{'department': 'dept'}]
        elif 'SELECT d.doc_id FROM kb_documents' in sql:
            rows = [{'doc_id': r['doc_id']} for r in self.rows
                    if r['doc_id'] not in self.unreadable and r['is_searchable'] and 'ocr_quality_rejected' not in sql]
        elif "ocr_quality_json->>'outcome'='partial'" in sql:
            rows = []
        elif 'SELECT f.file_id FROM files f' in sql:
            ids = params[0] if isinstance(params[0], list) else [params[0]]
            rows = [{'file_id': r['file_id']} for r in self.rows
                    if r['file_id'] in ids and r['file_id'] not in self.missing]
        elif 'JOIN kb_documents d ON' in sql:
            rows = [deepcopy(r) for r in self.rows if r['file_id'] in params[0]
                    and r['file_id'] not in self.missing | self.incomplete]
        elif 'GROUP BY doc_id,run_id,projection_id' in sql:
            rows = [{'doc_id': r['doc_id'], 'run_id': r['active_parse_run_id'],
                     'projection_id': r['active_retrieval_projection_id'], 'chunk_count': 3}
                    for r in self.rows if r['doc_id'] in params[0] and r['doc_id'] not in self.no_chunks]
        elif 'FROM document_tables' in sql:
            rows = [{'parse_run_id': p, 'matrix_status': 'untrusted', 'table_count': 1}
                    for p in params[0] if p in self.limited]
        elif any(f'FROM {table}' in sql for table in (
                'document_figures', 'document_blocks', 'document_figure_structure_reviews')):
            rows = []
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchall=lambda: rows, fetchone=lambda: rows[0] if rows else None)


def individually(conn, *, file_ids, user_id, is_admin, **_kwargs):
    result = {}
    for file_id in file_ids:
        try:
            result[file_id] = service.resolve_library_document_chat_context(
                conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
        except ValueError:
            continue
    return result


class LibraryDocumentChatBatchTests(unittest.TestCase):
    def test_batch_equals_single_contexts_for_mixed_members_and_preserves_order(self):
        conn = SourceConnection()
        conn.unreadable = {'d1'}
        conn.rows[2]['is_searchable'] = False
        conn.limited = {'p3'}
        conn.no_chunks = {'d4'}
        conn.rows[5]['parse_status'] = 'partial'
        conn.rows[6]['parse_source_file_sha256'] = 'stale'
        conn.rows[7]['availability_state'] = 'processing'
        conn.incomplete = {'f8'}
        conn.missing = {'f9'}
        conn.rows[10]['original_name'] = ''  # doc_title fallback
        files = ['f11', 'f3', *[f'f{i}' for i in range(12)], 'absent']
        kwargs = dict(file_ids=files, user_id='reader', is_admin=False)
        with patch.object(service, 'get_retrieval_chunks_table', return_value='retrieval_chunks'):
            expected = individually(conn, **kwargs)
            actual = service.resolve_library_document_chat_contexts(conn, **kwargs)
        self.assertEqual(expected, actual)
        self.assertEqual(['f11', 'f3', 'f0', 'f10'], list(actual))
        self.assertEqual(['table_structure_untrusted'], actual['f3']['source_limitations'])
        self.assertEqual('Old title', actual['f10']['document_title'])
        self.assertEqual(canonical_sha256(expected), canonical_sha256(actual))

    def test_sql_count_is_constant_and_acl_is_once(self):
        for count in (5, 50):
            with self.subTest(count=count):
                conn = SourceConnection(count)
                kwargs = dict(file_ids=[r['file_id'] for r in conn.rows], user_id='reader', is_admin=False)
                with patch.object(service, 'get_retrieval_chunks_table', return_value='retrieval_chunks'), \
                        patch.object(service, 'resolve_readable_doc_ids', wraps=service.resolve_readable_doc_ids) as acl:
                    actual = service.resolve_library_document_chat_contexts(conn, **kwargs)
                    acl.assert_called_once()
                    self.assertEqual(count, len(actual))
                    self.assertEqual(9, len(conn.calls))
                    self.assertIn('FOR SHARE OF f', conn.calls[0][0])
                    self.assertIn('FOR SHARE OF f,d,p,rp', conn.calls[1][0])
                    self.assertIn('ANY(%s)', conn.calls[0][0])
                    conn.calls.clear()
                    self.assertEqual(actual, individually(conn, **kwargs))
                    self.assertEqual(9 * count, len(conn.calls))

    def test_builder_matches_legacy_loop_including_document_and_contract_hashes(self):
        conn = SourceConnection(5)
        conn.unreadable = {'d1'}
        conn.no_chunks = {'d2'}
        conn.limited = {'p3'}
        settings = SimpleNamespace(document_source_quote_retrieval_strategy='lexical_only',
                                   document_source_quote_semantic_external_authorized=False)
        def fetch(_conn, sql, params):
            if 'FROM kb_documents' in sql:
                return [{'doc_id': r['doc_id'], 'file_id': r['file_id']} for r in conn.rows
                        if r['doc_id'] in params[0]]
            return []
        kwargs = dict(chat_session_id='s', actor_user_id='reader', is_admin=False,
                      kb_scope={'doc_ids': [r['doc_id'] for r in conn.rows]}, user_request='比较这些资料')
        with patch.object(contracts, 'composable_qfo_runtime_available', return_value=True), \
                patch.object(contracts, 'get_settings', return_value=settings), \
                patch.object(contracts, 'fetch_all', side_effect=fetch), \
                patch('app.services.agent_composable_delivery_service.label_title_aliases', return_value=({}, set())), \
                patch.object(service, 'get_retrieval_chunks_table', return_value='retrieval_chunks'), \
                patch('app.services.library_access_service.resolve_readable_doc_ids', wraps=service.resolve_readable_doc_ids) as acl:
            actual = contracts.build_composable_qfo_contract(conn, **kwargs)
            acl.assert_called_once()
            with patch.object(contracts, 'resolve_library_document_chat_contexts', side_effect=individually):
                expected = contracts.build_composable_qfo_contract(conn, **kwargs)
        self.assertEqual(expected, actual)
        self.assertEqual(canonical_sha256(expected), canonical_sha256(actual))
        self.assertEqual(['d0', 'd3', 'd4'],
                         [d['source_document_id'] for d in actual['document_context']['documents']])

    def test_empty_and_unavailable_members_do_not_fail_the_batch(self):
        conn = SourceConnection(1)
        conn.incomplete = {'f0'}
        self.assertEqual({}, service.resolve_library_document_chat_contexts(
            conn, file_ids=[], user_id='reader', is_admin=False))
        self.assertEqual([], conn.calls)
        self.assertEqual({}, service.resolve_library_document_chat_contexts(
            conn, file_ids=['f0', 'absent'], user_id='reader', is_admin=False))
        self.assertEqual(2, len(conn.calls))
