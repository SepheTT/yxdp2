import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import source_qa_contract as contract
from app.services.source_qa_contract import CPU_PROBE_REUSE_POLICY
from app.services.source_qa_retrieval_policy import select_ranking, COMBINED_POLICY, VERSION, admit_objects
from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
from backend.tests.unit.test_document_grounded_dual_layer_rag import _bundle, AUTH
from backend.tests.unit.test_source_qa_retrieval import item
from app.retrieval import reranker


class CommonReservesTests(unittest.TestCase):
    def test_cpu_scoring_freezes_without_enabling_reserves(self):
        args = dict(question='借用要求', actor='u', session_id='s', context={}, history=[], scope={})
        with patch('app.core.config.get_settings', return_value=SimpleNamespace(
                reranker_reuse_probe_enabled=False, source_qa_cpu_probe_reuse_enabled=True)):
            frozen = contract.freeze(**args)
        self.assertNotIn('ranking_execution', frozen)
        self.assertEqual(frozen['scoring_execution'], dict(version=CPU_PROBE_REUSE_POLICY, reuse_probe=True))
        with patch('app.core.config.get_settings', side_effect=AssertionError('old request must stay frozen')):
            contract.validate_frozen(frozen)
        old = {k:v for k,v in frozen.items() if k not in {'hash','scoring_execution'}}
        old['hash'] = contract.digest(old)
        contract.validate_frozen(old)
        for marker in [dict(version='future', reuse_probe=True),
                       dict(version=CPU_PROBE_REUSE_POLICY, reuse_probe=False)]:
            bad = {**frozen, 'scoring_execution': marker}
            bad['hash'] = contract.digest({k:v for k,v in bad.items() if k != 'hash'})
            with self.assertRaisesRegex(ValueError, 'scoring_execution_invalid'):
                contract.validate_frozen(bad)

    def test_cpu_scoring_preserves_existing_selection(self):
        rows = [dict(chunk_id=str(i), doc_id='d', retrieval_tier='canonical',
                     text='器材规则 '+str(i), retrieval_score=10-i) for i in range(5)]
        calls = []
        def score(q, docs, **kw):
            calls.append(kw)
            return [{**d, '_rerank_score': (5-i)/10} for i,d in enumerate(docs[:kw['top_k']])]
        results = []
        for marker in [None, dict(version=CPU_PROBE_REUSE_POLICY, reuse_probe=True)]:
            with patch('app.services.document_dual_layer_rag_service.search_documents', return_value=_bundle(rows)):
                got, meta = retrieve_dual_layer_candidates(None, query='借用要求',
                    scope={'ordinary_kb_doc_ids':['d']}, authorization_context=AUTH,
                    rerank_fn=score, top_k=2, ranking_policy=VERSION,
                    scoring_execution=marker)
            results.append(([v['chunk_id'] for v in got], meta['ranking_basis']))
            self.assertEqual(calls[-1]['top_k'], 2)
            self.assertEqual(calls[-1].get('reuse_probe', False), bool(marker))
            self.assertEqual(len(meta['selection_audit']['ranking_inputs']), 5)
            self.assertEqual(len(meta['selection_audit']['final_ids']), 2)
        self.assertEqual(results[0], results[1])

    def test_freeze_pairs_capabilities_and_preserves_old_objects(self):
        args = dict(question='原问题', actor='u', session_id='s', context={}, history=[], scope={})
        with patch('app.core.config.get_settings', return_value=SimpleNamespace(reranker_reuse_probe_enabled=True)):
            new = contract.freeze(**args)
        self.assertEqual(new['ranking_execution'], dict(version=COMBINED_POLICY, reuse_probe=True))
        before = copy.deepcopy(new)
        with patch('app.core.config.get_settings', side_effect=AssertionError('must not reread switch')):
            contract.validate_frozen(new)
        self.assertEqual(before, new)
        for marker in [{'version':COMBINED_POLICY,'reuse_probe':False}, {'version':'future','reuse_probe':True}]:
            bad = {**new, 'ranking_execution':marker}; bad.pop('hash'); bad['hash']=contract.digest(bad)
            with self.assertRaises(ValueError): contract.validate_frozen(bad)
        old = {k:v for k,v in new.items() if k not in {'hash','ranking_execution'}}
        old['hash']=contract.digest(old); contract.validate_frozen(old)

    def test_gateway_requests_whole_scoring_pool_only_for_new_policy(self):
        rows=[dict(chunk_id=str(i),doc_id='d',retrieval_tier='canonical',text='器材规则 '+str(i),retrieval_score=10-i) for i in range(5)]
        calls=[]
        def full(q, docs, **kw):
            calls.append(kw)
            return [{**d,'_rerank_score':i/10} for i,d in enumerate(docs)][:kw['top_k']]
        for marker in [None, dict(version=COMBINED_POLICY,reuse_probe=True)]:
            with patch('app.services.document_dual_layer_rag_service.search_documents',return_value=_bundle(rows)):
                got,meta=retrieve_dual_layer_candidates(None,query='借用要求',scope={'ordinary_kb_doc_ids':['d']},authorization_context=AUTH,
                    rerank_fn=full,top_k=2,ranking_policy=VERSION,preserve_query_reserves=True,ranking_execution=marker)
            self.assertEqual(len(got),2)
            self.assertEqual(calls[-1].get('reuse_probe',False),bool(marker))
            self.assertEqual(calls[-1]['top_k'],5 if marker else 2)
            self.assertTrue(meta['reranker_applied'])
            if marker:self.assertEqual(len(meta['selection_audit']['raw_ranking']),5)

    def test_cross_document_read_keeps_pool_separate_from_probe(self):
        rows = [dict(chunk_id=str(i), doc_id='a' if i < 4 else 'b', retrieval_tier='canonical',
                     text='器材规则 ' + str(i), retrieval_score=10-i) for i in range(5)]
        calls = []

        def score(query, docs, **kwargs):
            calls.append(kwargs)
            return [{**d, '_rerank_score': (5-i)/10} for i, d in enumerate(docs[:kwargs['top_k']])]

        results = []
        for execution in ({}, {'ranking_execution': dict(version=COMBINED_POLICY, reuse_probe=True)},
                          {'scoring_execution': dict(version=CPU_PROBE_REUSE_POLICY, reuse_probe=True)}):
            with self.subTest(execution=execution), patch(
                'app.services.document_dual_layer_rag_service.search_documents', return_value=_bundle(rows)
            ):
                got, meta = retrieve_dual_layer_candidates(
                    None, query='借用要求', scope={'ordinary_kb_doc_ids': ['a', 'b']},
                    authorization_context=AUTH, rerank_fn=score, top_k=2, ranking_policy=VERSION,
                    preserve_query_reserves=True, cross_document_read=True, **execution)
                self.assertEqual(calls[-1]['top_k'], 5)
                self.assertEqual(calls[-1].get('reuse_probe', False), bool(execution))
                self.assertEqual(meta['ranking_basis'], 'complete_cross_encoder_common_reserves_relevance')
                self.assertEqual(len(meta['selection_audit']['raw_ranking']), 5)
                results.append((got, meta['selection_audit']))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    def test_cross_document_read_keeps_single_source_and_degraded_fallbacks(self):
        for multi in (False, True):
            rows = [dict(chunk_id=str(i), doc_id='b' if multi and i == 4 else 'a',
                         retrieval_tier='canonical', text='器材规则 ' + str(i),
                         retrieval_score=10-i) for i in range(5)]
            calls = []

            def score(query, docs, **kwargs):
                calls.append(kwargs)
                selected = docs[:1] if multi else docs[:kwargs['top_k']]
                return [{**d, '_rerank_score': .9} for d in selected]

            with self.subTest(multi=multi), patch(
                'app.services.document_dual_layer_rag_service.search_documents', return_value=_bundle(rows)
            ):
                got, meta = retrieve_dual_layer_candidates(
                    None, query='借用要求', scope={'ordinary_kb_doc_ids': ['a', 'b']},
                    authorization_context=AUTH, rerank_fn=score, top_k=2, ranking_policy=VERSION,
                    preserve_query_reserves=True, cross_document_read=True)
                self.assertEqual(calls[-1]['top_k'], 5 if multi else 2)
                self.assertEqual(meta['ranking_basis'], 'gateway_base_relevance_v3' if multi else 'complete_cross_encoder')
                self.assertEqual(meta['ranking_degraded'], multi)
                self.assertEqual(len(got), 2)

    def test_no_reserve_keeps_valid_ranking_partial_scores_discarded(self):
        pool=[item('a',.1),item('b',.9)]
        ranked=[{**pool[0],'_rerank_score':.8},{**pool[1],'_rerank_score':.2}]
        for reason in [None,'busy','deadline_exhausted','unavailable']:
            audit={}
            selected,why,_=select_ranking(pool,ranked,limit=1,query='xyz',reason=reason,common_reserves=True,audit=audit)
            self.assertEqual(selected[0]['candidate_id'],'a' if reason is None else 'b')
            self.assertEqual(audit['reserves'],[])
            if reason:self.assertNotIn('_rerank_score',selected[0])
        selected,why,_=select_ranking(pool,ranked[:1],limit=1,query='xyz',common_reserves=True)
        self.assertEqual(selected[0]['candidate_id'],'b');self.assertIsNotNone(why)

    def test_same_text_and_child_cross_version_not_merged(self):
        pool=[item('a',.1,'t',version='p'),item('b',.2,'t',version='p2'),item('c',.3,'t',doc='other')]
        for c in pool:c.update(child_id='same',text='器材',structural_ref={'table_id':'t','unit_kind':'table_row'})
        selected,_,_=select_ranking(pool,None,limit=3,query='器材',common_reserves=True)
        self.assertEqual(len(selected),3)
        self.assertEqual(len(admit_objects(selected,[{'source_document_id':x} for x in ['d','other']])),3)

    def test_same_number_does_not_replace_named_object_within_same_structure(self):
        pool=[item('wrong',1,'t'),item('right',.1,'t')]
        for c,text in zip(pool,['乙设备额定220V','甲设备额定220V']):
            c.update(text=text,structural_ref={'table_id':'t','unit_kind':'table_row'})
        selected,_,_=select_ranking(pool,None,limit=1,query='甲设备额定220V',common_reserves=True)
        self.assertEqual(selected[0]['candidate_id'],'right')

    def test_scope_switch_never_changes_shared_model_class_or_old_method(self):
        model=SimpleNamespace(compute_score=lambda pairs,**kw:[.5]*len(pairs))
        settings=SimpleNamespace(reranker_enabled=True,reranker_reuse_probe_enabled=True)
        with patch.object(reranker,'get_settings',return_value=settings),patch.object(reranker,'_get_reranker',return_value=model),patch('app.retrieval.reranker_probe_reuse.score_existing',return_value=[.5]) as new:
            reranker.rerank('q',[{'text':'x'}]);new.assert_not_called()
            reranker.rerank('q',[{'text':'x'}],reuse_probe=True);new.assert_called_once()
            reranker.rerank('q',[{'text':'x'}]);self.assertEqual(new.call_count,1)


if __name__ == '__main__':unittest.main()
