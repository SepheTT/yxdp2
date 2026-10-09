"""Bound expensive lexical scoring and preserve frozen real-query recall."""
import gzip
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.retrieval import pg_fts, pg_qdrant_stack as stack
from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.services.document_retrieval_gateway import _DeadlineBudget, _deadline_connection
from app.services.document_version_scope_service import DocumentVersionScope

FIXTURES = Path(__file__).parents[1] / 'fixtures'

class Capture:
    def __init__(self, conn):
        self.conn = conn
    def cursor(self): return self
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def execute(self, sql, params):
        self.sql, self.params = sql, params
        self.cur = self.conn.execute(sql, params)
    def fetchall(self): return self.cur.fetchall()

class LargeScopeRecallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row)
        try:
            cls.conn.execute('CREATE TEMP TABLE generic_lexical (LIKE retrieval_chunks INCLUDING ALL)')
            with gzip.open(FIXTURES / 'lexical_generic_corpus.json.gz', 'rt') as f:
                rows = json.load(f)
            cls.triples = [(f'd{i:03}', f'r{i:03}', f'p{i:03}') for i in range(300)]
            with cls.conn.cursor().copy('COPY generic_lexical (chunk_id,doc_id,run_id,projection_id,doc_title,chunk_text,evidence_text,search_text,chunk_tsv,source_scope,is_searchable,lifecycle_status,updated_at) FROM STDIN') as copy:
                for i in range(300):
                    for j in range(220):
                        r = rows[(i % 49) * 48 + j % 48]
                        copy.write_row((f'd{i:03}-c{j:03}', f'd{i:03}', f'r{i:03}', f'p{i:03}', r['doc_title'],r['chunk_text'],r['evidence_text'],r['search_text'],r['vector'],'kb',True,'active','2026-10-09'))
            cls.conn.execute('ANALYZE generic_lexical')
            queries = json.loads((FIXTURES / 'lexical_generic_queries.json').read_text())
            cls.queries, cls.bigrams = queries['literal_facets'], queries['original_bigrams']
        except BaseException:
            cls.conn.close()
            raise
    @classmethod
    def tearDownClass(cls): cls.conn.close()
    def search(self, query, **kwargs):
        capture = Capture(self.conn)
        with patch.object(pg_fts, '_table_name', return_value='generic_lexical'):
            hits = pg_fts.search_retrieval_chunks_fts(query, source_scope='kb', doc_projection_triples=self.triples, conn=capture, limit=180, require_searchable=True, prioritize_query_terms=kwargs.pop("facets", True), query_facet_ranking=kwargs.pop("ranking", True), **kwargs)
        return hits, capture
    def test_twelve_real_queries_preserve_before_top12_ids_and_order(self):
        for case in self.queries:
            with self.subTest(query=case['query']):
                hits, _ = self.search(case['query'])
                self.assertEqual([h['chunk_id'] for h in hits[:12]],case['ids'][:12])
                self.assertTrue(all((h['doc_id'],h['run_id'],h['projection_id']) in self.triples for h in hits))
    def test_batched_provider_preserves_before_top12(self):
        scope = SimpleNamespace(canonical_triples=tuple(self.triples), canonical_pairs=(),
                                lifecycle_scopes=(), legacy_doc_ids=(), is_empty=lambda:False)
        with patch.object(pg_fts, '_table_name', return_value='generic_lexical'):
            for case in self.queries:
                with self.subTest(query=case['query']):
                    started = time.monotonic()
                    hits = stack._grouped_lexical_candidates(case['query'], scope=scope,
                        candidate_limit=180, require_searchable=True, prioritize_query_terms=True,
                        query_facet_ranking=True, query_facet_doc_ids=[], conn=self.conn,
                        deadline_monotonic=None)
                    self.assertEqual([h['chunk_id'] for h in hits[:12]], case['grouped_ids'][:12])
                    self.assertLess(time.monotonic()-started, 4.0)
    def test_original_bigrams_preserve_drug_and_clause_hits_from_before_top12(self):
        scope = SimpleNamespace(canonical_triples=tuple(self.triples), canonical_pairs=(),
                                lifecycle_scopes=(), legacy_doc_ids=(), is_empty=lambda:False)
        with patch.object(pg_fts, '_table_name', return_value='generic_lexical'):
            for case in self.bigrams:
                with self.subTest(query=case['query']):
                    hits,_=self.search(case['query'],facets=False,ranking=False)
                    self.assertTrue(set(case['protected_ids']).issubset(h['chunk_id'] for h in hits))
                    hits=stack._grouped_lexical_candidates(case['query'],scope=scope,
                        candidate_limit=180, require_searchable=True, prioritize_query_terms=False,
                        query_facet_ranking=False, query_facet_doc_ids=[], conn=self.conn,
                        deadline_monotonic=None)
                    self.assertTrue(set(case['protected_grouped_ids']).issubset(h['chunk_id'] for h in hits))
    def test_title_document_frequency_removes_generic_admission_terms_only(self):
        _,capture=self.search(self.queries[0]['query'])
        ctes=capture.sql.rsplit('SELECT result.chunk_id',1)[0]
        row=self.conn.execute(ctes+"SELECT title_patterns, admission_query::text AS admission_query, (SELECT COUNT(*) FROM scope_titles) AS docs FROM admission_input",capture.params).fetchone()
        self.assertEqual(row['docs'],300)
        self.assertNotIn('%说明%',row['title_patterns'])
        self.assertNotIn('%明书%',row['title_patterns'])
        self.assertNotIn("'说明':*",row['admission_query'])
        self.assertNotIn("'明书':*",row['admission_query'])
        # Scoring still receives the complete original query, including those
        # words; this is admission control rather than a new scoring/stoplist.
        self.assertIn('明书',capture.params[0])
    def test_300_document_performance_and_bounded_scoring_without_disk_sort(self):
        query = self.queries[0]['query']
        self.search(query)  # Warm dictionary/corpus; cold time is separately reported.
        started = time.monotonic()
        hits, capture = self.search(query)
        self.assertLess(time.monotonic()-started, 2.5)
        self.assertEqual(len(hits),180)
        plan = self.conn.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+capture.sql,capture.params).fetchone()['QUERY PLAN'][0]['Plan']
        nodes=[]
        def walk(n):
            nodes.append(n)
            for child in n.get('Plans',[]): walk(child)
        walk(plan)
        for name in ('CTE scored','CTE bounds','CTE evaluated'):
            n=next(n for n in nodes if n.get('Subplan Name')==name)
            self.assertLessEqual(n['Actual Rows'],4320)
        self.assertFalse(any(n.get('Sort Method','').startswith('external') for n in nodes))
    def test_large_toast_vectors_return_bounded_candidates_within_4_seconds(self):
        # Same lexemes, titles and real text; repeat indexed positions to expose
        # the middle-machine repeated-detoast rank-term bottleneck.
        self.conn.execute('CREATE TEMP TABLE toast_perf (LIKE generic_lexical INCLUDING ALL)')
        try:
            self.conn.execute('INSERT INTO toast_perf SELECT * FROM generic_lexical')
            self.conn.execute('UPDATE toast_perf SET chunk_tsv=chunk_tsv || chunk_tsv || chunk_tsv || chunk_tsv || chunk_tsv')
            self.conn.execute('ANALYZE toast_perf')
            query=self.queries[0]['query']
            with patch.object(pg_fts,'_table_name',return_value='toast_perf'):
                # Warm pages, not the query result; every call executes real SQL.
                pg_fts.search_retrieval_chunks_fts(query,source_scope='kb',doc_projection_triples=self.triples,
                    conn=self.conn,limit=180,require_searchable=True)
                started=time.monotonic()
                hits=pg_fts.search_retrieval_chunks_fts(query,source_scope='kb',doc_projection_triples=self.triples,
                    conn=self.conn,limit=180,require_searchable=True)
                self.assertLess(time.monotonic()-started,4.0)
                self.assertEqual(len(hits),180)
        finally:
            self.conn.execute('DROP TABLE toast_perf')
    def test_wrong_version_inactive_hidden_and_helper_rows_never_admitted(self):
        self.conn.execute("INSERT INTO generic_lexical(chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,chunk_tsv,lifecycle_status,is_searchable,retrieval_tier) VALUES ('denied','kb','d000','wrong','p000','地高辛说明书','地高辛 心动过缓',to_tsvector('simple','地高辛 心动过缓'),'active',true,'canonical')")
        try:
            for assignment in ("run_id='wrong'", "run_id='r000', lifecycle_status='inactive'", "lifecycle_status='active', is_searchable=false", "is_searchable=true, retrieval_tier='semantic_search_unit'"):
                self.conn.execute('UPDATE generic_lexical SET '+assignment+" WHERE chunk_id='denied'")
                hits,_=self.search(self.queries[0]['query'])
                self.assertNotIn('denied',[h['chunk_id'] for h in hits])
        finally: self.conn.execute("DELETE FROM generic_lexical WHERE chunk_id='denied'")

class LexicalFailureTests(unittest.TestCase):
    def test_expired_deadline_is_explicit(self):
        with self.assertRaises(RetrievalDeadlineExceeded) as raised:
            pg_fts.search_retrieval_chunks_fts('地高辛',source_scope='kb',doc_ids=['d'],deadline_monotonic=time.monotonic()-1)
        self.assertEqual(raised.exception.stage,'lexical_sql')
    def test_sql_exception_is_not_silently_empty(self):
        conn=SimpleNamespace(cursor=lambda: (_ for _ in ()).throw(ValueError('SQL failed')))
        with self.assertLogs(pg_fts.logger, level='ERROR'), self.assertRaises(ValueError):
            pg_fts.search_retrieval_chunks_fts('地高辛',source_scope='kb',doc_ids=['d'],conn=conn)
    def test_later_batch_timeout_retains_completed_candidates_with_stage(self):
        from tests.support.document_source_qualification import mock_current_sources
        mock_current_sources(self)
        scope=DocumentVersionScope(canonical_pairs=(('unprojected','r'),))
        hit={'chunk_id':'c','doc_id':'d0','_lexical_score':0.5,'updated_at':'2026-10-09'}
        trace={}
        with patch.object(stack,'search_retrieval_chunks_fts',side_effect=[[hit],RetrievalDeadlineExceeded('lexical_sql')]),patch.object(stack,'_merge_hybrid_hits',side_effect=lambda lexical,semantic,**kwargs: lexical),patch.object(stack,'enrich_kb_search_hits',side_effect=lambda conn,hits,**kwargs: hits):
            result=stack.search_kb_hybrid(query='地高辛',doc_ids=['d0'],doc_run_pairs=list(scope.canonical_pairs),doc_projection_triples=[('d0','r','p')],semantic_enabled=False,retrieval_trace=trace)
        self.assertEqual(result,[hit])
        self.assertTrue(trace['lexical_deadline_exceeded'])
        self.assertEqual(trace['lexical_failure_stage'],'lexical_sql')
        self.assertFalse(trace['semantic_attempted'])
    def test_parallel_later_batch_retains_partial_lexical_hits(self):
        from tests.support.document_source_qualification import mock_current_sources
        mock_current_sources(self)
        triples=[('d0', 'r', 'p')]
        hit={'chunk_id':'c', 'doc_id':'d0', '_lexical_score':0.5, 'updated_at':'2026-10-09'}
        trace={}
        with patch.object(stack, 'search_retrieval_chunks_fts', side_effect=[[hit], RetrievalDeadlineExceeded('lexical_sql')]), patch.object(stack, '_merge_hybrid_hits', side_effect=lambda lexical,semantic,**kwargs:lexical), patch.object(stack, 'enrich_kb_search_hits', side_effect=lambda conn,hits,**kwargs:hits):
            result=stack.search_kb_hybrid(query='地高辛', doc_ids=['d0'], doc_projection_triples=triples,
                doc_run_pairs=[('unprojected','r')], semantic_enabled=False, parallel_retrieval=True, query_vector_is_authoritative=True,
                deadline_monotonic=time.monotonic()+4, retrieval_trace=trace)
        self.assertEqual(result,[hit])
        self.assertTrue(trace['lexical_deadline_exceeded'])
        self.assertEqual(trace['lexical_failure_stage'],'lexical_sql')
    def test_serial_sql_failure_returns_explicit_stage(self):
        from tests.support.document_source_qualification import mock_current_sources
        mock_current_sources(self)
        trace={}
        with patch.object(stack,'search_retrieval_chunks_fts',side_effect=ValueError('SQL failed')):
            result=stack.search_kb_hybrid(query='地高辛',doc_ids=['d'],doc_projection_triples=[('d','r','p')],
                semantic_enabled=False,retrieval_trace=trace)
        self.assertEqual(result,[])
        self.assertEqual(trace['lexical_error'],'ValueError')
        self.assertEqual(trace['lexical_failure_stage'],'lexical_sql')
    def test_real_statement_cancel_has_explicit_stage_and_restores_connection(self):
        with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row) as conn:
            class Slow(Capture):
                def execute(self,sql,params): self.conn.execute('SELECT pg_sleep(0.3)')
            guard=_deadline_connection(conn,_DeadlineBudget(time.monotonic()+0.04,stage='lexical_sql'))
            with self.assertRaises(RetrievalDeadlineExceeded) as raised:
                pg_fts.search_retrieval_chunks_fts('地高辛',source_scope='kb',doc_ids=['d'],conn=Slow(guard))
            self.assertEqual(raised.exception.stage,'lexical_sql')
            self.assertEqual(conn.execute('SELECT 1 AS n').fetchone()['n'],1)
