import asyncio
import json
import unittest
from unittest.mock import Mock, patch

from app.llm.client import LLMCallCancelled
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services.check_runner import llm, scope
from app.services.check_runner.model import Scope, ScopeDecision, Unit
from app.services.general_run_lifecycle_service import GeneralRunCancelled
from app.services.general_workflow_v2_executors import RunCancelled


def unit(unit_id, group_id='g1'):
    return Unit(unit_id, group_id, '条目' + unit_id, {'名称': '名称一'}, {'row_index': 1})


def decision(unit_id, scope_ids=None, reason_label='只作参考'):
    return dict(unit_id=unit_id, scope_ids=[] if scope_ids is None else scope_ids,
                reason_label=reason_label, reason='按原文判断')


def submitted_ids(messages):
    body = messages[1]['content'].split('条目（编号 | 内容）：\n', 1)[1]
    return [line.split(' | ', 1)[0] for line in body.splitlines()]


class CheckRunnerScopeBatchTests(unittest.TestCase):
    def test_batches_pack_whole_groups_and_keep_oversized_group_alone(self):
        groups = [[unit(f'{g}-{i}', g) for i in range(size)]
                  for g, size in [('g1', 20), ('g2', 20), ('g3', 41), ('g4', 1)]]
        units = [row for group in groups for row in group]
        self.assertEqual(scope.batches(units), [groups[0] + groups[1], groups[2], groups[3]])
        self.assertEqual(scope.batches([]), [])

    def test_interleaved_groups_stay_together(self):
        units = [unit('u1', 'g1'), unit('u2', 'g2'), unit('u3', 'g1'), unit('u4', 'g2')]
        self.assertEqual(scope.batches(units, limit=2),
                         [[units[0], units[2]], [units[1], units[3]]])

    def test_nonpositive_limit_is_rejected(self):
        for limit in (0, -1):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                scope.batches([unit('u1')], limit=limit)


class CheckRunnerScopeTests(unittest.TestCase):
    def setUp(self):
        self.units = [unit('u1'), unit('u2'), unit('u3', None)]
        self.scopes = [Scope('s1', '每个目标条目', 'each'),
                       Scope('s2', '每个相关条目', 'each'), Scope('s3', '同组全部条目', 'group')]
        self.rule_text = '按原文确定范围'

    def resolve(self, call, units=None, scopes=None):
        return scope.resolve(self.units if units is None else units,
                             self.scopes if scopes is None else scopes, self.rule_text, call=call)

    def test_tool_has_required_submission_fields_and_short_reason_label(self):
        tool = scope.TOOL
        self.assertEqual(tool['function']['name'], 'submit_units')
        params = tool['function']['parameters']
        self.assertEqual(params['required'], ['decisions'])
        row = params['properties']['decisions']['items']
        self.assertEqual(set(row['required']), {'unit_id', 'scope_ids', 'reason_label', 'reason'})
        self.assertEqual(row['properties']['scope_ids']['items'], {'type': 'string'})
        self.assertEqual(row['properties']['reason_label']['maxLength'], 8)

    def test_messages_only_list_each_scopes_and_preserve_input(self):
        messages = scope.build_messages(self.units[:2], self.scopes, self.rule_text)
        self.assertEqual([m['role'] for m in messages], ['system', 'user'])
        system = messages[0]['content']
        for phrase in ('可多个、可为空', '不在所述范围', '只作参考', '不是检查对象', '8', 'submit_units'):
            self.assertIn(phrase, system)
        user = messages[1]['content']
        self.assertTrue(user.startswith('能力原文：\n' + self.rule_text))
        for s in self.scopes[:2]:
            self.assertIn(f'{s.scope_id} | {s.text}', user)
        for s in self.scopes[2:]:
            self.assertNotIn(f'{s.scope_id} | {s.text}', user)
        self.assertIn('u1 | 条目u1', user)
        self.assertNotIn('row_index', user)

    def test_complete_submission_supports_multiple_and_empty_memberships(self):
        call = Mock(return_value={'decisions': [decision('u2'), decision('u1', ['s2', 's1'])]})
        result = self.resolve(call)
        self.assertEqual([d.unit_id for d in result], ['u1', 'u2', 'u3'])
        self.assertEqual(result[0], ScopeDecision('u1', ['s2', 's1'], '只作参考', '按原文判断'))
        self.assertEqual((result[1].scope_ids, result[1].status), ([], 'decided'))
        self.assertEqual((result[2].scope_ids, result[2].origin, result[2].reason_label),
                         ([], 'host', '无法归组'))
        call.assert_called_once()
        self.assertIs(call.call_args.args[1], scope.TOOL)
        self.assertEqual(submitted_ids(call.call_args.args[0]), ['u1', 'u2'])

    def test_retry_only_missing_units_and_ignore_overwrite_of_accepted_unit(self):
        call = Mock(side_effect=[{'decisions': [decision('u1', ['s1'])]},
                                 {'decisions': [decision('u1', ['s2']), decision('u2', ['s2'])]}])
        result = self.resolve(call)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(submitted_ids(call.call_args.args[0]), ['u2'])
        self.assertEqual((result[0].scope_ids, result[0].origin), (['s1'], 'model'))
        self.assertEqual((result[1].scope_ids, result[1].origin), (['s2'], 'retry'))

    def test_still_missing_after_retry_stays_pending(self):
        call = Mock(return_value={'decisions': []})
        result = self.resolve(call)
        self.assertEqual(call.call_count, 2)
        for row in result[:2]:
            self.assertEqual((row.status, row.scope_ids, row.reason_label, row.origin),
                             ('pending', [], '未判断', 'host'))

    def test_unknown_ids_are_filtered_and_first_decision_wins(self):
        call = Mock(return_value={'decisions': [decision('unknown', ['s1']),
                    decision('u3', ['s1']), decision('u1', ['unknown', 's3', 's1', 's1']),
                    decision('u1', ['s2']), decision('u2', ['unknown'])]})
        result = self.resolve(call)
        self.assertEqual(result[0].scope_ids, ['s1'])
        self.assertEqual(result[1].scope_ids, [])
        self.assertEqual(result[2].origin, 'host')
        call.assert_called_once()

    def test_no_each_scope_uses_host_and_unassigned_takes_priority(self):
        for scopes in ([], self.scopes[2:]):
            with self.subTest(scopes=scopes):
                call = Mock(side_effect=AssertionError('unexpected call'))
                result = self.resolve(call, scopes=scopes)
                self.assertEqual([d.reason_label for d in result], ['整组检查', '整组检查', '无法归组'])
                self.assertTrue(all(d.origin == 'host' and d.status == 'decided'
                                    and d.scope_ids == [] for d in result))
                call.assert_not_called()

    def test_empty_or_only_unassigned_units_do_not_call(self):
        for units in ([], self.units[2:]):
            with self.subTest(units=units):
                call = Mock()
                result = self.resolve(call, units=units)
                self.assertEqual(len(result), len(units))
                call.assert_not_called()

    def test_second_batch_failure_preserves_first_and_continues_to_third(self):
        units = ([unit(f'u{i}', 'g1') for i in range(40)]
                 + [unit('u40', 'g2'), unit('u41', 'g3')])
        # Keep the second group large enough to occupy a separate default batch.
        units[40:40] = [unit(f'v{i}', 'g2') for i in range(39)]
        first = {'decisions': [decision(f'u{i}', ['s1']) for i in range(40)]}
        for failure in (RuntimeError('call failed'), None, {}, {'decisions': 'invalid'}):
            with self.subTest(failure=failure):
                call = Mock(side_effect=[first, failure, {'decisions': [decision('u41', ['s2'])]}])
                result = self.resolve(call, units=units)
                self.assertEqual(call.call_count, 3)
                self.assertTrue(all(d.status == 'decided' and d.scope_ids == ['s1'] for d in result[:40]))
                self.assertTrue(all(d.status == 'pending' for d in result[40:80]))
                self.assertEqual(result[-1].scope_ids, ['s2'])

    def test_first_call_failure_does_not_retry(self):
        for failure in (OSError('call failed'), None, [], {'decisions': None}):
            with self.subTest(failure=failure):
                call = Mock(side_effect=[failure])
                result = self.resolve(call)
                self.assertEqual([d.status for d in result], ['pending', 'pending', 'decided'])
                call.assert_called_once()

    def test_retry_failure_keeps_first_valid_decision(self):
        for failure in (RuntimeError('call failed'), None, {'decisions': None}):
            with self.subTest(failure=failure):
                call = Mock(side_effect=[{'decisions': [decision('u1', ['s1'])]}, failure])
                result = self.resolve(call)
                self.assertEqual((result[0].status, result[0].scope_ids), ('decided', ['s1']))
                self.assertEqual((result[1].status, result[1].scope_ids), ('pending', []))
                self.assertEqual(call.call_count, 2)

    def test_malformed_rows_are_retried_without_crashing_or_becoming_reference(self):
        invalid = [None, [], {}, decision(['u1']), decision('u1', 's1'),
                   decision('u1', [None]), {**decision('u1'), 'reason': None},
                   decision('u1', reason_label='')]
        for row in invalid:
            with self.subTest(row=row):
                call = Mock(side_effect=[{'decisions': [row, decision('u2')]},
                                         {'decisions': [decision('u1', ['s1'])]}])
                result = self.resolve(call)
                self.assertEqual((result[0].origin, result[0].scope_ids), ('retry', ['s1']))
                self.assertEqual(result[1].origin, 'model')

    def test_long_reason_label_is_truncated_not_discarded(self):
        call = Mock(return_value={'decisions': [decision('u1', ['s1'], '超过八个字的理由短语'), decision('u2')]})
        result = self.resolve(call)
        self.assertEqual((result[0].origin, result[0].reason_label), ('model', '超过八个字的理由'))
        self.assertEqual(call.call_count, 1)

    def test_control_errors_propagate_unchanged_on_first_call_and_retry(self):
        errors = [LLMCallCancelled('cancelled'), ProviderQuotaExhausted(),
                  GeneralRunCancelled(), RunCancelled(), ValueError('CANCELLED'),
                  asyncio.CancelledError(), KeyboardInterrupt()]
        for error in errors:
            for retry in (False, True):
                with self.subTest(error=type(error).__name__, retry=retry):
                    effects = [{'decisions': [decision('u1')]}] if retry else []
                    call = Mock(side_effect=effects + [error])
                    with self.assertRaises(type(error)) as caught:
                        self.resolve(call)
                    self.assertIs(caught.exception, error)

    def test_interleaved_batches_return_decisions_in_original_order(self):
        units = [unit('u1', 'g1'), unit('u2', 'g2'), unit('u3', 'g1')]
        call = Mock(return_value={'decisions': [decision('u3'), decision('u1'), decision('u2')]})
        self.assertEqual([d.unit_id for d in self.resolve(call, units=units)], ['u1', 'u2', 'u3'])


class CheckRunnerScopeModelCallTests(unittest.TestCase):
    def test_adapter_unwraps_args_and_forwards_exact_task_context_and_callback(self):
        conn, callback = object(), Mock(return_value=True)
        context = {'source_kind': 'general_run', 'source_id': 'run-1'}
        messages = [{'role': 'user', 'content': '条目一'}]
        args = {'decisions': [decision('u1')]}
        with patch.object(llm, 'call_tool', return_value=llm.CallResult(args, {}, 'call-1')) as call:
            adapted = scope.model_call(conn, source_context=context, should_continue=callback)
            call.assert_not_called()
            self.assertIs(adapted(messages, scope.TOOL), args)
        call.assert_called_once_with(conn, llm.SCOPE_TASK, messages, scope.TOOL,
                                     source_context=context, should_continue=callback)

    def test_adapter_returns_none_and_does_not_swallow_errors(self):
        with patch.object(llm, 'call_tool', return_value=None) as call:
            adapted = scope.model_call(object(), source_context={})
            self.assertIsNone(adapted([], scope.TOOL))
            self.assertIsNone(call.call_args.kwargs['should_continue'])
        for error in (OSError('call failed'), LLMCallCancelled('cancelled'), ProviderQuotaExhausted()):
            with self.subTest(error=type(error).__name__), patch.object(llm, 'call_tool', side_effect=error):
                with self.assertRaises(type(error)) as caught:
                    adapted([], scope.TOOL)
                self.assertIs(caught.exception, error)
