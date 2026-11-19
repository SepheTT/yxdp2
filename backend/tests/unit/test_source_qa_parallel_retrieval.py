from tests.support.document_source_qualification import mock_current_sources
"""No providers: real test PostgreSQL for cancellation; deterministic channel inputs."""
import json
import gzip
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from dataclasses import replace
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.retrieval import pg_qdrant_stack as stack, vector_qdrant as vector
from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.services import document_retrieval_gateway as gw

class ParallelRetrievalTests(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def run_search(self, **kwargs):
        return stack.search_kb_hybrid(query='问题',doc_ids=['d'],doc_projection_triples=[('d','r','p')],
            query_vector=[.1,.2],query_vector_is_authoritative=True,parallel_retrieval=True,
            deadline_monotonic=time.monotonic()+2,rank_only_fusion=True,**kwargs)

    def test_overlap_and_no_connection_in_worker(self):
        caller=threading.get_ident(); ready=threading.Event(); release=threading.Event(); conn=object()
        def semantic(*args, **kw):
            self.assertNotEqual(threading.get_ident(),caller)
            self.assertNotIn('conn',kw)
            self.assertEqual(kw['query_vector'],[.1,.2])
            self.assertEqual(kw['scope'].canonical_triples,(('d','r','p'),))
            ready.set();self.assertTrue(release.wait(1))
            return [{'doc_id': 'd', 'chunk_id':'s','_semantic_score':1}]
        def lexical(*args, **kw):
            self.assertEqual(threading.get_ident(),caller);self.assertIs(kw['conn'],conn)
            self.assertTrue(ready.wait(1));release.set()
            return [{'doc_id': 'd', 'chunk_id':'l','_lexical_score':1}]
        with patch.object(stack,'_grouped_lexical_candidates',side_effect=lexical),patch.object(stack,'_grouped_semantic_candidates',side_effect=semantic),patch.object(stack,'enrich_kb_search_hits',side_effect=lambda c,h,**k:h):
            self.assertEqual({h['chunk_id']for h in self.run_search(conn=conn)}, {'l','s'})

    def test_lexical_cancel_keeps_semantic_and_real_connection_usable(self):
        trace={}
        with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row) as conn:
            outer=gw._deadline_connection(conn,gw._DeadlineBudget(time.monotonic()+2))
            cutoff=time.monotonic()+.08
            sql_conn=gw._deadline_connection(outer,gw._DeadlineBudget(cutoff))
            def lexical(*a,**k): k['conn'].execute('SELECT pg_sleep(1)');return []
            def enrich(c,h,**k):
                self.assertEqual(c.execute('SELECT 42 AS n').fetchone()['n'],42)
                return h
            with patch.object(stack,'_grouped_lexical_candidates',side_effect=lexical),patch.object(stack,'_grouped_semantic_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'s','_semantic_score':1}]),patch.object(stack,'enrich_kb_search_hits',side_effect=enrich):
                hits=self.run_search(conn=outer,lexical_conn=sql_conn,lexical_deadline_monotonic=cutoff,retrieval_trace=trace)
            self.assertEqual([h['chunk_id']for h in hits],['s'])
            self.assertTrue(trace['lexical_deadline_exceeded']);self.assertIsNone(outer._budget.cancelled_stage)
            self.assertNotIn('qdrant_timed_out',trace)

    def test_lexical_failure_keeps_semantic(self):
        trace={}
        with patch.object(stack,'_grouped_lexical_candidates',side_effect=ValueError('bad SQL')),patch.object(stack,'_grouped_semantic_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'s','_semantic_score':1}]):
            self.assertEqual(self.run_search(retrieval_trace=trace)[0]['chunk_id'],'s')
        self.assertEqual(trace['lexical_error'],'ValueError')

    def test_lexical_error_logs_stack_but_deadline_does_not(self):
        for error in (ValueError("broken lexical"), RetrievalDeadlineExceeded("lexical_sql")):
            with self.subTest(error=type(error).__name__):
                trace={}
                with self.assertLogs(stack.logger, level="ERROR") if isinstance(error, ValueError) else self.assertNoLogs(stack.logger, level="ERROR") as captured:
                    with patch.object(stack,"_grouped_lexical_candidates",side_effect=error),patch.object(stack,"_grouped_semantic_candidates",return_value=[{'doc_id': 'd', "chunk_id":"s","_semantic_score":1}]):
                        self.assertEqual(self.run_search(retrieval_trace=trace)[0]["chunk_id"],"s")
                if isinstance(error, ValueError):
                    self.assertEqual(trace["lexical_error"],"ValueError")
                    self.assertEqual(len(captured.records),1)
                    self.assertEqual(captured.records[0].levelname,"ERROR")
                    self.assertIs(captured.records[0].exc_info[1],error)
                    self.assertIsNotNone(captured.records[0].exc_info[2])
                else:
                    self.assertTrue(trace["lexical_deadline_exceeded"])
                    self.assertNotIn("lexical_error",trace)

    def test_semantic_failure_keeps_lexical(self):
        trace={}
        with patch.object(stack,'_grouped_lexical_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'l','_lexical_score':1}]),patch.object(stack,'_grouped_semantic_candidates',side_effect=ValueError('network')):
            self.assertEqual(self.run_search(retrieval_trace=trace)[0]['chunk_id'],'l')
        self.assertEqual(trace['semantic_error'],'ValueError')

    def test_semantic_timeout_keeps_lexical(self):
        trace={}
        with patch.object(stack,'_grouped_lexical_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'l','_lexical_score':1}]),patch.object(stack,'_grouped_semantic_candidates',side_effect=RetrievalDeadlineExceeded('qdrant_query')):
            self.assertEqual(self.run_search(retrieval_trace=trace)[0]['chunk_id'],'l')
        self.assertTrue(trace['qdrant_timed_out'])

    def test_both_fail_return_empty(self):
        with patch.object(stack,'_grouped_lexical_candidates',side_effect=RetrievalDeadlineExceeded('lexical_sql')),patch.object(stack,'_grouped_semantic_candidates',side_effect=ValueError()):
            self.assertEqual(self.run_search(),[])

    def test_expired_lexical_skips_sql_but_starts_semantic(self):
        trace={}
        with patch.object(stack,'_grouped_lexical_candidates') as lex,patch.object(stack,'_grouped_semantic_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'s','_semantic_score':1}]):
            self.assertEqual(self.run_search(lexical_deadline_monotonic=time.monotonic()-1,retrieval_trace=trace)[0]['chunk_id'],'s')
        lex.assert_not_called();self.assertTrue(trace['lexical_deadline_exceeded'])

    def test_channels_receive_same_total_with_shortened_lexical(self):
        cutoff=time.monotonic()+1
        with patch.object(stack,'_grouped_lexical_candidates',return_value=[]) as lex,patch.object(stack,'_grouped_semantic_candidates',return_value=[]) as sem:
            self.run_search(lexical_deadline_monotonic=cutoff)
        self.assertEqual(lex.call_args.kwargs['deadline_monotonic'],cutoff)
        self.assertGreater(sem.call_args.kwargs['deadline_monotonic'],cutoff)

    def test_pending_semantic_preserves_hydration_reserve_when_lexical_has_hits(self):
        for query in ('说明书如何调整剂量', '这项医保收费按什么单位结算', '送检标本有哪些要求'):
            with self.subTest(query=query):
                trace = {}
                now = 0.0
                lexical_hit = {'doc_id': 'd', 'chunk_id': 'l', '_lexical_score': 1}

                def lexical(*args, **kwargs):
                    nonlocal now
                    now = 1.0
                    return [lexical_hit]

                def wait_for_semantic(*, timeout):
                    nonlocal now
                    now += timeout
                    raise stack.FutureTimeout

                with (
                    patch.object(stack, 'time', SimpleNamespace(monotonic=lambda: now)),
                    patch.object(stack, 'ThreadPoolExecutor') as executor,
                    patch.object(stack, '_grouped_lexical_candidates', side_effect=lexical),
                    patch.object(stack, 'enrich_kb_search_hits', side_effect=lambda conn, hits, **kwargs: hits) as enrich,
                ):
                    future = executor.return_value.submit.return_value
                    future.result.side_effect = wait_for_semantic
                    future.done.return_value = False
                    hits = stack.search_kb_hybrid(
                        query=query, doc_ids=['d'], doc_projection_triples=[('d', 'r', 'p')],
                        conn=object(), query_vector=[1], query_vector_is_authoritative=True,
                        parallel_retrieval=True, deadline_monotonic=15.0,
                        lexical_deadline_monotonic=13.0, retrieval_trace=trace,
                    )
                self.assertEqual(now, 13.0)
                self.assertEqual([hit['chunk_id'] for hit in hits], ['l'])
                self.assertTrue(trace['qdrant_timed_out'])
                enrich.assert_called_once()

    def test_empty_lexical_leaves_total_deadline_for_semantic(self):
        semantic_hit = {'doc_id': 'd', 'chunk_id': 's', '_semantic_score': 1}
        with (
            patch.object(stack, 'time', SimpleNamespace(monotonic=lambda: 1.0)),
            patch.object(stack, 'ThreadPoolExecutor') as executor,
            patch.object(stack, '_grouped_lexical_candidates', return_value=[]),
        ):
            future = executor.return_value.submit.return_value
            future.result.return_value = [semantic_hit]
            hits = stack.search_kb_hybrid(
                query='问题', doc_ids=['d'], doc_projection_triples=[('d', 'r', 'p')],
                query_vector=[1], query_vector_is_authoritative=True,
                parallel_retrieval=True, deadline_monotonic=15.0, lexical_deadline_monotonic=13.0,
            )
        future.result.assert_called_once_with(timeout=14.0)
        self.assertEqual([hit['chunk_id'] for hit in hits], ['s'])

    def test_authoritative_failed_embedding_does_not_reembed(self):
        with patch.object(stack,'_grouped_lexical_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'l'}]),patch.object(vector,'_embed',side_effect=AssertionError('no implicit embedding')):
            hits=stack.search_kb_hybrid(query='x',doc_ids=['d'],doc_projection_triples=[('d','r','p')],parallel_retrieval=True,query_vector=None,query_vector_is_authoritative=True,query_embedding_status='error',semantic_enabled=False,deadline_monotonic=time.monotonic()+2)
        self.assertEqual(hits[0]['chunk_id'],'l')

    def test_no_unbounded_executor_join_or_late_trace_mutation(self):
        done=threading.Event();trace={}
        def sem(*a,**kw):
            done.wait(1);kw['retrieval_trace']['late']=True;return []
        start=time.monotonic()
        try:
            with patch.object(stack,'_grouped_lexical_candidates',return_value=[{'doc_id': 'd', 'chunk_id':'l'}]),patch.object(stack,'_grouped_semantic_candidates',side_effect=sem):
                stack.search_kb_hybrid(query='x',doc_ids=['d'],doc_projection_triples=[('d','r','p')],query_vector=[1],query_vector_is_authoritative=True,parallel_retrieval=True,deadline_monotonic=start+.08,retrieval_trace=trace)
            self.assertLess(time.monotonic()-start,.5)
        finally:done.set()
        self.assertNotIn('late',trace)

    def test_twenty_fixed_channels_match_serial_order_and_scores(self):
        path=Path(__file__).parents[1]/'fixtures/source_qa_parallel_channels.json.gz'
        rows=json.loads(gzip.decompress(path.read_bytes()))
        self.assertEqual(len(rows),20)
        for row in rows:
            with self.subTest(number=row['number']),patch.object(stack,'_grouped_lexical_candidates',return_value=row['lexical']),patch.object(stack,'_grouped_semantic_candidates',return_value=row['semantic']):
                kwargs=dict(query=row['question'],doc_ids=['d'],doc_projection_triples=[('d','r','p')],top_k=36,query_vector=[1],query_vector_is_authoritative=True,rank_only_fusion=True,deadline_monotonic=time.monotonic()+5,candidate_postprocessor=stack.prioritize_candidates)
                serial=stack.search_kb_hybrid(**kwargs)
                parallel=stack.search_kb_hybrid(**kwargs,parallel_retrieval=True)
                self.assertEqual(serial,parallel)
                self.assertEqual([x['chunk_id']for x in parallel],row['expected_ids'])

class GatewayPartialChannelTests(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def test_real_table_hydration_survives_lexical_deadline(self):
        from app.services.document_version_scope_service import CanonicalDocumentScope, DocumentVersionScope
        scope=gw.ResolvedRetrievalScope(
            authorization_scope_hash="sha256:scope",authorization_kind="user_chat",actor_user_id="u",
            canonical_scopes=(CanonicalDocumentScope("d","r","p"),),
            approved_derived_scopes=(),seed_scopes=(),document_source_scopes=(),
            denied_requested_ids=(),denied_source_run_ids=(),
            _version_scope=DocumentVersionScope(canonical_scopes=(CanonicalDocumentScope("d","r","p"),)),
            _display_metadata=(gw._DocumentDisplayMetadata("d","title"),),_seal=gw._RESOLVED_SCOPE_SEAL)
        h="sha256:"+"e"*64
        hit={"chunk_id":"s","doc_id":"d","parse_run_id":"r","projection_id":"p",
             "retrieval_tier":"canonical","evidence_text":"目标值","evidence_text_hash":"sha256:"+"a"*64,
             "source_unit_id":"u","page_no":1,"paragraph_id":"table:t:row:r1:window:1","_semantic_score":1,
             "source_ref":{"unit_kind":"table_row","table_id":"t","row_id":"r1","row_index":1,
                           "cell_ids":["c"],"page_no":1,"paired_structure_kind":"html","paired_structure_hash":h}}
        ir={"source_document_id":"d","document_ir":{"tables":[{"table_id":"t","structure_html":"<table><tr><td>目标值</td></tr></table>","structure_html_hash":h}]}}
        with patch.object(gw,"resolve_retrieval_scope",return_value=scope),patch.object(gw,"load_document_ir_view",return_value=ir),patch.object(gw,"_expand_parent_contexts",return_value=([],False,[])),patch.object(stack,"_grouped_lexical_candidates",side_effect=RetrievalDeadlineExceeded("lexical_sql")),patch.object(stack,"_grouped_semantic_candidates",return_value=[hit]),patch.object(stack,"enrich_kb_search_hits",side_effect=lambda c,h,**k:h):
            bundle=gw.search(object(),query="目标值",authorization_context=gw.AuthorizationContext(kind="user_chat",actor_user_id="u"),requested_scope=gw.RequestedScope(requested_doc_ids=("d",)),query_vector=[1],query_embedding_status="remote_ok",deadline_monotonic=time.monotonic()+8,candidate_budget=36)
        self.assertEqual(len(bundle.candidates),1)
        self.assertEqual(bundle.candidates[0]["structural_ref"]["structure_hydration_status"],"exact")
        self.assertIn("lexical_deadline_exceeded",bundle.limitations)
        self.assertNotIn("retrieval_deadline_exceeded",bundle.limitations)
        self.assertNotIn("semantic_timeout_degraded",bundle.limitations)
        self.assertFalse(bundle.trace["deadline_exceeded"])

class PayloadIndexTests(unittest.TestCase):
    def test_missing_keyword_indexes_created_once_and_cached(self):
        fields=vector.QDRANT_KEYWORD_FILTER_FIELDS;calls=[]
        def request(method,url,payload):
            calls.append((method,url,payload))
            if method=='GET':return 200,{'result':{'payload_schema':{'doc_id':{'data_type':'keyword'}}}}
            return 200,{}
        with patch.object(vector,'_QDRANT_READY',set()),patch.object(vector,'_qdrant_request',side_effect=request):
            self.assertTrue(vector._ensure_qdrant_collection('http://q','c'))
            self.assertTrue(vector._ensure_qdrant_collection('http://q','c'))
        writes=[p for m,u,p in calls if '/index?'in u]
        self.assertEqual({p['field_name']for p in writes},set(fields)-{'doc_id'})
        self.assertTrue(all(p['field_schema']=='keyword'for p in writes))
        self.assertEqual(sum(m=='GET'for m,u,p in calls),1)

    def test_existing_indexes_are_not_recreated(self):
        schema={f:{'data_type':'keyword'}for f in vector.QDRANT_KEYWORD_FILTER_FIELDS}
        with patch.object(vector,'_qdrant_request',return_value=(200,{'result':{'payload_schema':schema}})) as req:
            self.assertTrue(vector._ensure_qdrant_payload_indexes('http://q','c'))
        self.assertEqual(req.call_count,1)

    def test_wrong_type_is_not_silently_accepted(self):
        with patch.object(vector,'_qdrant_request',return_value=(200,{'result':{'payload_schema':{'source_scope':{'data_type':'integer'}}}})):
            self.assertFalse(vector._ensure_qdrant_payload_indexes('http://q','c'))

    def test_failed_index_does_not_poison_ready_cache(self):
        def req(method,url,payload):
            if method=='GET':return 200,{'result':{'payload_schema':{}}}
            return (500,{}) if '/index?'in url else (409,{})
        with patch.object(vector,'_QDRANT_READY',set()) as cache,patch.object(vector,'_qdrant_request',side_effect=req):
            self.assertFalse(vector._ensure_qdrant_collection('http://q','c'))
            self.assertEqual(cache,set())

    def test_bounded_search_never_ensures_indexes(self):
        with patch.object(vector,'_ensure_qdrant_payload_indexes',side_effect=AssertionError('no writes')),patch.object(vector,'_qdrant_request',return_value=(200,{'result':[]})):
            vector.search_semantic_remote(query='x',source_scope='kb',doc_projection_triples=[('d','r','p')],query_vector=[1]*get_settings().embedding_dim,query_vector_is_authoritative=True,deadline_monotonic=time.monotonic()+2)
