"""Synthetic cell submissions; no model, database or source-file access."""
import asyncio
from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from app.llm.client import LLMCallCancelled
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services.check_runner import cells, llm, tools
from app.services.check_runner.model import (
    BasisItem, CODES, MODEL_CODES, CheckItem, Group, LEVEL_LABEL, PairRecord, Scope, ScopeDecision, Unit,
)
from app.services.general_run_lifecycle_service import GeneralRunCancelled
from app.services.general_workflow_v2_executors import RunCancelled


def submission(check_id='c1', target_id='u1', **fields):
    return dict(dict(check_id=check_id, target_id=target_id, conclusion_code='no_concern',
                     explanation='已按原文检查', unit_ids=[], basis_ids=[], pair_ids=[]), **fields)


class CheckRunnerCellsTests(unittest.TestCase):
    def setUp(self):
        self.group = Group('g1', '组1', ('u1', 'u2'))
        self.units = [Unit('u1', 'g1', '名称一 | 内容一', {'名称': '名称一'},
                           {'file_hash': 'host-only-hash', 'row_index': 1}),
                      Unit('u2', 'g1', '名称二 | 内容二', {}, {}),
                      Unit('u3', 'g2', '其他组内容', {}, {})]
        self.scopes = [Scope('s1', '逐个条目', 'each'),
                       Scope('s2', '同组全部条目', 'group', requires='s1')]
        self.checks = [CheckItem('c1', '检查一', '检查条目原文', 's1'),
                       CheckItem('c2', '检查二', '检查组内条目', 's2',
                                 tools=tuple(tools.PAIR_NOTICE))]
        self.decisions = [ScopeDecision('u1', ['s1'], '纳入', '在范围内'),
                          ScopeDecision('u2', [], '只作参考', '同组条目'),
                          ScopeDecision('u3', ['s1'], '纳入', '其他组')]
        self.expected = [('c1', 'u1'), ('c2', 'g1')]
        self.basis = [BasisItem('b1', 'guideline', '标题一〔等级一，仅供参考〕', '小节一', 2,
                                '依据正文一', 'host-only-ref', {'offset': 3})]
        self.pairs = [PairRecord('p1', 'g1', 'c2', 'u1', 'u2', 'hit', 'Major',
                                 'Original mechanism text.', source='host-only-source'),
                      PairRecord('p2', 'g1', 'c2', 'u1', 'u2', 'not_listed'),
                      PairRecord('p3', 'g2', 'c2', 'u3', 'u4', 'hit', 'Minor',
                                 'Other group mechanism.')]
        self.rule_text = '按能力原文逐项检查'

    def messages(self, **overrides):
        args = dict(group=self.group, units=self.units, check_items=self.checks,
                    scopes=self.scopes, decisions=self.decisions, expected=self.expected,
                    basis=self.basis, pairs=self.pairs, rule_text=self.rule_text, result_scope='all')
        return cells.build_messages(**dict(args, **overrides))

    def run_group(self, call, **overrides):
        args = dict(group=self.group, units=self.units, check_items=self.checks,
                    scopes=self.scopes, decisions=self.decisions, expected=self.expected,
                    basis=self.basis, pairs=self.pairs, rule_text=self.rule_text, result_scope='all')
        return cells.run_group(**dict(args, call=call, **overrides))

    def test_tool_has_exact_fields_and_conclusion_codes(self):
        self.assertEqual(cells.TOOL['function']['name'], 'submit_cells')
        params = cells.TOOL['function']['parameters']
        self.assertEqual(params['required'], ['cells'])
        row = params['properties']['cells']['items']
        self.assertEqual(set(row['required']), {'check_id', 'target_id', 'conclusion_code',
                                              'explanation', 'unit_ids', 'basis_ids', 'pair_ids'})
        self.assertEqual(set(row['properties']), set(row['required']) | {'need'})
        self.assertEqual(row['properties']['conclusion_code']['enum'], list(MODEL_CODES))
        for field in ('unit_ids', 'basis_ids', 'pair_ids'):
            self.assertEqual(row['properties'][field], {'type': 'array', 'items': {'type': 'string'}})
        # The model writes its reasoning before committing to a conclusion code.
        self.assertEqual(list(row['properties'])[:4], ['check_id', 'target_id', 'explanation', 'conclusion_code'])
        self.assertEqual(row['required'][:4], ['check_id', 'target_id', 'explanation', 'conclusion_code'])

    def test_prompt_puts_author_rules_before_manual_fallback(self):
        self.assertIn('先写 explanation', cells.SYSTEM)
        self.assertLess(cells.SYSTEM.index('能力原文写明了某种情形怎么判'), cells.SYSTEM.index('拿不准写“需人工”'))
        self.assertIn('不得以“对象里可能有没写出的情况”为由改判“需人工”', cells.SYSTEM)
        # Each submission is final: no placeholders to refill later.
        self.assertIn('本次提交就是最终结果', cells.SYSTEM)
        # Output length drives cell latency: reason briefly and cite sources by ID.
        self.assertIn('资料用依据编号指代，不抄原文', cells.SYSTEM)
        self.assertIn('不能先交占位再补填', cells.SYSTEM)
        need = cells.TOOL['function']['parameters']['properties']['cells']['items']['properties']['need']['description']
        for text in (cells.SYSTEM, need):
            self.assertIn('对象本身没写的信息', text)

    def test_messages_order_plain_lines_and_host_metadata_stays_private(self):
        messages = self.messages()
        self.assertEqual([m['role'] for m in messages], ['system', 'user'])
        body = messages[1]['content']
        self.assertTrue(body.startswith('能力原文：\n' + self.rule_text))
        positions = [body.index(value) for value in (
            self.rule_text, 'u1 | 名称一 | 内容一', 'c1 | 检查一',
            'b1 | 标题一〔等级一，仅供参考〕 | 小节一 | 2 | 依据正文一',
            'p1 |')]
        self.assertEqual(positions, sorted(positions))
        for value in ('u2 | 名称二 | 内容二', 'u1', 'g1', '检查条目原文',
                      '逐个条目', '只作参考', '同组全部条目'):
            self.assertIn(value, body)
        for value in ('host-only', 'file_hash', 'row_index', 'source_ref', 'offset',
                      '其他组内容', 'Other group mechanism.', 'p3 |'):
            self.assertNotIn(value, body)
        for value in ('本次编号', '不得声称', '问题提示', '未见可疑', '需人工', 'submit_cells'):
            self.assertIn(value, messages[0]['content'])

    def test_basis_with_missing_section_and_page_preserves_title_and_text(self):
        basis = [replace(self.basis[0], section=None, page_no=None, text='原文\n第二行')]
        body = self.messages(basis=basis)[1]['content']
        self.assertIn('b1 | 标题一〔等级一，仅供参考〕 |  |  | 原文\n第二行', body)

    def test_pair_hits_use_level_labels_mechanism_and_registry_notice(self):
        for level, label in LEVEL_LABEL.items():
            with self.subTest(level=level):
                pair = replace(self.pairs[0], level=level)
                body = self.messages(pairs=[pair, self.pairs[1]])[1]['content']
                self.assertIn(label, body)
                self.assertIn(pair.mechanism, body)
                self.assertIn('已查未收录 | 1', body)
                self.assertNotIn('p2 |', body)
        module = next(iter(tools.PAIR_NOTICE))
        with patch.dict(tools.PAIR_NOTICE, {module: '注册表提供的提示原文'}):
            self.assertIn('注册表提供的提示原文', self.messages()[1]['content'])

    def test_non_hits_are_only_counted_by_status_and_notice_needs_no_records(self):
        statuses = ('not_listed', 'unmapped', 'out_of_library', 'same_ingredient',
                    'not_concurrent', 'insufficient', 'db_unavailable')
        from app.services.check_runner.model import PAIR_STATUS
        pairs = [replace(self.pairs[0], pair_id=f'p{i + 10}', status=status,
                         mechanism='未命中详情不展开') for i, status in enumerate(statuses)]
        body = self.messages(pairs=pairs)[1]['content']
        for status in statuses:
            self.assertIn(f'{PAIR_STATUS[status]} | 1', body)
        self.assertNotIn('未命中详情不展开', body)
        self.assertNotIn('p10 |', body)
        for notice in tools.PAIR_NOTICE.values():
            self.assertIn(notice, self.messages(pairs=[])[1]['content'])

    def test_author_basis_requirement_is_explicit_in_messages(self):
        checks = [replace(self.checks[0], no_concern_requires_basis=True), self.checks[1]]
        body = self.messages(check_items=checks)[1]['content']
        self.assertIn('未见可疑必须引用依据编号', body)

    def test_complete_submission_once_in_expected_order(self):
        call = Mock(return_value={'cells': [submission('c2', 'g1'), submission()]})
        result = self.run_group(call)
        self.assertEqual(list(result), self.expected)
        self.assertTrue(all(c.code == 'no_concern' and c.origin == 'model'
                            and c.gap is None for c in result.values()))
        call.assert_called_once()
        self.assertIs(call.call_args.args[1], cells.TOOL)

    def test_retry_only_missing_cells_and_cannot_overwrite_accepted(self):
        call = Mock(side_effect=[{'cells': [submission()]}, {'cells': [
            submission(explanation='不应覆盖'), submission('c2', 'g1')]}])
        result = self.run_group(call)
        self.assertEqual(call.call_count, 2)
        retry = call.call_args.args[0][1]['content']
        self.assertNotIn('c1 | 检查一', retry)
        self.assertIn('c2 | 检查二', retry)
        self.assertIn('u2 | 名称二 | 内容二', retry)
        self.assertEqual(result[('c1', 'u1')].explanation, '已按原文检查')
        self.assertEqual(result[('c1', 'u1')].origin, 'model')
        self.assertEqual(result[('c2', 'g1')].origin, 'retry')

    def test_invalid_submissions_are_missing_and_retried(self):
        invalid = [None, [], {}, submission(conclusion_code='unknown'),
                   submission(explanation=None), submission(unit_ids='u1'),
                   submission(basis_ids=[None]), submission(pair_ids=None),
                   submission(check_id='unknown')]
        for row in invalid:
            with self.subTest(row=row):
                call = Mock(side_effect=[{'cells': [row, submission('c2', 'g1')]},
                                         {'cells': [submission()]}])
                result = self.run_group(call)
                self.assertEqual(result[('c1', 'u1')].origin, 'retry')
                self.assertEqual(result[('c2', 'g1')].origin, 'model')

    def test_first_call_failure_marks_every_expected_cell_after_one_transient_retry(self):
        # Malformed replies are retried once; an unclassified exception is not.
        for failure, calls in ((OSError('call failed'), 1), (None, 2), ([], 2), ({}, 2), ({'cells': None}, 2)):
            with self.subTest(failure=failure):
                call = Mock(side_effect=[failure, failure])
                result = self.run_group(call)
                self.assertTrue(all((c.code, c.gap, c.origin) ==
                                    ('not_checked', 'call_failed', 'host') for c in result.values()))
                self.assertEqual(call.call_count, calls)

    def test_transient_failure_then_success_keeps_every_cell(self):
        for failure in (None, {'cells': 'invalid'}, TimeoutError('slow')):
            with self.subTest(failure=failure):
                call = Mock(side_effect=[failure, {'cells': [submission(), submission('c2', 'g1')]}])
                result = self.run_group(call)
                self.assertFalse([c for c in result.values() if c.gap == 'call_failed'])
                self.assertEqual(call.call_count, 2)

    def test_retry_failure_preserves_first_accepted_cell(self):
        for failure, calls in ((RuntimeError('call failed'), 2), (None, 3), ({}, 3), ({'cells': 'invalid'}, 3)):
            with self.subTest(failure=failure):
                call = Mock(side_effect=[{'cells': [submission()]}, failure, failure])
                result = self.run_group(call)
                self.assertEqual(result[('c1', 'u1')].code, 'no_concern')
                missing = result[('c2', 'g1')]
                self.assertEqual((missing.code, missing.gap, missing.origin),
                                 ('not_checked', 'call_failed', 'host'))
                self.assertEqual(call.call_count, calls)

    def test_still_missing_after_successful_retry_is_not_submitted(self):
        call = Mock(return_value={'cells': []})
        result = self.run_group(call)
        self.assertEqual(call.call_count, 2)
        self.assertTrue(all((c.code, c.gap) == ('not_checked', 'not_submitted')
                            for c in result.values()))

    def test_control_errors_propagate_unchanged_on_first_and_retry(self):
        errors = [LLMCallCancelled('cancelled'), ProviderQuotaExhausted(),
                  GeneralRunCancelled(), RunCancelled(), ValueError('CANCELLED'),
                  asyncio.CancelledError(), KeyboardInterrupt()]
        for error in errors:
            for retry in (False, True):
                with self.subTest(error=type(error).__name__, retry=retry):
                    effects = [{'cells': [submission()]}] if retry else []
                    with self.assertRaises(type(error)) as caught:
                        self.run_group(Mock(side_effect=effects + [error]))
                    self.assertIs(caught.exception, error)

    def one_cell(self, **fields):
        call = Mock(return_value={'cells': [submission(**fields), submission('c2', 'g1')]})
        result = self.run_group(call)[('c1', 'u1')]
        call.assert_called_once()
        return result

    def assert_downgraded(self, cell, gap):
        self.assertEqual((cell.code, cell.gap), ('manual_required', gap))

    def test_issue_without_references_is_downgraded(self):
        cell = self.one_cell(conclusion_code='issue')
        self.assert_downgraded(cell, 'source_unresolved')
        self.assertTrue(cell.explanation.startswith('【待人工核对】引用编号对不上：'))

    def test_issue_accepts_group_unit_basis_or_hit_pair(self):
        for refs in ({'unit_ids': ['u1']}, {'unit_ids': ['u2']},
                     {'basis_ids': ['b1']}, {'pair_ids': ['p1']}):
            with self.subTest(refs=refs):
                cell = self.one_cell(conclusion_code='issue', **refs)
                self.assertEqual((cell.code, cell.gap), ('issue', None))

    def test_issue_non_hit_pair_alone_cannot_support_conclusion(self):
        from app.services.check_runner.model import PAIR_STATUS
        for status in PAIR_STATUS:
            if status == 'hit':
                continue
            with self.subTest(status=status):
                pairs = [replace(self.pairs[0], status=status)]
                call = Mock(return_value={'cells': [submission(conclusion_code='issue',
                                                              pair_ids=['p1'])]})
                cell = self.run_group(call, pairs=pairs, expected=self.expected[:1])[('c1', 'u1')]
                self.assert_downgraded(cell, 'source_unresolved')

    def test_unknown_and_other_group_references_downgrade_even_with_valid_reference(self):
        for refs in ({'unit_ids': ['u3']}, {'unit_ids': ['u1', 'unknown']},
                     {'basis_ids': ['unknown']}, {'pair_ids': ['p3']},
                     {'pair_ids': ['p1', 'unknown']}):
            with self.subTest(refs=refs):
                cell = self.one_cell(**refs)
                self.assert_downgraded(cell, 'source_unresolved')

    def test_group_membership_also_requires_delivered_unit_and_matching_group(self):
        for units in (self.units[1:], [replace(self.units[0], group_id='g2'), *self.units[1:]]):
            with self.subTest(units=units):
                call = Mock(return_value={'cells': [submission(unit_ids=['u1'])]})
                result = self.run_group(call, units=units, expected=self.expected[:1])
                self.assert_downgraded(result[('c1', 'u1')], 'source_unresolved')

    def test_counted_pair_id_was_not_delivered_even_with_valid_unit_reference(self):
        cell = self.one_cell(conclusion_code='issue', unit_ids=['u1'], pair_ids=['p2'])
        self.assert_downgraded(cell, 'source_unresolved')

    def test_no_concern_requires_basis_only_when_author_declared(self):
        checks = [replace(self.checks[0], no_concern_requires_basis=True), self.checks[1]]
        for basis_ids in ([], ['b1']):
            with self.subTest(basis_ids=basis_ids):
                call = Mock(return_value={'cells': [submission(basis_ids=basis_ids)]})
                cell = self.run_group(call, check_items=checks, expected=self.expected[:1])[('c1', 'u1')]
                if basis_ids:
                    self.assertEqual((cell.code, cell.gap), ('no_concern', None))
                else:
                    self.assert_downgraded(cell, 'basis_required')

    def test_material_claim_without_basis_is_downgraded_for_each_generic_term(self):
        for term in ('依据', '资料', '文献', '指南', '说明书', '规定', '标准'):
            for text in (f'{term}未要求增加内容', f'{term}中明确要求增加内容'):
                with self.subTest(text=text):
                    self.assert_downgraded(self.one_cell(explanation=text), 'basis_claim_unsupported')

    def test_material_claim_can_refer_to_original_text_or_use_punctuation(self):
        for text in ('资料原文未要求增加内容', '指南：没有要求增加内容',
                     '文献称可以省略', '依据资料中的内容判断符合要求'):
            with self.subTest(text=text):
                self.assert_downgraded(self.one_cell(explanation=text), 'basis_claim_unsupported')

    def test_cited_claim_is_not_downgraded_and_missing_material_is_not_a_claim(self):
        cell = self.one_cell(explanation='资料未要求增加内容', basis_ids=['b1'])
        self.assertEqual((cell.code, cell.gap), ('no_concern', None))
        cell = self.one_cell(conclusion_code='manual_required', explanation='缺少资料，请补充后判断')
        self.assertEqual((cell.code, cell.gap), ('manual_required', None))
        cell = self.one_cell(conclusion_code='manual_required', explanation='依据不足，需补充后判断')
        self.assertEqual((cell.code, cell.gap), ('manual_required', None))
        self.assertEqual(cell.explanation, '依据不足，需补充后判断')

    def test_downgrade_keeps_original_references_and_explanation(self):
        cell = self.one_cell(unit_ids=['u3'], explanation='原说明')
        self.assertEqual(cell.unit_ids, ['u3'])
        self.assertEqual(cell.explanation, '【待人工核对】引用编号对不上：原说明')

    def test_empty_expected_does_not_prepare_messages_or_touch_basis(self):
        class UnpreparedBasis:
            def __iter__(self):
                raise AssertionError('basis must stay unprepared')
        call = Mock(side_effect=AssertionError('unexpected call'))
        with patch.object(cells, 'build_messages', side_effect=AssertionError('unexpected prepare')):
            self.assertEqual(self.run_group(call, expected=[], basis=UnpreparedBasis()), {})
        call.assert_not_called()


class CheckRunnerCellsModelCallTests(unittest.TestCase):
    def test_adapter_uses_cells_task_and_exact_context_callback(self):
        conn, callback = object(), Mock(return_value=True)
        context = {'source_kind': 'general_run', 'source_id': 'run-1'}
        messages = [{'role': 'user', 'content': '条目一'}]
        args = {'cells': [submission()]}
        with patch.object(llm, 'call_tool', return_value=llm.CallResult(args, {}, 'call-1')) as call:
            adapted = cells.model_call(conn, source_context=context, should_continue=callback)
            call.assert_not_called()
            self.assertIs(adapted(messages, cells.TOOL), args)
        call.assert_called_once_with(conn, llm.CELLS_TASK, messages, cells.TOOL,
                                     source_context=context, should_continue=callback)

    def test_adapter_returns_none_and_propagates_errors(self):
        with patch.object(llm, 'call_tool', return_value=None) as call:
            adapted = cells.model_call(object(), source_context={})
            self.assertIsNone(adapted([], cells.TOOL))
            self.assertIsNone(call.call_args.kwargs['should_continue'])
        for error in (OSError('call failed'), LLMCallCancelled('cancelled'), ProviderQuotaExhausted()):
            with self.subTest(error=type(error).__name__), patch.object(llm, 'call_tool', side_effect=error):
                with self.assertRaises(type(error)) as caught:
                    adapted([], cells.TOOL)
                self.assertIs(caught.exception, error)
