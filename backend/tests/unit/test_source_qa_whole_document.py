"""A question about one or two specific documents reads each whole when it fits the budget."""
import copy
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from app.services import document_source_reading_service as reading, source_qa_contract as contract, source_qa_service as qa
from app.services.document_source_reading_service import ReadingBudget
from backend.tests.unit.test_document_source_reading_service import _candidate, _context, _query_meta, _resolver, _row


def candidate(i, doc):
    return dict(candidate_id=i, chunk_id=i, doc_id=doc, parse_run_id='p', projection_id='v',
                source_type='paragraph', structural_ref={}, text='禁忌', retrieval_scores={'hybrid': 1})


class WholeDocumentRetrieveTests(unittest.TestCase):
    def freeze(self, docs):
        frozen = contract.freeze(question='禁忌有哪些？', actor='u', session_id='s',
                               context={'documents': [{'source_document_id': d} for d in docs]}, history=[], scope={})
        frozen.pop('whole_document_scope_policy')  # Historical per-document path.
        return frozen

    def retrieve(self, frozen, pool, previously_read=(), check_execution=lambda: None):
        calls = []

        def small(conn, **kw):
            calls.append((kw['context']['source_document_id'], kw.get('max_units'), kw.get('max_bytes')))
            return None

        def read(**kw):
            kw['budget'].action_count += 1
            return {'citeable_units': kw['candidates'], 'status': 'ok'}
        with patch.object(qa, 'get_conn', return_value=MagicMock()), \
             patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs', return_value=({}, {})), \
             patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates', return_value=(pool, {'retrieval_status': 'complete'})), \
             patch('app.services.document_source_reading_service.revalidate_query_candidates_before_model', side_effect=lambda conn, **kw: kw['candidates']), \
             patch('app.services.document_source_reading_service.prepare_small_document_query_read', side_effect=small), \
             patch('app.services.document_source_reading_service.prepare_query_read', side_effect=read), \
             patch('app.services.document_source_reading_service.read_bound_parent_siblings', return_value={'citeable_units': [], 'unread_siblings': []}):
            qa.retrieve(frozen, frozen['question'], ReadingBudget(), time.monotonic() + 30, check_execution,
                        previously_read=previously_read)
        return calls

    def test_one_or_two_documents_get_a_whole_read_share_of_the_budget(self):
        frozen = self.freeze(['label'])
        self.assertEqual(contract.WHOLE_DOCUMENT_POLICY, frozen['whole_document_policy'])
        # The initial phase keeps the supplement reserve (4096 bytes) out of reach.
        phase = reading.MAX_TURN_BYTES - 4096
        self.assertEqual([('label', qa.WHOLE_DOCUMENT_MAX_UNITS, phase)],
                         self.retrieve(frozen, [candidate('a', 'label')]))
        calls = self.retrieve(self.freeze(['x', 'y']), [candidate('a', 'x'), candidate('b', 'y')])
        self.assertEqual({(d, qa.WHOLE_DOCUMENT_MAX_UNITS, phase // 2) for d in 'xy'}, set(calls))

    def test_wider_scope_keeps_the_ordinary_small_document_rule(self):
        calls = self.retrieve(self.freeze(['x', 'y', 'z']), [candidate('a', 'x')])
        self.assertEqual([('x', None, None)], calls)

    def test_scope_without_candidates_does_not_add_checkpoints(self):
        docs = [f'doc-{i}' for i in range(300)]
        frozen = contract.freeze(question='有哪些禁忌？', actor='u', session_id='s',
                                 context={'documents': [{'source_document_id': d} for d in docs]},
                                 history=[], scope={})
        check_execution = Mock()
        self.assertEqual([('doc-0', None, None)],
                         self.retrieve(frozen, [candidate('a', 'doc-0')], check_execution=check_execution))
        # One check before retrieval and one on either side of the sole read.
        self.assertEqual(3, check_execution.call_count)

    def test_cancelled_after_retrieval_stops_before_reading_candidate(self):
        frozen = self.freeze(['x', 'y', 'z'])
        check_execution = Mock(side_effect=[None, ValueError('source_qa_cancelled_or_expired')])
        with patch.object(qa, 'get_conn', return_value=MagicMock()), \
             patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs', return_value=({}, {})), \
             patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',
                   return_value=([candidate('a', 'x')], {'retrieval_status': 'complete'})), \
             patch.object(reading, 'revalidate_query_candidates_before_model') as revalidate, \
             patch.object(reading, 'prepare_small_document_query_read') as small_read, \
             patch.object(reading, 'prepare_query_read') as query_read:
            with self.assertRaisesRegex(ValueError, '^source_qa_cancelled_or_expired$'):
                qa.retrieve(frozen, frozen['question'], ReadingBudget(), time.monotonic() + 30, check_execution)
        revalidate.assert_not_called()
        small_read.assert_not_called()
        query_read.assert_not_called()

    def budget_spent_trace(self, docs, pool, targets=None):
        context = {'documents': [{'source_document_id': d, 'document_title': f'{d}-某某药业有限公司-规格说明书.pdf'}
                                 for d in docs]}
        if targets:
            context['delivery_requirement'] = {'target_document_ids': targets}
        frozen = contract.freeze(question='下一步如何用药？', actor='u', session_id='s',
                                 context=context, history=[], scope={})

        def read(**kw):
            kw['budget'].action_count += 1
            return {'citeable_units': kw['candidates'], 'status': 'ok'}
        with patch.object(qa, 'get_conn', return_value=MagicMock()), \
             patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs', return_value=({}, {})), \
             patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates', return_value=(pool, {'retrieval_status': 'complete'})), \
             patch('app.services.document_source_reading_service.revalidate_query_candidates_before_model', side_effect=lambda conn, **kw: kw['candidates']), \
             patch('app.services.document_source_reading_service.prepare_small_document_query_read', return_value=None), \
             patch('app.services.document_source_reading_service.prepare_query_read', side_effect=read), \
             patch('app.services.document_source_reading_service.read_bound_parent_siblings', return_value={'citeable_units': [], 'unread_siblings': []}):
            _, trace = qa.retrieve(frozen, frozen['question'], ReadingBudget(max_actions=2),
                                   time.monotonic() + 30, lambda: None)
        return frozen, trace

    def test_spent_budget_lists_only_documents_retrieval_selected_as_unread(self):
        # 2026-11-10 middle machine: a library-wide turn ran out of reading
        # budget and listed all 1334 never-selected documents as unread; that
        # list alone (191KB) overflowed the 96KB model input on every question.
        from app.services.runtime_limit_visibility import source_qa_unread_documents
        docs = [f'doc-{i}' for i in range(1400)]
        frozen, trace = self.budget_spent_trace(docs, [candidate('a', 'doc-0'), candidate('b', 'doc-1')])
        spent = [d['document_id'] for d in trace['whole_document']
                 if d['rejection_reason'] == 'not_attempted:reading_budget_exhausted']
        self.assertEqual(['doc-0', 'doc-1'], spent)
        self.assertEqual(1, trace['phase_budget']['action_count'])
        self.assertEqual({'doc-0', 'doc-1'}, {d['document_id'] for d in source_qa_unread_documents(frozen, [trace])})
        _, input_bytes = qa.generation_messages(frozen, {}, [trace], None, False)
        self.assertLess(input_bytes, frozen['max_input_bytes'])

    def test_spent_budget_still_lists_every_explicit_target_as_unread(self):
        frozen, trace = self.budget_spent_trace(['x', 'y', 'z'], [candidate('a', 'x'), candidate('b', 'y')],
                                                targets=['x', 'y', 'z'])
        attempted = {d['document_id'] for d in trace['whole_document'] if d['attempted']}
        spent = {d['document_id'] for d in trace['whole_document']
                 if d['rejection_reason'] == 'not_attempted:reading_budget_exhausted'}
        self.assertEqual({'x', 'y', 'z'} - attempted, spent)

    def test_legacy_freeze_and_supplement_reads_are_unchanged(self):
        legacy = self.freeze(['label'])
        legacy.pop('whole_document_policy')
        self.assertEqual([('label', None, None)], self.retrieve(legacy, [candidate('a', 'label')]))
        self.assertEqual([('label', None, None)], self.retrieve(
            self.freeze(['label']), [candidate('b', 'label')], previously_read=[{'doc_id': 'label', 'chunk_id': 'a'}]))


class WholeDocumentReadTests(unittest.TestCase):
    def read(self, rows, **caps):
        question = '禁忌'
        found = _candidate('命中的段落')
        budget = ReadingBudget()
        result = reading.prepare_small_document_query_read(
            object(), question=question, candidates=[found], retrieval_meta=_query_meta(question, [found]),
            context=_context(), authorization_context=SimpleNamespace(session_id='session-1'), budget=budget,
            resolve_fn=_resolver, fetch_fn=lambda *_args: copy.deepcopy(rows), **caps)
        return result, budget

    def test_wider_caps_deliver_every_unit_in_reading_order_or_nothing(self):
        rows = [_row(chunk_id=f'chunk-{i}', text=f'第{i}条。', page_no=1, chunk_order=i) for i in range(20)]
        self.assertIsNone(self.read(rows)[0])
        result, budget = self.read(rows, max_units=600, max_bytes=24_000)
        self.assertEqual([f'第{i}条。' for i in range(20)], [u['text'] for u in result['citeable_units']])
        self.assertEqual(1, budget.action_count)
        result, budget = self.read(rows, max_units=600, max_bytes=40)
        self.assertIsNone(result)
        self.assertEqual(0, budget.consumed_bytes)


if __name__ == '__main__':
    unittest.main()


class SearchCopyWhitespaceTests(unittest.TestCase):
    def test_only_edge_whitespace_with_the_same_hash_is_reconciled(self):
        canonical = {'text': '成人一次0.9g。\n', 'evidence_text_hash': 'h', 'projection_evidence_text': '成人一次0.9g。\n'}
        fixed = reading._search_copy_as_canonical({'text': '成人一次0.9g。', 'evidence_text_hash': 'h'}, canonical)
        self.assertEqual('成人一次0.9g。\n', fixed['text'])
        for changed in [{'text': '成人一次1.8g。', 'evidence_text_hash': 'h'},
                        {'text': '成人一次0.9g。', 'evidence_text_hash': 'other'}]:
            with self.subTest(changed=changed):
                self.assertIs(changed, reading._search_copy_as_canonical(changed, canonical))


class WholeDocumentPagingTests(unittest.TestCase):
    def test_browse_pages_of_nine_are_read_to_the_end(self):
        rows = [_row(chunk_id=f'chunk-{i}', text=f'第{i}条。', page_no=1, chunk_order=i) for i in range(20)]

        def browse(conn, *, resolved_scope, exact_scope, after_chunk_order, limit):
            return copy.deepcopy([r for r in rows if r['chunk_order'] > after_chunk_order][:min(limit, 9)])
        question, found = '禁忌', _candidate('命中的段落')
        for caps, expected in [({'max_units': 600, 'max_bytes': 24_000}, 20), ({'max_units': 15, 'max_bytes': 24_000}, None), ({}, None)]:
            with self.subTest(caps=caps), patch('app.services.document_retrieval_gateway.browse_canonical_children', side_effect=browse):
                result = reading.prepare_small_document_query_read(
                    object(), question=question, candidates=[found], retrieval_meta=_query_meta(question, [found]),
                    context=_context(), authorization_context=SimpleNamespace(session_id='session-1'),
                    budget=ReadingBudget(), resolve_fn=_resolver, **caps)
                self.assertEqual(expected, len(result['citeable_units']) if result else None)


class WholeDocumentUnsupportedUnitTests(unittest.TestCase):
    def test_uncitable_units_are_skipped_and_reported_only_in_a_widened_read(self):
        rows = [_row(chunk_id=f'chunk-{i}', text=f'第{i}条。', page_no=1, chunk_order=i) for i in range(3)]
        rows.insert(1, _row(chunk_id='note', text='表注：……', page_no=1, chunk_order=10, source_unit_type='table_footnote'))
        for i, row in enumerate(rows):
            row['chunk_order'] = i
        question, found = '禁忌', _candidate('命中的段落')

        def read(**caps):
            return reading.prepare_small_document_query_read(
                object(), question=question, candidates=[found], retrieval_meta=_query_meta(question, [found]),
                context=_context(), authorization_context=SimpleNamespace(session_id='session-1'), budget=ReadingBudget(),
                resolve_fn=_resolver, fetch_fn=lambda *_args: copy.deepcopy(rows), **caps)
        self.assertIsNone(read())
        result = read(max_units=600, max_bytes=24_000)
        self.assertEqual(['第0条。', '第1条。', '第2条。'], [u['text'] for u in result['citeable_units']])
        self.assertEqual(('document_supported_units', 1, False),
                         (result['status'], result['unsupported_unit_count'], result['small_document_full_read']))


class WholeDocumentBudgetTests(unittest.TestCase):
    def frozen(self, docs, targets=None):
        context = {'documents': [{'source_document_id': d} for d in docs]}
        if targets is not None:
            context['delivery_requirement'] = {'target_document_ids': targets}
        return contract.freeze(question='禁忌？', actor='u', session_id='s', context=context, history=[], scope={})

    def test_new_generic_and_unproven_targets_keep_the_ordinary_budget(self):
        for docs, targets in [(['a'], None), (['a', 'b', 'c'], None), (['a', 'b', 'c'], ['b'])]:
            with self.subTest(docs=docs, targets=targets):
                frozen = self.frozen(docs, targets)
                self.assertFalse(qa.whole_document_scope(frozen))
                self.assertEqual(96000, qa.input_limit(frozen))

    def test_only_a_complete_target_receipt_earns_the_larger_input_ceiling(self):
        frozen = self.frozen(['a', 'b', 'c'], ['a', 'b', 'c'])
        complete = [{'whole_document': [dict(document_id=d, fallback_path='whole_document', rejection_reason=None)
            for d in 'abc']}]
        self.assertTrue(qa.whole_document_scope(frozen, complete))
        self.assertEqual(contract.WHOLE_DOCUMENT_MAX_INPUT_BYTES, qa.input_limit(frozen, complete))
        partial = copy.deepcopy(complete)
        partial[0]['whole_document'][-1]['fallback_path'] = 'target_sections_existing_query_read'
        self.assertFalse(qa.whole_document_scope(frozen, partial))
        self.assertEqual(96000, qa.input_limit(frozen, partial))
        generic = self.frozen(['a', 'b', 'c'])
        self.assertEqual(96000, qa.input_limit(generic, complete))
        for bad in [10 ** 7, '220000', 1000]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                contract.validate_frozen(dict(frozen, whole_document_max_input_bytes=bad))

    def test_old_frozen_one_or_two_document_budgets_and_hashes_are_unchanged(self):
        for docs in [['a'], ['a', 'b'], ['a', 'b', 'c']]:
            with self.subTest(docs=docs):
                frozen = self.frozen(docs)
                frozen.pop('whole_document_scope_policy')
                frozen['hash'] = contract.digest({k:v for k,v in frozen.items() if k != 'hash'})
                saved = copy.deepcopy(frozen)
                self.assertEqual(len(docs) <= 2, qa.whole_document_scope(frozen))
                self.assertEqual(220000 if len(docs) <= 2 else 96000, qa.input_limit(frozen))
                contract.validate_frozen(frozen)
                self.assertEqual(saved, frozen)

    def test_budget_value_is_validated(self):
        frozen = self.frozen(['a'])
        contract.validate_frozen(frozen)
        for bad in [10 ** 6, '40000', 100]:
            with self.subTest(bad=bad):
                changed = dict(frozen, whole_document_max_bytes=bad)
                with self.assertRaises(ValueError):
                    contract.validate_frozen(changed)

    def test_execute_starts_new_turns_with_ordinary_credit_and_keeps_legacy_credit(self):
        import asyncio
        for count, legacy in [(1, False), (5, False), (1, True), (2, True), (5, True)]:
            with self.subTest(count=count, legacy=legacy):
                frozen = self.frozen([str(i) for i in range(count)], [str(i) for i in range(count)])
                if legacy:
                    frozen.pop('whole_document_scope_policy')
                observed = []
                def retrieve(frozen, query, budget, *args, **kwargs):
                    observed.append(budget.max_total_bytes)
                    return [], {'reads': []}
                with patch.object(qa, 'retrieve', side_effect=retrieve):
                    asyncio.run(qa.execute_source_qa(frozen, turn_id='offline', token='offline',
                        runtime_run_id='offline', checkpoint_fn=lambda *a, **kw: None,
                        finish_fn=lambda *a, **kw: None,
                        resolve_target=MagicMock(side_effect=RuntimeError('stop before model resolution'))))
                self.assertEqual([120000 if legacy and count <= 2 else 24000], observed)


class WholeDocumentInputFitTests(unittest.TestCase):
    def test_a_whole_read_that_would_overflow_the_model_input_is_not_charged(self):
        rows = [_row(chunk_id=f'chunk-{i}', text=f'第{i}条。', page_no=1, chunk_order=i) for i in range(20)]
        question, found = '禁忌', _candidate('命中的段落')
        for fits, expected in [(lambda units: False, None), (lambda units: len(units) == 20, 20)]:
            budget = ReadingBudget()
            result = reading.prepare_small_document_query_read(
                object(), question=question, candidates=[found], retrieval_meta=_query_meta(question, [found]),
                context=_context(), authorization_context=SimpleNamespace(session_id='session-1'), budget=budget,
                resolve_fn=_resolver, fetch_fn=lambda *_args: copy.deepcopy(rows), max_units=600, max_bytes=24_000, fits=fits)
            self.assertEqual(expected, len(result['citeable_units']) if result else None)
            self.assertEqual(0 if expected is None else 1, budget.action_count)

    def test_token_heavy_input_is_rejected_even_under_the_byte_ceiling(self):
        frozen = contract.freeze(question='禁忌？', actor='u', session_id='s',
                                 context={'documents': [{'source_document_id': 'd'}],
                                          'delivery_requirement': {'target_document_ids': ['d']}}, history=[], scope={})
        english = [{'role': 'user', 'content': 'x' * 200_000}]
        with patch.object(qa, 'generation_messages', return_value=(english, 200_000)):
            self.assertFalse(qa.whole_document_fits(frozen, [], 1))
        chinese = [{'role': 'user', 'content': '中' * 50_000}]
        with patch.object(qa, 'generation_messages', return_value=(chinese, 150_000)):
            self.assertTrue(qa.whole_document_fits(frozen, [], 1))

    def test_fit_is_measured_on_the_real_model_input(self):
        frozen = contract.freeze(question='禁忌？', actor='u', session_id='s',
                                 context={'documents': [{'source_document_id': 'd'}],
                                          'delivery_requirement': {'target_document_ids': ['d']}}, history=[], scope={})
        ceiling = contract.WHOLE_DOCUMENT_MAX_INPUT_BYTES
        # Byte checks only: an empty message list costs no tokens.
        with patch.object(qa, 'generation_messages', return_value=([], ceiling - 1000)):
            self.assertFalse(qa.whole_document_fits(frozen, [], 1))
        with patch.object(qa, 'generation_messages', return_value=([], ceiling // 2 - 20_000)):
            self.assertTrue(qa.whole_document_fits(frozen, [], 1))
            self.assertTrue(qa.whole_document_fits(frozen, [], 2))
        with patch.object(qa, 'generation_messages', return_value=([], ceiling // 2)):
            self.assertFalse(qa.whole_document_fits(frozen, [], 2))


class SupplementTokenGuardTests(unittest.TestCase):
    def test_supplement_into_a_whole_document_turn_respects_the_token_estimate(self):
        frozen = contract.freeze(question='禁忌？', actor='u', session_id='s',
                                 context={'documents': [{'source_document_id': 'd'}],
                                          'delivery_requirement': {'target_document_ids': ['d']}}, history=[], scope={})
        english = [{'role': 'user', 'content': 'x' * 200_000}]
        traces = [{'whole_document': [dict(document_id='d', fallback_path='whole_document', rejection_reason=None)]}]
        self.assertTrue(qa.over_input(frozen, english, 150_000, traces))
        self.assertFalse(qa.over_input(frozen, [{'role': 'user', 'content': '中' * 50_000}], 150_000, traces))
        wide = contract.freeze(question='禁忌？', actor='u', session_id='s',
                               context={'documents': [{'source_document_id': d} for d in 'abc']}, history=[], scope={})
        wide.pop('whole_document_scope_policy')
        # Historical ordinary turns keep their byte ceiling only.
        self.assertFalse(qa.over_input(wide, english, 90_000))
        self.assertTrue(qa.over_input(wide, [], 100_000))


class TotalCapacityReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json
        from pathlib import Path
        cls.fixture = json.loads((Path(__file__).parents[1] / 'fixtures/source_qa_scope_real.json').read_text())

    def retrieve_set(self, *, max_bytes=120000, max_input_bytes=220000, extra_units=0, reject_input=False,
                     generic=False, fallback=False, document_count=5):
        from contextlib import ExitStack
        from app.services.agent_composable_delivery_service import freeze_delivery_requirement
        from backend.tests.unit.test_source_qa_supplement_input_capacity import unit
        inventories = self.fixture['inventories']
        docs = [d for d in self.fixture['documents'] if d['source_document_id'] in inventories][:document_count]
        question = next(c['question'] for c in self.fixture['cases'] if c['case'] == 'G2')
        requirement = freeze_delivery_requirement(question, docs)
        if generic:
            requirement['target_document_ids'] = []
        frozen = contract.freeze(question=question, actor='u', session_id='s', history=[], scope={},
            context={'documents': docs, 'delivery_requirement': requirement})
        frozen['whole_document_max_input_bytes'] = max_input_bytes
        frozen['whole_document_max_bytes'] = max_bytes
        budget = ReadingBudget(max_total_bytes=frozen['max_read_bytes'])
        self.last_probe_calls = []
        self.last_fallback_limits = []
        pool = []
        if fallback:
            from app.services.document_version_scope_service import CanonicalDocumentScope
            for i, doc in enumerate(docs):
                row = _row(chunk_id=f'anchor-{i}', text='文' * 3000, chunk_order=0)
                exact = CanonicalDocumentScope(doc['source_document_id'], doc['parse_run_id'], doc['retrieval_projection_id'])
                candidate = reading._candidate_from_row(context=doc, exact=exact, row=row, unit_ref=f'candidate-{i}')
                candidate['retrieval_scores'] = {'hybrid': 1}
                pool.append(candidate)
        original_read = reading.prepare_small_document_query_read
        def whole(conn, **kw):
            if kw.get('source_accounting'):
                self.last_probe_calls.append(kw['context']['source_document_id'])
            doc = kw['context']
            values = inventories[doc['source_document_id']]['evidence_texts']
            if extra_units:
                values = values + ['额外单元'] * extra_units
            rows = [_row(chunk_id=f"{doc['source_document_id']}:{i}", text=t, chunk_order=i) for i,t in enumerate(values)]
            # Fixture rows retain real text, count and byte size. The reader's
            # ACL/projection adapter is synthetic; real IR hydration is replayed separately.
            from app.services.document_version_scope_service import CanonicalDocumentScope
            def resolve(conn, auth, scope):
                result = _resolver(conn, auth, scope)
                result.authoritative_doc_title = lambda _: doc['document_title']
                result.canonical_scopes = (CanonicalDocumentScope(doc['source_document_id'], doc['parse_run_id'], doc['retrieval_projection_id']),)
                return result
            return original_read(conn, **kw, resolve_fn=resolve, fetch_fn=lambda *_: copy.deepcopy(rows))
        def ordinary_read(**kw):
            budget = kw['budget']
            self.last_fallback_limits.append(budget.max_total_bytes)
            budget.begin()
            cost = sum(len(c['text'].encode()) for c in kw['candidates'])
            budget.consume(cost, per_call_remaining=budget.remaining_bytes)
            return {'citeable_units': kw['candidates'], 'status': 'complete'}
        with ExitStack() as stack:
            stack.enter_context(patch.object(qa, 'get_conn', return_value=MagicMock()))
            stack.enter_context(patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs', return_value=({}, {})))
            stack.enter_context(patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',
                return_value=(pool, _query_meta(question, pool))))
            stack.enter_context(patch.object(reading, 'prepare_small_document_query_read', side_effect=whole))
            stack.enter_context(patch.object(reading, 'revalidate_query_candidates_before_model', side_effect=lambda conn, **kw: kw['candidates']))
            stack.enter_context(patch.object(reading, 'prepare_query_read', side_effect=ordinary_read))
            stack.enter_context(patch.object(reading, 'read_bound_parent_siblings', return_value={'citeable_units': [], 'unread_siblings': []}))
            if reject_input:
                stack.enter_context(patch.object(qa, 'whole_document_fits', return_value=False))
            units, trace = qa.retrieve(frozen, question, budget, time.monotonic()+30, lambda: None)
        return frozen, budget, units, trace

    def test_five_real_labels_all_fit_and_consume_one_action_without_raising_limits(self):
        frozen, budget, units, trace = self.retrieve_set()
        self.assertEqual(540, len(units))
        self.assertEqual(120000, budget.max_total_bytes)
        self.assertEqual(220000, qa.input_limit(frozen, [trace]))
        self.assertEqual(96000, qa.input_limit(frozen))
        self.assertEqual(60009, budget.consumed_bytes)
        self.assertEqual((1, 3), (budget.action_count, budget.max_actions))
        self.assertEqual(5, len(trace['whole_document']))
        self.assertTrue(all(d['fallback_path'] == 'whole_document' for d in trace['whole_document']))
        self.assertEqual(600, qa.WHOLE_DOCUMENT_MAX_UNITS)
        self.assertEqual(85000, qa.WHOLE_DOCUMENT_MAX_INPUT_TOKENS)
        self.assertEqual({d['document_title'] for d in frozen['context']['documents']}, {u['doc_title'] for u in units})
        self.assertEqual('source-qa-total-capacity/v1', frozen['whole_document_scope_policy'])
        self.assertFalse(any(u['text'] == '额外单元' for u in units))
        import json
        sources = {}
        qa.admit_units(frozen, sources, units)
        shown = json.loads(qa.generation_messages(frozen, sources, [trace], None, False)[0][1]['content'])
        self.assertEqual({d['document_title'] for d in frozen['context']['documents']},
            {s['document_title'] for s in shown['sources'] if s.get('document_title')})

    def test_total_units_bytes_and_model_capacity_fall_back_without_charging_trial_reads(self):
        for options, reason in [({'extra_units': 20}, 'unit_count_exceeded'),
                                ({'max_bytes': 30000}, 'source_bytes_exceeded'),
                                ({'reject_input': True}, 'model_input_exceeded')]:
            with self.subTest(options=options):
                frozen, budget, units, trace = self.retrieve_set(**options)
                self.assertEqual([], units)
                self.assertEqual((0, 0), (budget.action_count, budget.consumed_bytes))
                self.assertEqual(24000, budget.max_total_bytes)
                self.assertEqual(19904, trace['phase_budget']['max_total_bytes'])
                self.assertEqual(96000, qa.input_limit(frozen, [trace]))
                self.assertTrue(all(d['rejection_reason'] == reason for d in trace['whole_document']))
                self.assertTrue(all(d['fallback_path'] != 'whole_document' for d in trace['whole_document']))
                from app.services.runtime_limit_visibility import source_qa_visibility
                messages, _ = qa.generation_messages(frozen, {}, [trace], None, False)
                self.assertIn('只能说“本次未读到”', messages[0]['content'])
                visible = source_qa_visibility(frozen, dict(traces=[trace]),
                    dict(status='success', completeness='partial'), turn_id='t')
                for doc in frozen['context']['documents']:
                    self.assertIn(doc['document_title'], messages[1]['content'])
                    self.assertIn(doc['document_title'], visible['message'])

    def test_generic_questions_never_probe_or_enlarge_any_budget(self):
        for count in [1, 2, 5]:
            with self.subTest(document_count=count):
                frozen, budget, units, trace = self.retrieve_set(generic=True, document_count=count)
                self.assertEqual([], self.last_probe_calls)
                self.assertEqual([], units)
                self.assertEqual(24000, budget.max_total_bytes)
                self.assertEqual(19904, trace['phase_budget']['max_total_bytes'])
                self.assertEqual(96000, qa.input_limit(frozen, [trace]))
                self.assertTrue(all(d['attempted'] is False for d in trace['whole_document']))

    def test_oversized_target_fallback_and_later_lookup_keep_ordinary_limits(self):
        for count in [1, 2, 5]:
            with self.subTest(document_count=count):
                frozen, budget, units, trace = self.retrieve_set(reject_input=True, fallback=True, document_count=count)
                self.assertTrue(units)
                self.assertTrue(self.last_fallback_limits)
                self.assertEqual({19904}, set(self.last_fallback_limits))
                self.assertEqual(24000, budget.max_total_bytes)
                self.assertLessEqual(budget.consumed_bytes, 19904)
                self.assertEqual(96000, qa.input_limit(frozen, [trace]))
                sources = {}
                qa.admit_units(frozen, sources, units)
                from backend.tests.unit.test_source_qa_supplement_input_capacity import unit
                too_large = unit(999, '文' * 40000)
                self.assertEqual(0, qa.admit_supplement(frozen, sources, [too_large], [trace], {}))

    def test_old_frozen_scope_and_hash_are_not_migrated(self):
        frozen = contract.freeze(question='用法？', actor='u', session_id='s', history=[], scope={},
            context={'documents': [dict(source_document_id=str(i)) for i in range(5)]})
        frozen.pop('whole_document_scope_policy')
        frozen['hash'] = contract.digest({k:v for k,v in frozen.items() if k != 'hash'})
        saved = copy.deepcopy(frozen)
        self.assertFalse(qa.whole_document_scope(frozen))
        contract.validate_frozen(frozen)
        self.assertEqual(saved, frozen)
