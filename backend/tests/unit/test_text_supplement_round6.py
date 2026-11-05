"""Round 6: immutable retrieval bodies, neutral failure codes and UI context."""
import copy
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.retrieval import pg_qdrant_stack as stack, vector_qdrant, reranker
from app.services import document_source_reading_service as reading
from app.services import document_retrieval_gateway as gateway
from app.services import document_source_quote_publication_service as publication
from app.services import text_supplement_service as service
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.text_supplement_contract import SupplementError
from backend.tests.unit import test_text_supplement_round5 as real
from backend.tests.unit import test_agent_controlled_excerpt_native_service as native


class RetrievalBodyTests(unittest.TestCase):
    def test_canonical_long_text_and_whitespace_survive_vector_write_and_read(self):
        text = ' \t' + '原文正文。' * 350 + '\n\t '
        chunk = dict(chunk_id='c',doc_id='d',run_id='r',projection_id='p',source_scope='kb',
                     text=text,evidence_text=text,evidence_text_hash='hash')
        points=[]
        def http(method,url,payload,**kw):
            if method == 'PUT':
                points.extend(json.loads(json.dumps(payload))['points'])
                return 200,{}
            return 200,{'result':[dict(score=.9,payload=points[0]['payload'])]}
        settings=SimpleNamespace(vector_backend='qdrant',qdrant_url='http://fixture',qdrant_collection='fixture',embedding_dim=8)
        with patch.object(vector_qdrant,'get_settings',return_value=settings), \
             patch.object(vector_qdrant,'_get_embed_dim',return_value=8), \
             patch.object(vector_qdrant,'embed_texts_with_diagnostics',return_value=([[1.]*8],'remote_ok',{})), \
             patch.object(vector_qdrant,'_embed',return_value=[1.]*8), \
             patch.object(vector_qdrant,'_qdrant_request',side_effect=http):
            self.assertEqual(vector_qdrant._upsert_qdrant_points('http://fixture','fixture',[chunk]),1)
            hits=vector_qdrant.search_semantic_remote(query='原文',source_scope='kb',doc_projection_triples=[('d','r','p')],deadline_monotonic=time.monotonic()+10)
        self.assertEqual(points[0]['payload']['text'],text)
        self.assertEqual(hits[0]['evidence_text'],text)
        self.assertEqual(hits[0]['text'],text)

    def test_merge_dedupe_rrf_graph_and_reranker_never_write_scoring_text_back(self):
        text=' \t原文\n'
        a=dict(chunk_id='c',projection_id='p',text=text,evidence_text=text,_lexical_score=.2)
        b={**a,'_semantic_score':.8}
        before=copy.deepcopy([a,b])
        scores=[]
        scorer=SimpleNamespace(compute_score=lambda pairs,**kw: scores.extend(pairs) or [1.]*len(pairs))
        for rank_only in (False,True):
            merged=stack._merge_hybrid_hits([a],[b],top_k=10,rank_only_fusion=rank_only)
            deduped=stack._dedupe_by_chunk_id(merged+merged)
            graph=stack._dedupe_merge_graph_hybrid(deduped,merged,max_total=10)
            with patch.object(reranker,'_get_reranker',return_value=scorer):
                result=reranker.rerank('原文',graph,runtime_settings=SimpleNamespace(reranker_enabled=True,reranker_backend='local'))
            self.assertEqual(len(result),1)
            self.assertEqual(result[0]['text'],text)
            self.assertEqual(result[0]['evidence_text'],text)
        self.assertEqual(scores,[['原文','原文'],['原文','原文']])
        self.assertEqual([a,b],before)

    def test_canonical_trimmed_copy_is_not_reconciled_before_strict_reread(self):
        candidate=dict(projection_id='p',text='原文',evidence_text_hash='h')
        self.assertIs(reading._search_copy_as_canonical(candidate,dict(text='原文\n',evidence_text_hash='h')),candidate)

    def test_public_tool_failure_kind_is_generic_for_all_source_proof_failures(self):
        fixture=native.NativeControlledExcerptFixedEvidenceTests()
        fixture.setUp()
        def invalid_source(*args,**kw):
            gateway._hydrate_structural_refs(object(),[dict(doc_id='doc-1',source_type='paragraph')])
        for code in ('supplement_evidence_position_invalid','supplement_evidence_confirmation_invalid','supplement_evidence_version_invalid'):
            with self.subTest(code=code), \
                 patch.object(tool,'_prior_results',return_value=[]), \
                 patch.object(tool,'get_settings',return_value=fixture._settings()), \
                 patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',side_effect=invalid_source), \
                 patch.object(gateway,'fetch_one',return_value=dict(body_doc_ids=['doc-1'])), \
                 patch.object(service,'verify_served_body_sources',side_effect=SupplementError(code,409)):
                result=tool.execute_controlled_excerpt_tool(object(),copy.deepcopy(fixture.invocation))
                direct=publication.build_controlled_excerpt_answer(object(),context=fixture.context,
                    question='原文',scope={},authorization_context=None,runtime_enabled=True,retrieve_fn=invalid_source)
            self.assertEqual(direct['publication']['status'],'source_invalid')
            self.assertEqual(direct['retrieval_meta']['failure_kind'],'reading_source_identity_invalid')
            self.assertNotIn('supplement',json.dumps(direct).lower())
            self.assertEqual(result['publication_result']['publication']['status'],'source_invalid')
            self.assertEqual(result['publication_result']['retrieval_meta']['failure_kind'],'reading_source_identity_invalid')
            self.assertNotIn('supplement',json.dumps(result).lower())


class DisplayContextTests(unittest.TestCase):
    def test_real_effective_operations_keep_original_context_and_current_locations(self):
        for sample in real.SAMPLES:
            with self.subTest(sample=sample):
                ir,_,_=real.real(sample,True)
                for op in service.effective_operations(ir):
                    display=service.operation_display(op,ir)
                    self.assertTrue(display['location_unit_ids'])
                    self.assertTrue(all(k in {b['block_id'] for b in ir['blocks']} for k in display['location_unit_ids']))
                    if sample=='M24' and op['text']=='藏':
                        self.assertIn('【贮 躹】',display['display_change']['before_text'])
                        self.assertIn('【贮藏】',display['display_change']['after_text'])
                    # A pending inverse has no ranges/anchor; locate it by the
                    # original operation's live segments, even for merged IDs.
                    inverse=dict(operation_kind='revert',reverts_operation_id=op['operation_id'],inverse=op['inverse'],
                        inverse_preview=[dict(before_text='现正文',after_text='旧正文')])
                    self.assertTrue(service.operation_display(inverse,ir)['location_unit_ids'])
                    self.assertEqual(service.operation_display(inverse,ir)['display_change'],dict(before_text='现正文',after_text='旧正文'))

    def test_version_manifest_cumulative_items_include_full_heading_context(self):
        ir,_,_=real.real('M24',True)
        items=service.version_manifest(ir)
        self.assertTrue(any('【贮 躹】' in c['text'] and '【贮藏】' in c['text'] for c in items))
