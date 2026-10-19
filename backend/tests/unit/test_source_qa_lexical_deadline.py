from tests.support.document_source_qualification import mock_current_sources
"""Offline regression: local test PostgreSQL only; no model/provider calls."""
import time
from dataclasses import replace
import unittest
from app.services.source_qa_contract import DEADLINE_SECONDS
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.retrieval import pg_fts, pg_qdrant_stack as stack, vector_qdrant as vector
from app.services import document_retrieval_gateway as gateway

class DeadlineCompositionTests(unittest.TestCase):
    def connect(self, **kwargs):
        conn = psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, **kwargs)
        self.addCleanup(conn.close)
        return conn

    def test_native_connection_uses_requested_budget(self):
        conn = self.connect()
        budget = gateway._DeadlineBudget(time.monotonic() + 8)
        wrapped = gateway._deadline_connection(conn, budget)
        self.assertIs(wrapped._conn, conn)
        self.assertIs(wrapped._budget, budget)

    def check_composition(self, outer_seconds, inner_seconds):
        conn = self.connect()
        now = time.monotonic()
        outer_budget = gateway._DeadlineBudget(now + outer_seconds)
        inner_budget = gateway._DeadlineBudget(now + inner_seconds)
        outer = gateway._deadline_connection(conn, outer_budget)
        inner = gateway._deadline_connection(outer, inner_budget)
        self.assertIsNot(inner, outer)
        self.assertIs(inner._conn, conn)
        self.assertIs(inner._budget, inner_budget)
        self.assertEqual(inner_budget.deadline_monotonic, now + min(outer_seconds, inner_seconds))
        self.assertEqual(outer_budget.deadline_monotonic, now + outer_seconds)
        self.assertEqual(inner.execute('SELECT 1 AS n').fetchone()['n'], 1)
        self.assertEqual(outer.execute('SELECT 2 AS n').fetchone()['n'], 2)

    def test_total_to_8(self): self.check_composition(DEADLINE_SECONDS, 8)
    def test_8_to_total(self): self.check_composition(8, DEADLINE_SECONDS)
    def test_equal_deadlines(self): self.check_composition(8, 8)

    def test_cancelled_outer_is_not_revived(self):
        conn = self.connect()
        outer_budget = gateway._DeadlineBudget(time.monotonic()+DEADLINE_SECONDS, cancelled_stage='outer_read')
        outer = gateway._deadline_connection(conn, outer_budget)
        inner = gateway._deadline_connection(outer, gateway._DeadlineBudget(time.monotonic()+8))
        with self.assertRaises(gateway._RetrievalDeadlineExceeded) as caught:
            inner.execute('SELECT 1')
        self.assertEqual(caught.exception.stage, 'outer_read')

    def test_expired_outer_remains_expired(self):
        self.check_expired(-1, DEADLINE_SECONDS)

    def test_expired_inner_does_not_expire_outer(self):
        self.check_expired(DEADLINE_SECONDS, -1)

    def check_expired(self, outer_seconds, inner_seconds):
        conn = self.connect()
        outer = gateway._deadline_connection(conn, gateway._DeadlineBudget(time.monotonic()+outer_seconds))
        inner = gateway._deadline_connection(outer, gateway._DeadlineBudget(time.monotonic()+inner_seconds))
        with self.assertRaises(gateway._RetrievalDeadlineExceeded): inner.execute('SELECT 1')
        self.assertEqual(conn.execute('SELECT 1 AS n').fetchone()['n'], 1)
        if outer_seconds > 0: self.assertEqual(outer.execute('SELECT 1 AS n').fetchone()['n'], 1)

    def check_cancel_restore(self, autocommit=False):
        conn = self.connect(autocommit=autocommit)
        conn.execute("SET statement_timeout='1200ms'")
        outer = gateway._deadline_connection(conn, gateway._DeadlineBudget(time.monotonic()+DEADLINE_SECONDS))
        inner_budget = gateway._DeadlineBudget(time.monotonic()+0.12)
        inner = gateway._deadline_connection(outer, inner_budget)
        with self.assertRaises(gateway._RetrievalDeadlineExceeded) as caught:
            with inner_budget.in_stage('lexical_sql'):
                with inner.cursor() as cur: cur.execute('SELECT pg_sleep(1)')
        self.assertEqual(caught.exception.stage, 'lexical_sql')
        self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()['statement_timeout'], '1200ms')
        self.assertEqual(outer.execute('SELECT 1 AS n').fetchone()['n'], 1)
        self.assertIsNone(outer._budget.cancelled_stage)

    def test_cancel_restores_and_outer_can_read(self): self.check_cancel_restore()
    def test_autocommit_cancel_restores_and_outer_can_read(self): self.check_cancel_restore(True)

    def test_existing_shorter_statement_timeout_is_preserved(self):
        conn = self.connect()
        conn.execute("SET LOCAL statement_timeout='40ms'")
        budget = gateway._DeadlineBudget(time.monotonic()+8, stage='lexical_sql')
        wrapped = gateway._deadline_connection(conn, budget)
        with self.assertRaises(gateway._RetrievalDeadlineExceeded): wrapped.execute('SELECT pg_sleep(0.5)')
        self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()['statement_timeout'], '40ms')
        self.assertEqual(conn.execute('SELECT 1 AS n').fetchone()['n'], 1)

    def test_success_restores_and_savepoint_names_differ(self):
        conn = self.connect()
        conn.execute("SAVEPOINT document_retrieval_deadline_1")
        conn.execute("SET LOCAL statement_timeout='900ms'")
        a = gateway._deadline_connection(conn, gateway._DeadlineBudget(time.monotonic()+8))
        b = gateway._deadline_connection(a, gateway._DeadlineBudget(time.monotonic()+4))
        a.execute('SELECT 1'); b.execute('SELECT 2')
        self.assertEqual(conn.execute('SHOW statement_timeout').fetchone()['statement_timeout'], '900ms')
        conn.execute('ROLLBACK TO SAVEPOINT document_retrieval_deadline_1')

class RetrievalTelemetryTests(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def test_skipped_semantic_is_not_qdrant_timeout(self):
        tags = gateway._deadline_limitations('lexical_sql', {'semantic_attempted':False})
        self.assertIn('semantic_not_attempted_deadline', tags)
        self.assertNotIn('semantic_timeout_degraded', tags)
        self.assertNotIn('qdrant_timeout_degraded', tags)

    def test_qdrant_timeout_is_distinct(self):
        tags = gateway._deadline_limitations('provider_retrieval', {'semantic_attempted':True,'qdrant_timed_out':True})
        self.assertIn('qdrant_timeout_degraded', tags)
        self.assertNotIn('semantic_not_attempted_deadline', tags)

    def test_hydration_timeout_does_not_blame_semantic(self):
        self.assertEqual(gateway._deadline_limitations('structure_hydration', {'semantic_attempted':True}), ['retrieval_deadline_exceeded'])

    def test_fts_propagates_deadline_instead_of_empty_results(self):
        class Conn:
            def cursor(self): raise gateway._RetrievalDeadlineExceeded('lexical_sql')
        with self.assertRaises(gateway._RetrievalDeadlineExceeded), patch.object(pg_fts,'pg_available',return_value=True):
            pg_fts.search_retrieval_chunks_fts('LDL-C目标',source_scope='kb',doc_ids=['d'],conn=Conn())

    def test_lexical_timeout_records_duration_and_never_starts_semantic(self):
        trace={}
        with patch.object(stack,'_grouped_lexical_candidates',side_effect=gateway._RetrievalDeadlineExceeded('lexical_sql')), patch.object(stack,'_grouped_semantic_candidates') as semantic:
            with self.assertRaises(gateway._RetrievalDeadlineExceeded):
                stack.search_kb_hybrid(query='x',doc_ids=['d'],doc_projection_triples=[('d','r','p')],retrieval_trace=trace)
        self.assertFalse(trace['semantic_attempted'])
        self.assertGreaterEqual(trace['lexical_ms'],0)
        semantic.assert_not_called()

    def test_transport_timeout_has_an_explicit_cause(self):
        from urllib.error import URLError
        for error in (TimeoutError(), URLError(TimeoutError())):
            with self.subTest(error=type(error).__name__), patch.object(vector.urllib.request, 'urlopen', side_effect=error):
                code, data = vector._qdrant_request('POST', 'http://127.0.0.1:16333/search', {}, max_retries=1)
            self.assertEqual(code, 599)
            self.assertEqual(data, {'error': 'qdrant_timeout'})

    def test_qdrant_time_and_timeout_recorded_without_network(self):
        trace={}
        settings=replace(get_settings(), vector_backend='qdrant', qdrant_url='http://127.0.0.1:16333', embedding_dim=2)
        with patch.object(vector,'get_settings',return_value=settings), patch.object(vector,'_qdrant_request',return_value=(598,{'error':'retrieval_deadline_exceeded'})):
            hits=vector.search_semantic_remote(query='x',source_scope='kb',doc_projection_triples=[('d','r','p')],query_vector=[0.1,0.2],query_vector_is_authoritative=True,deadline_monotonic=time.monotonic()+8,retrieval_trace=trace)
        self.assertEqual(hits,[])
        self.assertTrue(trace['qdrant_attempted'])
        self.assertTrue(trace['qdrant_timed_out'])
        self.assertGreaterEqual(trace['qdrant_ms'],0)

class LexicalEquivalenceTests(unittest.TestCase):
    def test_or_prefix_pruning_preserves_cover_density_exactly(self):
        import random
        rng=random.Random(577)
        with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row) as conn:
            for i in range(240):
                # Overlapping prefixes, multiple weights/positions, absent terms,
                # stripped vectors, duplicate operands and Chinese terms.
                words=['abc','abcd','abe','xyz','糖尿','糖尿病','高血压']
                vector_text=' '.join("'%s':%s"%(w,','.join(str(j)+rng.choice('ABCD') for j in sorted(rng.sample(range(1,200),rng.randint(1,12))))) for w in rng.sample(words,rng.randint(1,len(words))))
                query=' | '.join(w+':*' for w in rng.choices(words+['a','ab','none','糖'],k=rng.randint(1,24)))
                row=conn.execute("""WITH x AS (SELECT %s::tsvector AS v,%s::tsquery AS q)
                SELECT ts_rank_cd(v,q,32) AS original,
                CASE WHEN v @@ q THEN ts_rank_cd(v,(
                  SELECT string_agg(term,' | ')::tsquery
                  FROM unnest(string_to_array(q::text,' | ')) AS terms(term)
                  WHERE v @@ term::tsquery),32) ELSE 0::real END AS pruned
                FROM x""",(vector_text,query)).fetchone()
                self.assertEqual(row['original'],row['pruned'],(i,vector_text,query))
            row=conn.execute("SELECT ts_rank_cd(strip('abc:1A'::tsvector),'ab:* | absent:*',32) AS rank").fetchone()
            self.assertEqual(row['rank'],0)

    def test_sql_matches_baseline_including_floats_ties_title_and_scope(self):
        import json,random
        from pathlib import Path
        baseline=json.loads((Path(__file__).parents[1]/'fixtures/source_qa_lexical_baseline.json').read_text())
        rng=random.Random(578)
        with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row) as conn:
            # This table exists only in the isolated test transaction.
            columns='chunk_id source_scope run_id case_id doc_id doc_title doc_version paragraph_id file_id chunk_text evidence_text search_text text_hash evidence_text_hash search_text_hash projection_id structure_annotation_id source_unit_id semantic_parent_id section_path_json structure_source_kind source_ref_json retrieval_tier lifecycle_identity lifecycle_hash lifecycle_status'.split()
            conn.execute('CREATE TEMP TABLE lexical_test ('+','.join(n+' text' for n in columns)+',case_version int,page_no int,child_order_in_parent int,window_index int,window_count int,updated_at timestamptz,chunk_tsv tsvector,is_searchable boolean,lexical_analyzer_version text,lexical_body_in_search boolean)')
            for i in range(650):
                doc=['doc-a','doc-b','doc-c'][i%3]
                terms=rng.choices(['ldl','糖尿病','高血压','缺血性卒中','患者','目标','无关'],k=rng.randint(1,20))
                text=' '.join(terms)
                conn.execute("""INSERT INTO lexical_test (chunk_id,source_scope,doc_id,run_id,projection_id,doc_title,chunk_text,evidence_text,search_text,chunk_tsv,lifecycle_status,is_searchable,updated_at)
                VALUES (%s,'kb',%s,'parse',%s,%s,%s,%s,%s,to_tsvector('simple',%s),%s,%s,'2026-09-29')""",(f'c{i:04}',doc,'wrong' if i%29==0 else 'projection',['糖尿病指南','高血压患者指南','无关文件'][i%3],text,text,None if i%11==0 else text,text,'inactive' if i%31==0 else 'active',i%37!=0))
            reference=conn.execute(baseline['sql'].replace('public.retrieval_chunks','lexical_test'),baseline['params']).fetchall()
            query='既往缺血性卒中合并高血压、糖尿病患者的LDL-C的目标值是多少？'
            with patch.object(pg_fts,'_table_name',return_value='lexical_test'),patch.object(pg_fts,'pg_available',return_value=True):
                actual=pg_fts.search_retrieval_chunks_fts(query,source_scope='kb',doc_projection_triples=[(d,'parse','projection') for d in ['doc-a','doc-b','doc-c']],conn=conn,limit=180,require_searchable=True,prioritize_query_terms=True,query_facet_ranking=True,query_title_context=True)
            self.assertEqual([(r['chunk_id'],r['lexical_score']) for r in reference],[(r['chunk_id'],r['_lexical_score']) for r in actual])
