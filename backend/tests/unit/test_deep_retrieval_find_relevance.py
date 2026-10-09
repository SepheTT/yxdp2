"""Find selects Query documents before LIMIT without per-fragment relevance cost."""
from dataclasses import replace
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services import document_retrieval_gateway as gateway
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_source_reading_service as reading
from app.services.document_version_scope_service import CanonicalDocumentScope
from backend.tests.unit import test_document_keyword_discovery as fixtures
GATEWAY = fixtures.GATEWAY


class FindRelevanceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.KeywordDiscoveryTests()
        self.fixture.setUp()
        f = self.fixture
        f.contexts = [{**f.base.context, 'source_document_id': f'doc-{i:02}',
                       'parse_run_id': f'parse-{i:02}', 'retrieval_projection_id': f'projection-{i:02}'}
                      for i in range(43)]
        f.current = {c['source_document_id']: CanonicalDocumentScope(
            c['source_document_id'], c['parse_run_id'], c['retrieval_projection_id']) for c in f.contexts}
        self.scope = f.resolve(None, f.auth, gateway.RequestedScope(requested_doc_ids=tuple(f.current)))
        # Mandatory local test DB: connection failures fail, never skip this oracle.
        self.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        self.conn.execute('CREATE TEMP TABLE kb_chunks AS SELECT * FROM public.kb_chunks WITH NO DATA')
        for i in range(25):
            for j in range(12):
                text = 'keyword portable device duration condition' if i == 24 else 'keyword unrelated condition'
                self.conn.execute('INSERT INTO kb_chunks (kb_chunk_id,doc_id,parse_run_id,projection_id,evidence_text,search_text,page_no) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                                  (f'doc-{i:02}-chunk-{j}', f'doc-{i:02}', f'parse-{i:02}', f'projection-{i:02}', text, text, 4 if i == 24 else 1))
        # Unauthorized and wrong-version rows must never join the candidate set.
        for doc, parse, projection in [('foreign', 'parse-foreign', 'projection-foreign'),
                                        ('doc-42', 'old-parse', 'projection-42'),
                                        ('doc-41', 'parse-41', 'old-projection')]:
            self.conn.execute('INSERT INTO kb_chunks (kb_chunk_id,doc_id,parse_run_id,projection_id,evidence_text,search_text) VALUES (%s,%s,%s,%s,%s,%s)',
                              (doc+'-foreign', doc, parse, projection, 'keyword portable device duration condition', 'keyword portable device duration condition'))
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)

    def discover(self, **kw):
        return gateway.discover_canonical_documents_literal(self.conn, resolved_scope=self.scope,
            exact_scopes=self.scope.canonical_scopes, literal_keyword='keyword', limit=8, **kw)

    def test_43_eligible_25_matches_late_id_enters_scan_and_candidate(self):
        # The old ID ordering reproduces the diagnosed exclusion.
        old = self.discover()
        self.assertEqual(25, old[0]['total_document_matches'])
        self.assertNotIn('doc-24', [r['doc_id'] for r in old])
        new = self.discover(preferred_doc_ids=['doc-24'])
        self.assertEqual('doc-24', new[0]['doc_id'])
        f = self.fixture
        def preview(conn, **kw):
            doc = kw['context']['source_document_id']
            return {'status': 'matched', 'matches': [{'_document_context': kw['context'], 'open_ref': doc}],
                    '_scanned_chunk_ids': [doc+'-chunk-0'], 'has_more': True, 'truncated': True}
        with patch(GATEWAY+'resolve_retrieval_scope', return_value=self.scope), patch.object(tool, 'find_bound_units', side_effect=preview):
            found = tool._find_knowledge_base_units(self.conn, invocation=f.base.invocation, contexts=f.contexts,
                authorization_context=f.auth, keyword='keyword', budget=f.budget, binding_id=f.binding,
                supported_source_types={'paragraph'}, ranking_query='portable device duration', preferred_doc_ids=['doc-24'])
        self.assertEqual(43, found['keyword_discovery']['eligible_document_count'])
        self.assertEqual(8, found['keyword_discovery']['inspected_document_count'])
        self.assertIn('doc-24', found['_scanned_document_ids'])
        self.assertIn('doc-24', [m['_document_context']['source_document_id'] for m in found['matches']])

    def test_query_preference_survives_id_permutation(self):
        self.assertEqual('doc-24', self.discover(preferred_doc_ids=['doc-24'])[0]['doc_id'])
        self.conn.execute("UPDATE kb_chunks SET doc_id='doc-42', parse_run_id='parse-42', projection_id='projection-42' WHERE doc_id='doc-24'")
        self.assertEqual('doc-42', self.discover(preferred_doc_ids=['doc-42'])[0]['doc_id'])

    def test_wrong_query_preference_retains_full_scope_and_forward_continuation(self):
        visited, chunks, batches = [], [], []
        for _ in range(4):
            rows = self.discover(preferred_doc_ids=[f'doc-{i:02}' for i in range(8)]+['foreign'],
                                 scanned_doc_ids=visited, exclude_chunk_ids=chunks)
            batch = [r['doc_id'] for r in rows]
            batches.append(batch)
            self.assertTrue(batch)
            # Each batch advances into unvisited documents until all 25 are checked.
            if len(set(visited)) < 25:
                self.assertFalse(set(visited).intersection(batch[:min(8, 25-len(set(visited)))]))
            visited.extend(batch)
            chunks.extend(d+'-chunk-0' for d in batch)
        self.assertEqual('doc-00', batches[0][0])
        self.assertNotIn('doc-24', batches[0])
        self.assertIn('doc-24', batches[3])
        self.assertEqual(25, len(set(visited)))
        self.assertNotIn('foreign', visited)
        self.assertNotIn('doc-41', visited)
        self.assertNotIn('doc-42', visited)
        # Once all documents have had a turn, remaining chunks are still reachable.
        self.assertTrue(self.discover(scanned_doc_ids=visited, exclude_chunk_ids=chunks))

    def test_high_frequency_keyword_does_not_compute_fragment_relevance(self):
        self.conn.execute("""INSERT INTO kb_chunks
            (kb_chunk_id,doc_id,parse_run_id,projection_id,evidence_text,search_text)
            SELECT 'frequent-'||i,'doc-00','parse-00','projection-00',
                   'keyword unrelated condition','keyword unrelated condition'
              FROM generate_series(1,6000) i""")
        with patch.object(gateway, '_literal_relevance_rank', side_effect=AssertionError('document relevance must not run')):
            with patch.object(gateway, 'fetch_all', wraps=gateway.fetch_all) as execute:
                rows = self.discover(preferred_doc_ids=['doc-24'])
        self.assertEqual('doc-24', rows[0]['doc_id'])
        self.assertEqual(25, rows[0]['total_document_matches'])
        statement = execute.call_args.args[1]
        self.assertNotIn('MAX(', statement)
        self.assertNotIn('search_text', statement)

    def test_progress_and_query_preference_survive_intervening_read(self):
        f = self.fixture
        state = {'find_progress': {'keyword': {'scanned_chunk_ids': ['c'], 'scanned_document_ids': ['doc-00'], 'has_more': True}}, 'reading_request_hashes': []}
        next_state = tool._base_continuable_state([{'_host_state': state}], phase='read', budget=f.budget, model_input_bytes=0)
        self.assertEqual(state['find_progress'], next_state['find_progress'])
        query = {'_host_state': {'phase': 'query', 'discovered_document_ids': ['doc-24']}}
        find = {'_host_state': {'phase': 'find', 'discovered_document_ids': ['doc-24', 'doc-00']}}
        self.assertEqual(['doc-24'], tool._find_query_document_ids([query, find, {'_host_state': next_state}]))

    def test_default_literal_order_and_untrusted_scope_unchanged(self):
        self.assertEqual([f'doc-{i:02}' for i in range(8)], [r['doc_id'] for r in self.discover()])
        with self.assertRaisesRegex(ValueError, 'untrusted_resolved_scope'):
            gateway.discover_canonical_documents_literal(self.conn, resolved_scope=replace(self.scope, _seal=None),
                exact_scopes=self.scope.canonical_scopes, literal_keyword='keyword', limit=8, preferred_doc_ids=['foreign'])
