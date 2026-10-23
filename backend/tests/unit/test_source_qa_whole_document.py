"""A question about one or two specific documents reads each whole when it fits the budget."""
import copy
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import document_source_reading_service as reading, source_qa_contract as contract, source_qa_service as qa
from app.services.document_source_reading_service import ReadingBudget
from backend.tests.unit.test_document_source_reading_service import _candidate, _context, _query_meta, _resolver, _row


def candidate(i, doc):
    return dict(candidate_id=i, chunk_id=i, doc_id=doc, parse_run_id='p', projection_id='v',
                source_type='paragraph', structural_ref={}, text='禁忌', retrieval_scores={'hybrid': 1})


class WholeDocumentRetrieveTests(unittest.TestCase):
    def freeze(self, docs):
        return contract.freeze(question='禁忌有哪些？', actor='u', session_id='s',
                               context={'documents': [{'source_document_id': d} for d in docs]}, history=[], scope={})

    def retrieve(self, frozen, pool, previously_read=()):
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
            qa.retrieve(frozen, frozen['question'], ReadingBudget(), time.monotonic() + 30, lambda: None,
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

    def test_targeted_turns_get_the_whole_document_budget_others_do_not(self):
        self.assertTrue(qa.whole_document_scope(self.frozen(['a'])))
        self.assertTrue(qa.whole_document_scope(self.frozen(['a', 'b', 'c'], targets=['b'])))
        self.assertFalse(qa.whole_document_scope(self.frozen(['a', 'b', 'c'])))
        legacy = self.frozen(['a'])
        legacy.pop('whole_document_policy')
        self.assertFalse(qa.whole_document_scope(legacy))

    def test_targeted_turns_get_the_larger_model_input_ceiling(self):
        targeted, wide = self.frozen(['a']), self.frozen(['a', 'b', 'c'])
        self.assertEqual(contract.WHOLE_DOCUMENT_MAX_INPUT_BYTES, qa.input_limit(targeted))
        self.assertEqual(targeted['max_input_bytes'], qa.input_limit(wide))
        legacy = dict(targeted)
        legacy.pop('whole_document_max_input_bytes')
        self.assertEqual(targeted['max_input_bytes'], qa.input_limit(legacy))
        for bad in [10 ** 7, '220000', 1000]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                contract.validate_frozen(dict(targeted, whole_document_max_input_bytes=bad))

    def test_budget_value_is_validated(self):
        frozen = self.frozen(['a'])
        contract.validate_frozen(frozen)
        for bad in [10 ** 6, '40000', 100]:
            with self.subTest(bad=bad):
                changed = dict(frozen, whole_document_max_bytes=bad)
                with self.assertRaises(ValueError):
                    contract.validate_frozen(changed)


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
                                 context={'documents': [{'source_document_id': 'd'}]}, history=[], scope={})
        english = [{'role': 'user', 'content': 'x' * 200_000}]
        with patch.object(qa, 'generation_messages', return_value=(english, 200_000)):
            self.assertFalse(qa.whole_document_fits(frozen, [], 1))
        chinese = [{'role': 'user', 'content': '中' * 50_000}]
        with patch.object(qa, 'generation_messages', return_value=(chinese, 150_000)):
            self.assertTrue(qa.whole_document_fits(frozen, [], 1))

    def test_fit_is_measured_on_the_real_model_input(self):
        frozen = contract.freeze(question='禁忌？', actor='u', session_id='s',
                                 context={'documents': [{'source_document_id': 'd'}]}, history=[], scope={})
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
                                 context={'documents': [{'source_document_id': 'd'}]}, history=[], scope={})
        english = [{'role': 'user', 'content': 'x' * 200_000}]
        self.assertTrue(qa.over_input(frozen, english, 150_000))
        self.assertFalse(qa.over_input(frozen, [{'role': 'user', 'content': '中' * 50_000}], 150_000))
        wide = contract.freeze(question='禁忌？', actor='u', session_id='s',
                               context={'documents': [{'source_document_id': d} for d in 'abc']}, history=[], scope={})
        # Ordinary turns keep their byte ceiling only.
        self.assertFalse(qa.over_input(wide, english, 90_000))
        self.assertTrue(qa.over_input(wide, [], 100_000))
