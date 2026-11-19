"""Bounded retrieval mechanics. Scored fixtures are not semantic quality labels."""
import copy
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.services.source_qa_retrieval_policy import (VERSION, select_ranking, admit_objects,
    lookup_capacity, query_key)
from app.services.source_qa_contract import freeze, validate_frozen, digest, enabled_for_user, display_result
from app.services.document_source_reading_service import ReadingBudget
from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
from backend.tests.unit.test_document_grounded_dual_layer_rag import _bundle, AUTH


def item(i, score, table=None, doc='d', version='p'):
    return dict(candidate_id=str(i),chunk_id=str(i),doc_id=doc,parse_run_id=version,
        projection_id=version,source_type='table_row' if table else 'paragraph',
        structural_ref={'table_id':table} if table else {},text='器材规则 '+str(i),
        retrieval_scores={'hybrid':score})


class RetrievalPolicyTests(unittest.TestCase):
    def test_actual_normalization_and_gateway_consumer_full_partial_unavailable(self):
        # Deliberately reversed DB order, distinct base relevance, no medical terms.
        rows=[dict(chunk_id=str(i),doc_id='d',retrieval_tier='canonical',text='设备借用 '+str(i),
            retrieval_score=score) for i,score in [(1,.2),(2,.9),(3,.5)]]
        def full(q,docs,**kw):return [{**v,'_rerank_score':s} for v,s in zip(docs[:2],[.8,.7])]
        def partial(q,docs,**kw):return [{**docs[0],'_rerank_score':1000}]
        def unavailable(*a,**k):raise RuntimeError('scoring service unavailable')
        for fn,expected,degraded in [(full,['1','2'],False),(partial,['2','3'],True),
                                     (unavailable,['2','3'],True)]:
            with self.subTest(fn=fn.__name__), patch('app.services.document_dual_layer_rag_service.search_documents',return_value=_bundle(rows)):
                got,meta=retrieve_dual_layer_candidates(None,query='哪些设备可外借',scope={'ordinary_kb_doc_ids':['d']},
                    authorization_context=AUTH,rerank_fn=fn,top_k=2,ranking_policy=VERSION)
            self.assertEqual([v['chunk_id'] for v in got],expected)
            self.assertEqual(meta['ranking_degraded'],degraded)
            if degraded:self.assertFalse(any('_rerank_score' in v for v in got))

    def test_deadline_fallback_is_not_partial_score_sort(self):
        pool=[item('a',.1),item('b',.9)]
        out,reason,basis=select_ranking(pool,[{**pool[0],'_rerank_score':999}],limit=2,reason='deadline_exhausted')
        self.assertEqual([c['candidate_id'] for c in out],['b','a'])
        self.assertEqual(basis,'gateway_base_relevance')
        self.assertEqual(reason,'deadline_exhausted')

    def test_unknown_duplicate_or_mutated_evidence_is_not_ranking_fallback(self):
        pool=[item('a',1)]
        for output in [[item('x',1)], [pool[0],pool[0]], [{**pool[0],'text':'changed'}]]:
            with self.assertRaises(ValueError):select_ranking(pool,output,limit=1)
        with self.assertRaises(ValueError):select_ranking([{'candidate_id':'x'}],None,limit=1)

    def test_same_version_table_only_one_slot_other_objects_and_docs_preserved(self):
        pool=[item(i,10-i,'t') for i in range(4)] + [item('para',1),item('version',1,'t',version='p2'),item('other',1,'t',doc='other')]
        docs=[{'source_document_id':'d'},{'source_document_id':'other'}]
        got=admit_objects(pool,docs)
        self.assertEqual([v['candidate_id'] for v in got],['0','other','para','version'])
        self.assertEqual(got[0]['text'],pool[0]['text'])

    def test_actual_budget_lookup_excludes_actions_bytes_and_deadline(self):
        for b,end,expected in [(ReadingBudget(max_actions=3),time.monotonic()+60,True),
                (ReadingBudget(max_actions=3,action_count=3),time.monotonic()+60,False),
                (ReadingBudget(max_total_bytes=10,consumed_bytes=10),time.monotonic()+60,False),
                (ReadingBudget(),time.monotonic()-1,False)]:
            before=vars(b).copy()
            self.assertEqual(lookup_capacity(b,end,supplemented=False,call_index=0)[0],expected)
            self.assertEqual(vars(b),before)
        self.assertEqual(query_key(' A   B '),query_key('a b'))

    def test_frozen_new_policy_and_old_object_unchanged(self):
        new=freeze(question='原问题',actor='u',session_id='s',context={},history=[],scope={})
        self.assertEqual(new['retrieval_policy'],VERSION);validate_frozen(new)
        old=copy.deepcopy(new);old.pop('retrieval_policy');old.pop('parent_sibling_policy');old.pop('caption_navigation_policy');old.pop('hash');old['hash']=digest(old)
        before=copy.deepcopy(old);validate_frozen(old);self.assertEqual(old,before)
        for value in ['future',{},True]:
            bad=copy.deepcopy(new);bad['retrieval_policy']=value;bad.pop('hash');bad['hash']=digest(bad)
            with self.assertRaises((ValueError,TypeError)):validate_frozen(bad)

    def test_source_qa_allowlist_requires_switch_and_user_identity(self):
        for enabled, allowlist, actor, expected in (
            (True, ('*',), 'member', True),
            (True, ('operator', '*'), 'viewer', True),
            (True, (), 'member', False),
            (True, ('member',), 'member', True),
            (True, ('member',), 'admin', False),
            (True, ('mem*',), 'member', False),
            (False, ('*',), 'member', False),
            (True, ('*',), None, False),
            (True, ('*',), '', False),
            (True, ('*',), '  ', False),
        ):
            with self.subTest(enabled=enabled, allowlist=allowlist, actor=actor):
                settings = SimpleNamespace(source_qa_enabled=enabled, source_qa_allowed_user_ids=allowlist)
                self.assertEqual(enabled_for_user(settings, actor), expected)

    def test_actual_degradation_notice_does_not_override_answer_judgment(self):
        common=dict(version='source-qa/v2',turn_id='t',result={'status':'success','completeness':'answered'},sources={})
        normal=display_result(**common,traces=[{'retrieval':{'ranking_degraded':False}}])
        self.assertNotIn('retrieval_notice',normal['display'])
        v=display_result(**common,traces=[{'retrieval':{'ranking_degraded':True}}])
        self.assertEqual(v['completeness'],'answered')
        self.assertEqual(v['display']['retrieval_notice']['origin'],'host')
        self.assertEqual(v['display']['verification'],'not_performed')

if __name__=='__main__':unittest.main()
