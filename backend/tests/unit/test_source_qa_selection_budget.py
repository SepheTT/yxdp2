"""Source QA delivery regressions; database/model substitutes are explicit."""
import time
import json
from pathlib import Path
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

from app.services import source_qa_retrieval_policy as policy, source_qa_service as qa
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_contract import freeze, digest, validate_frozen
from backend.tests.unit.test_source_qa_retrieval import item


class SelectionBudgetTests(unittest.TestCase):
    def test_captured_pool_reproduces_cutoff_loss_and_restores_target(self):
        fixture = json.loads((Path(__file__).parents[1] / 'fixtures' /
            'source_qa_evidence_selection_20260928.json').read_text())
        pool = fixture['candidates']
        documents = [{'source_document_id': d} for d in dict.fromkeys(c['doc_id'] for c in pool)]
        for version, expected in [('source-qa-retrieval/v2', False), (policy.VERSION, True)]:
            selected, _, basis = policy.select_ranking(pool, None, limit=12,
                query=fixture['question'], reason='retrieval_degraded', policy_version=version)
            admitted = policy.admit_objects(selected, documents, rank_documents=True, ranking_basis=basis)
            self.assertEqual(fixture['target_chunk'] in [c['chunk_id'] for c in admitted], expected)
        # No lexical-prefix ordering in the degraded selector: the same frozen
        # scores produce the same candidates for a paraphrase of the question.
        reordered, _, _ = policy.select_ranking(pool, None, limit=12,
            query='急性胆道感染在不同严重程度下的抗菌药物疗程有何建议？',
            reason='retrieval_degraded', policy_version=policy.VERSION)
        self.assertEqual([c['chunk_id'] for c in selected], [c['chunk_id'] for c in reordered])

    def test_cancelled_phase_preserves_consumption_and_original_limits(self):
        budget = ReadingBudget(max_actions=3, max_total_bytes=24000)
        def cancelled(frozen, query, phase, *args, **kwargs):
            phase.begin()
            phase.consume(100, per_call_remaining=100)
            raise ValueError('cancelled')
        with patch.object(qa, '_retrieve', side_effect=cancelled):
            with self.assertRaisesRegex(ValueError, 'cancelled'):
                qa.retrieve({'retrieval_policy': policy.VERSION}, 'q', budget,
                            time.monotonic()+60, lambda:None)
        self.assertEqual(vars(budget), dict(max_actions=3, max_total_bytes=24000,
                                          action_count=1, consumed_bytes=100))

    def test_degraded_top_objects_survive_document_rotation(self):
        pool = [item('A1', 1, doc='A'), item('A2', .99, doc='A'),
                item('A3', .98, doc='A')]
        pool += [item(doc+'1', score, doc=doc)
                 for doc, score in zip('BCDE', [.3, .2, .1, .05])]
        audit = {}
        selected, _, basis = policy.select_ranking(pool, None, limit=12,
            query='器材借用条件', reason='retrieval_degraded', audit=audit,
            policy_version=policy.VERSION)
        got = policy.admit_objects(selected, [{'source_document_id': d} for d in 'ABCDE'],
            rank_documents=True, ranking_basis=basis)
        self.assertEqual([c['candidate_id'] for c in got], ['A1', 'A2', 'A3', 'B1', 'C1'])
        self.assertEqual(audit['final_ids'], [c['candidate_id'] for c in selected])

    def run_read(self, *, policy_version=None, supplement=False, budget=None, previous=(), heavy=False,
                 legacy_caption=False):
        docs = [{'source_document_id': d} for d in 'ABC']
        frozen = freeze(question='设备借用条件', actor='u', session_id='s',
                        context={'documents': docs}, history=[], scope={})
        if policy_version:
            frozen['retrieval_policy'] = policy_version
            if policy_version != policy.VERSION:
                frozen.pop('caption_navigation_policy')
            frozen['hash'] = digest({k:v for k,v in frozen.items() if k != 'hash'})
            validate_frozen(frozen)
        if legacy_caption:
            frozen.pop('caption_navigation_policy', None)
            frozen['hash'] = digest({k:v for k,v in frozen.items() if k != 'hash'})
            validate_frozen(frozen)
        candidates = [item(d, 1-i/10, doc=d) for i,d in enumerate('ABC')]
        if heavy:
            candidates[0]['text'] = 'x' * 22000
        meta = {'retrieval_status': 'degraded', 'ranking_basis': 'gateway_base_relevance'}
        budget = budget or ReadingBudget(max_actions=3, max_total_bytes=24000)
        read_docs = []
        def read(**kw):
            b = kw['budget']; b.begin()
            read_docs.append(kw['context']['source_document_id'])
            units = []
            for c in kw['candidates']:
                size = len(c['text'].encode())
                if size <= b.remaining_bytes:
                    b.consume(size, per_call_remaining=b.remaining_bytes)
                    units.append(c)
            return {'citeable_units': units, 'navigate_table_captions': kw.get('navigate_table_captions', False)}
        with ExitStack() as stack:
            for target, kwargs in [
                ('app.services.source_qa_service.get_conn', {'return_value': MagicMock()}),
                ('app.services.document_retrieval_gateway._deadline_connection', {'side_effect': lambda c,b:c}),
                ('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs', {'return_value': ({},{})}),
                ('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates', {'return_value': (candidates,meta)}),
                ('app.services.document_source_reading_service.revalidate_query_candidates_before_model', {'side_effect': lambda c,**kw:kw['candidates']}),
                ('app.services.document_source_reading_service.prepare_small_document_query_read', {'return_value': None}),
                ('app.services.document_source_reading_service.prepare_query_read', {'side_effect': read}),
                ('app.services.document_source_reading_service.read_bound_parent_siblings', {'return_value': {'citeable_units': [], 'unread_siblings': []}}),
            ]:
                stack.enter_context(patch(target, **kwargs))
            kwargs = {'supplement': True} if supplement else {}
            units, trace = qa.retrieve(frozen, frozen['question'], budget, time.monotonic()+60,
                                      lambda:None, previous, **kwargs)
        return budget, units, trace, read_docs

    def test_initial_read_preserves_real_lookup_capacity(self):
        budget, units, trace, docs = self.run_read()
        self.assertEqual(docs, ['A', 'B'])
        self.assertEqual(budget.action_count, 2)
        self.assertTrue(policy.lookup_capacity(budget, time.monotonic()+60,
                                              supplemented=False, call_index=0)[0])
        self.assertTrue(trace['retrieval']['unread_admitted'])

    def test_caption_navigation_is_opted_in_only_by_frozen_policy(self):
        for legacy, enabled in [(False, True), (True, False)]:
            with self.subTest(legacy=legacy):
                _, _, trace, _ = self.run_read(legacy_caption=legacy)
                self.assertEqual([r['navigate_table_captions'] for r in trace['reads']
                                  if 'navigate_table_captions' in r], [enabled, enabled])

    def test_initial_read_preserves_bytes_too(self):
        budget, units, trace, _ = self.run_read(heavy=True)
        self.assertGreaterEqual(budget.remaining_bytes, 4096)
        self.assertEqual(budget.max_total_bytes, 24000)
        self.assertEqual(budget.max_actions, 3)

    def test_supplement_spends_reserved_action_on_unread_candidate(self):
        budget, units, _, _ = self.run_read()
        budget, extra, trace, docs = self.run_read(supplement=True, budget=budget, previous=units)
        self.assertEqual(docs, ['C'])
        self.assertEqual([u['chunk_id'] for u in extra], ['C'])
        self.assertEqual(budget.action_count, 3)
        self.assertFalse(policy.lookup_capacity(budget, time.monotonic()+60,
                                               supplemented=True, call_index=1)[0])

    def test_frozen_v2_keeps_its_original_reading_behavior(self):
        budget, _, _, docs = self.run_read(policy_version='source-qa-retrieval/v2')
        self.assertEqual(docs, ['A', 'B', 'C'])
        self.assertEqual(budget.action_count, 3)
        self.assertEqual(policy.retrieval_query('新问题', [{'role':'user', 'content':'旧问题'}],
                                               'source-qa-retrieval/v2'), '新问题')


if __name__ == '__main__':
    unittest.main()
