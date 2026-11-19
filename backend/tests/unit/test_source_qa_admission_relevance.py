"""Complete source-QA ranking must survive bounded object admission."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import source_qa_retrieval_policy as policy
from app.services.source_qa_contract import freeze, validate_frozen, digest
from backend.tests.unit.test_source_qa_retrieval import item


def scored_pool():
    pool = [item(str(i), .5, doc='direct' if i < 3 else 'other') for i in range(16)]
    ranked = [{**c, '_rerank_score': 1 - i / 100} for i, c in enumerate(pool)]
    return pool, ranked


class AdmissionRelevanceTests(unittest.TestCase):
    def test_complete_top_three_survive_more_than_five_reserves(self):
        pool, ranked = scored_pool()
        def reserve_heavy(query, view, limit, *, selection_audit, **kwargs):
            selected = view[8:16] + view[:4]
            selection_audit['reserves'] = [
                {'candidate_id': c['candidate_id'], 'reason': 'structural_query_signal'}
                for c in selected[:8]]
            selection_audit['final_ids'] = [c['candidate_id'] for c in selected]
            return selected
        with patch('app.services.document_retrieval_gateway.rank_validated_candidates', reserve_heavy):
            old, _, old_basis = policy.select_ranking(pool, ranked, limit=12,
                query='器材借用条件', common_reserves=True, audit={},
                qualified_reserves=True, policy_version=policy.LEGACY_VERSION)
            audit = {}
            selected, _, basis = policy.select_ranking(
                pool, ranked, limit=12, query='器材借用条件', common_reserves=True,
                audit=audit, qualified_reserves=True, policy_version=policy.VERSION)
        old_admitted = policy.admit_objects(old,
            [{'source_document_id': 'direct'}, {'source_document_id': 'other'}],
            rank_documents=True, ranking_basis=old_basis)
        self.assertNotEqual([c['candidate_id'] for c in old_admitted[:3]], ['0', '1', '2'])
        admitted = policy.admit_objects(
            selected, [{'source_document_id': 'direct'}, {'source_document_id': 'other'}],
            rank_documents=True, ranking_basis=basis, selection_audit=audit)
        self.assertEqual([c['candidate_id'] for c in admitted[:3]], ['0', '1', '2'])
        self.assertEqual(len(admitted), 5)
        self.assertTrue(all(int(c['candidate_id']) < 12 for c in admitted))

    def test_new_frozen_policy_does_not_reinterpret_old_request(self):
        frozen = freeze(question='新问题', actor='u', session_id='s', context={}, history=[], scope={})
        self.assertEqual(frozen['retrieval_policy'], policy.VERSION)
        legacy = dict(frozen, retrieval_policy=policy.LEGACY_VERSION)
        legacy.pop('caption_navigation_policy')
        legacy.pop('hash')
        legacy['hash'] = digest(legacy)
        validate_frozen(legacy)
        validate_frozen(frozen)

    def test_history_is_added_only_for_referential_followups(self):
        self.assertFalse(policy.needs_previous_question('成人CAP抗感染疗程是多少？'))
        self.assertFalse(policy.needs_previous_question('65岁以上成人CAP应该如何治疗？'))
        self.assertFalse(policy.needs_previous_question('其他指南是否因此变化？'))
        self.assertFalse(policy.needs_previous_question('其它指南是否包含同类内容？'))
        self.assertFalse(policy.needs_previous_question('成人CAP抗感染疗程是多少呢？'))
        self.assertTrue(policy.needs_previous_question('它的剂量呢'))
        self.assertTrue(policy.needs_previous_question('上述情况怎么处理'))
        self.assertTrue(policy.needs_previous_question('那儿童呢'))
        self.assertTrue(policy.needs_previous_question('这怎么处理？'))
        history = [{'role':'user', 'content':'先前疗程是什么？'},
                   {'role':'assistant', 'content':'旧回答不是证据。'}]
        self.assertEqual(policy.retrieval_query('重症诊断标准是什么？', history, policy.VERSION),
                         '重症诊断标准是什么？')
        self.assertEqual(policy.retrieval_query('它的剂量呢', history, policy.VERSION),
                         '先前疗程是什么？\n它的剂量呢')
        self.assertEqual(policy.retrieval_query('重症诊断标准是什么？', history, policy.LEGACY_VERSION),
                         '先前疗程是什么？\n重症诊断标准是什么？')

    def test_degraded_and_table_dedup_stay_bounded(self):
        pool, ranked = scored_pool()
        selected, _, basis = policy.select_ranking(
            pool, ranked[:1], limit=12, query='器材借用条件', common_reserves=True,
            policy_version=policy.VERSION)
        self.assertEqual(basis, 'gateway_base_relevance_v3')
        table = [item(str(i), 1-i/10, table='t') for i in range(4)]
        table.extend(item(str(i), 1-i/10) for i in range(4, 8))
        ranked_table = [{**c, '_rerank_score': 1-i/10} for i,c in enumerate(table)]
        selected, _, basis = policy.select_ranking(table, ranked_table, limit=8,
            query='器材借用条件', common_reserves=True, policy_version=policy.VERSION)
        admitted = policy.admit_objects(selected, [{'source_document_id':'d'}],
            ranking_basis=basis)
        self.assertEqual([c['candidate_id'] for c in admitted[:3]], ['0', '4', '5'])

    def test_each_existing_reserve_reason_only_breaks_a_close_score_tie(self):
        candidates = [item(str(i), .5, doc='first' if i != 4 else 'second') for i in range(6)]
        for i, candidate in enumerate(candidates):
            candidate['_rerank_score'] = 1 - i * .01
        documents = [{'source_document_id':'first'}, {'source_document_id':'second'}]
        for reason in ('named_source', 'query_dimension', 'structural_query_signal',
                       'document_query_diversity'):
            with self.subTest(reason=reason):
                audit = {'raw_ranking': [dict(candidate_id=c['candidate_id']) for c in candidates],
                         'reserves': [dict(candidate_id='4', reason=reason)]}
                got = policy.admit_objects(candidates, documents,
                    ranking_basis='complete_cross_encoder_common_reserves_relevance',
                    selection_audit=audit)
                self.assertEqual([c['candidate_id'] for c in got], ['0', '1', '2', '4', '3'])
        without_reserves = {'raw_ranking': [dict(candidate_id=c['candidate_id']) for c in candidates],
                            'reserves': []}
        fair = policy.admit_objects(candidates, documents,
            ranking_basis='complete_cross_encoder_common_reserves_relevance',
            selection_audit=without_reserves)
        self.assertEqual([c['candidate_id'] for c in fair], ['0', '1', '2', '4', '3'])
        candidates[4]['_rerank_score'] = .2
        audit = {'raw_ranking': [dict(candidate_id=c['candidate_id']) for c in candidates],
                 'reserves': [dict(candidate_id='4', reason='named_source')]}
        got = policy.admit_objects(candidates, documents,
            ranking_basis='complete_cross_encoder_common_reserves_relevance', selection_audit=audit)
        self.assertNotIn('4', [c['candidate_id'] for c in got])

    def test_last_slot_can_read_qualified_structure_from_another_document(self):
        candidates = [item(str(i), .5, doc='first' if i < 6 else 'second') for i in range(9)]
        for candidate, score in zip(candidates, (.989, .982, .975, .971, .966, .955, .924, .677, .665)):
            candidate['_rerank_score'] = score
        documents = [{'source_document_id': doc} for doc in ('first', 'second')]
        audit = {'raw_ranking': [{'candidate_id': c['candidate_id']} for c in candidates],
                 'reserves': [{'candidate_id': '5', 'reason': 'query_dimension'},
                              {'candidate_id': '8', 'reason': 'structural_query_signal'},
                              {'candidate_id': '7', 'reason': 'structural_query_signal'}],
                 'gateway_final_ids': ['5', '8', '7', '6', '1']}

        def picked(audit, *, enabled=True, candidates=candidates):
            return [c['candidate_id'] for c in policy.admit_objects(candidates, documents,
                ranking_basis='complete_cross_encoder_common_reserves_relevance',
                selection_audit=audit, cross_document_read=enabled)]

        self.assertEqual(picked(audit), ['0', '1', '2', '5', '8'])
        self.assertEqual(picked(audit, enabled=False), ['0', '1', '2', '5', '3'])
        self.assertEqual(picked({**audit, 'gateway_named_source': True}), ['0', '1', '2', '5', '3'])
        self.assertEqual(picked({**audit, 'reserves': audit['reserves'][:1]}), ['0', '1', '2', '5', '3'])
        self.assertEqual(picked({**audit, 'gateway_final_ids': ['3', '8', '7', '6', '1']}), ['0', '1', '2', '5', '3'])
        second_doc_in_top_three = [*candidates[:2], {**candidates[2], 'doc_id': 'second'}, *candidates[3:]]
        self.assertEqual(picked(audit, candidates=second_doc_in_top_three), ['0', '1', '2', '5', '3'])

    def test_gateway_retains_named_source_signal_outside_final_candidates(self):
        pool, ranked = scored_pool()
        def named_candidate(query, view, limit, *, selection_audit, **kwargs):
            selection_audit['reserves'] = [{'candidate_id': '15', 'reason': 'named_source'}]
            selection_audit['final_ids'] = ['15']
            return [view[15]]
        with patch('app.services.document_retrieval_gateway.rank_validated_candidates', named_candidate):
            audit = {}
            policy.select_ranking(pool, ranked, limit=12, query='某资料的器材借用条件',
                common_reserves=True, audit=audit, qualified_reserves=True, policy_version=policy.VERSION)
        self.assertNotIn('15', audit['final_ids'])
        self.assertEqual(audit['reserves'], [])
        self.assertTrue(audit['gateway_named_source'])

    def test_cross_document_read_is_frozen_independently_of_probe_reuse(self):
        request = dict(question='器材借用条件', actor='u', session_id='s', context={}, history=[], scope={})
        for reuse in (False, True):
            with self.subTest(reuse_probe=reuse):
                with patch('app.core.config.get_settings', return_value=SimpleNamespace(reranker_reuse_probe_enabled=reuse)):
                    old = freeze(**request)
                    new = freeze(**request, cross_document_read=True)
                self.assertNotIn('cross_document_read_policy', old)
                self.assertEqual(new['cross_document_read_policy'], policy.CROSS_DOCUMENT_READ_POLICY)
                self.assertEqual("ranking_execution" in new, reuse)
                with patch('app.core.config.get_settings', side_effect=AssertionError('must not reread switch')):
                    validate_frozen(old)
                    validate_frozen(new)
        invalid = {**new, 'ranking_execution': {"version": policy.LEGACY_COMBINED_POLICY, "reuse_probe": True}}
        invalid.pop('hash')
        with self.assertRaisesRegex(ValueError, 'source_qa_cross_document_read_policy_invalid'):
            validate_frozen({**invalid, 'hash': digest(invalid)})


if __name__ == '__main__':
    unittest.main()
