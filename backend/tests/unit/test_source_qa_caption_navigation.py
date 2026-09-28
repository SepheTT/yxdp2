"""Fixed-window regressions; IR/DB fixtures are substitutes, not live evidence."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_source_reading_service as reading
from app.services import source_qa_contract as contract
from app.services import source_qa_service as qa
from backend.tests.unit.test_document_source_reading_service import (
    _medical_context, _scope, _resolver, _row, _query_meta,
)


class CaptionNavigationTests(unittest.TestCase):
    def setUp(self):
        self.context = {**_medical_context(), 'source_file_sha256': 'file-hash', 'document_ir_hash': 'ir-hash'}
        self.ir = {'ir_hash': 'ir-hash', 'source_file_sha256': 'file-hash', 'parse_run_id': 'parse-1',
                   'tables': [{'table_id': 'table-1', 'page_no': 2,
                               'caption': ['目标值推荐'], 'structure_html_hash': 'html-hash'}]}
        self.anchor = _row(chunk_id='anchor', text='糖尿病血脂管理，见表。', chunk_order=10)
        self.rows = [_row(chunk_id='intro', text='后续正文。', chunk_order=11)]
        caption = _row(chunk_id='caption', text='表题：目标值推荐', source_unit_type='unknown', chunk_order=12)
        caption['source_ref'] = {'unit_kind': 'table_caption', 'table_id': 'table-1', 'caption_index': 1,
            'serialized_evidence_kind': 'table_caption/v1', 'paired_structure_hash': 'html-hash',
            'source_unit_id': caption['source_unit_id'], 'window_count': 1, 'window_index': 1,
            'char_start': 0, 'char_end': len(caption['evidence_text'])}
        self.rows.append(caption)
        for i in range(5):
            text = '表题：目标值推荐\n' + ('糖尿病合并ASCVD：LDL-C<1.4 mmol/L' if i == 1 else f'表格行 {i}')
            row = _row(chunk_id=f'row-{i}', text=text, source_unit_type='table_row', chunk_order=13+i)
            row['structural_ref'] = {'unit_kind': 'table_row', 'table_id': 'table-1',
                                      'row_id': f'r{i}', 'structure_hydration_status': 'exact'}
            row['table_context'] = {'schema_version': 'document-table-row-context/v1',
                'rendered_text': text, 'rendered_text_hash': reading._text_hash(text),
                'target_row_id': f'r{i}', 'component_cell_ids': [f'c{i}']}
            self.rows.append(row)
        self.rows.append(_row(chunk_id='note', text='注：适用条件及危险因素。', chunk_order=18))

    def read(self, *, enabled=True, rows=None, context=None, budget=None):
        context = context or self.context
        candidate = reading._candidate_from_row(context=context, exact=_scope().canonical_scopes[0],
                                                 row=self.anchor, unit_ref='anchor')
        kwargs = {'navigate_table_captions': True} if enabled else {}
        with patch('app.services.document_retrieval_gateway.browse_canonical_children',
                   return_value=self.rows if rows is None else rows) as browse, \
             patch('app.services.document_ir_repository_service.load_document_ir_view',
                   return_value={'document_ir': self.ir}):
            result = reading.prepare_query_read(conn=None, question='目标值？', candidates=[candidate],
                retrieval_meta=_query_meta('目标值？', [candidate]), context=context,
                budget=budget or reading.ReadingBudget(), supported_source_types={'paragraph','heading','table_row'},
                authorization_context=SimpleNamespace(session_id='session-1'), resolve_fn=_resolver,
                fetch_fn=lambda *a: [self.anchor], include_following_context=True, **kwargs)
        self.assertEqual(browse.call_args.kwargs['limit'], 8)
        return result

    def test_old_reader_still_stops_at_caption(self):
        result = self.read(enabled=False)
        self.assertEqual([u['chunk_id'] for u in result['citeable_units']], ['anchor', 'intro'])
        self.assertEqual(result['following_context']['stop_reason'], 'unsupported_unit')

    def test_navigation_preserves_target_note_and_budget_without_caption_evidence(self):
        budget = reading.ReadingBudget(max_actions=2, action_count=1)
        result = self.read(budget=budget)
        ids = [u['chunk_id'] for u in result['citeable_units']]
        self.assertEqual(ids, ['anchor', 'intro', 'row-0', 'row-1', 'row-2', 'row-3', 'row-4', 'note'])
        scope = result['following_context']
        self.assertEqual(scope['navigation_caption_chunk_ids'], ['caption'])
        self.assertFalse(scope['complete_section'])
        self.assertFalse(scope['absence_inference_allowed'])
        self.assertEqual(budget.action_count, 2)
        self.assertEqual(budget.consumed_bytes, sum(len(u['text'].encode()) for u in result['citeable_units']))

    def test_invalid_caption_identity_never_allows_navigation(self):
        mutations = [('doc_id', 'other'), ('parse_run_id', 'other'), ('projection_id', 'other'),
                     ('evidence_text_hash', 'bad'), ('evidence_text', '篡改'), ('source_unit_id', 'other'),
                     ('page_no', 3)]
        for key, value in mutations:
            with self.subTest(key=key):
                rows = copy.deepcopy(self.rows); rows[1][key] = value
                # A corrupt hash is rejected by the existing unit reader.
                try:
                    result = self.read(rows=rows)
                except reading.DocumentSourceReadingError as exc:
                    self.assertEqual(str(exc), 'open_source_unit_invalid')
                else:
                    self.assertEqual(result['following_context']['stop_reason'], 'unsupported_unit')
                    self.assertNotIn('row-1', [u['chunk_id'] for u in result['citeable_units']])

    def test_wrong_table_partial_caption_or_missing_binding_stops(self):
        for key, value in [('table_id', 'other'), ('caption_index', 2), ('paired_structure_hash', 'bad'),
                           ('window_count', 2), ('char_start', 1), ('unit_kind', 'table_footnote')]:
            with self.subTest(key=key):
                rows = copy.deepcopy(self.rows); rows[1]['source_ref'][key] = value
                result = self.read(rows=rows)
                self.assertEqual(result['following_context']['stop_reason'], 'unsupported_unit')
                self.assertEqual(len(result['citeable_units']), 2)

    def test_unknown_unit_and_unrelated_next_table_are_not_skipped(self):
        for mode in ['unknown', 'next_table', 'last_caption']:
            with self.subTest(mode=mode):
                rows = copy.deepcopy(self.rows)
                if mode == 'unknown': rows[1]['source_ref'] = {}
                elif mode == 'next_table': rows[2]['structural_ref']['table_id'] = 'other'
                else: rows = rows[:2]
                result = self.read(rows=rows)
                self.assertEqual(result['following_context']['stop_reason'], 'unsupported_unit')

    def test_changed_ir_cannot_authorize_caption(self):
        self.ir['ir_hash'] = 'changed'
        result = self.read()
        self.assertEqual(result['following_context']['stop_reason'], 'unsupported_unit')

    def test_table_structure_and_action_limits_remain_enforced(self):
        rows = copy.deepcopy(self.rows)
        rows[3]['structural_ref']['structure_hydration_status'] = 'invalid'
        with self.assertRaisesRegex(ValueError, 'open_structural_identity_invalid'):
            self.read(rows=rows)
        with self.assertRaisesRegex(ValueError, 'reading_action_budget_exhausted'):
            self.read(budget=reading.ReadingBudget(max_actions=1, action_count=1))

    def test_byte_limit_cannot_be_bypassed_by_navigation(self):
        limit = len(self.anchor['evidence_text'].encode()) + len(self.rows[0]['evidence_text'].encode())
        budget = reading.ReadingBudget(max_total_bytes=limit)
        result = self.read(budget=budget)
        self.assertEqual(result['following_context']['stop_reason'], 'byte_limit')
        self.assertEqual(budget.consumed_bytes, limit)
        self.assertEqual(len(result['citeable_units']), 2)


class PolicyAndNameTests(unittest.TestCase):
    def frozen(self):
        return contract.freeze(question='目标值？', actor='u', session_id='s', context={}, history=[], scope={})

    def test_new_caption_policy_is_frozen_and_unknown_policy_rejected(self):
        frozen = self.frozen()
        self.assertEqual(frozen.get('caption_navigation_policy'), 'source-qa-caption-navigation/v1')
        contract.validate_frozen(frozen)
        frozen['caption_navigation_policy'] = 'unknown'
        frozen['hash'] = contract.digest({k:v for k,v in frozen.items() if k != 'hash'})
        with self.assertRaisesRegex(ValueError, 'source_qa_caption_navigation_policy_invalid'):
            contract.validate_frozen(frozen)

    def test_issued_bare_ids_do_not_consume_correction_but_real_names_do(self):
        sources = {'S1': {'text': '来源一'}, 'S9': {'text': '来源九'}}
        answer = {'kind': 'answer', 'body': '结合 S1 和 S9 的原文[S1][S9]。', 'completeness': 'answered'}
        accepted, feedback = qa.name_citation_outcome(answer, self.frozen(), sources, can_correct=True)
        self.assertEqual(accepted, answer)
        self.assertIsNone(feedback)
        for name in ['H1N1', 'CURB-65', 'S99', 'S1-2', 'S1A']:
            with self.subTest(name=name):
                accepted, feedback = qa.name_citation_outcome({**answer, 'body': f'{name}[S1]。'},
                                                             self.frozen(), sources, can_correct=True)
                self.assertIsNone(accepted)
                self.assertIn(name, feedback['mechanical_error'])

    def test_legacy_fidelity_and_caption_absence_remain_supported(self):
        frozen = self.frozen(); frozen.pop('caption_navigation_policy', None)
        frozen['answer_fidelity_policy'] = 'source-qa-answer-fidelity/v1'
        frozen['hash'] = contract.digest({k:v for k,v in frozen.items() if k != 'hash'})
        contract.validate_frozen(frozen)
        answer = {'kind': 'answer', 'body': 'S1段落[S1]。', 'completeness': 'answered'}
        accepted, feedback = qa.name_citation_outcome(answer, frozen, {'S1': {'text': '原文'}}, can_correct=True)
        self.assertIsNone(accepted)
        self.assertIn('S1', feedback['mechanical_error'])
        self.assertIn('只回答当前问题所问的内容', contract.generation_system(frozen['version'],
            frozen['operation_notice_policy'], frozen['evidence_policy'], frozen['answer_fidelity_policy']))


if __name__ == '__main__':
    unittest.main()
