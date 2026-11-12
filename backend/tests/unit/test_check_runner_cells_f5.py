"""Generic citation and safe call-failure regressions; synthetic data only."""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import httpx

from app.services.check_runner import cells, report
from tests.unit import test_check_runner_cells as fixtures
from tests.unit.test_check_runner_targeted_basis import source

submission = fixtures.submission


class CellsF5Tests(unittest.TestCase):
    setUp = fixtures.CheckRunnerCellsTests.setUp
    run_group = fixtures.CheckRunnerCellsTests.run_group
    one_cell = fixtures.CheckRunnerCellsTests.one_cell

    def object_report(self, result, supplement_stats=None):
        return report.object_report(
            binding=report.binding_for(run_id='run1', version_id='version1', obj=dict(
                item_key='item1', file_id='file1', file_hash='hash1', sheet='sheet1', row_indices=[1, 2])),
            group=self.group, units=self.units[:2], scopes=self.scopes, checks=self.checks,
            decisions=self.decisions[:2], cells=list(result.values()), pairs=self.pairs[:2],
            basis=self.basis, basis_gaps={}, ddi_package=None, supplement_stats=supplement_stats, result_scope='all')

    def test_book_claims_require_basis_for_both_issue_and_no_concern(self):
        texts = ['依据《示例管理办法》第三十五条关于重复提交的规定，应核对',
                 '《任意名称》规定应核对', '《另一名称》的要求是逐项核对',
                 '《示例手册》第2章第3节明确要求核对', '《示例手册》第四表指出应核对',
                 '《示例手册》第１２页推荐核对', '《示例手册》第九条建议核对',
                 '《示例手册》第九条，要求核对',
                 '《示例手册》中载明应核对', '《任意名称》：未要求核对']
        for text in texts:
            for code in ('issue', 'no_concern'):
                for basis_ids in ([], ['b1']):
                    with self.subTest(text=text, code=code, basis_ids=basis_ids):
                        cell = self.one_cell(conclusion_code=code, explanation=text,
                                             unit_ids=['u1'], basis_ids=basis_ids)
                        self.assertEqual((cell.code, cell.gap), (code, None) if basis_ids else
                                         ('manual_required', 'basis_claim_unsupported'))

    def test_original_titles_and_object_restatement_are_not_material_claims(self):
        for text in ('名称为《示例条目》，数量为2',
                     '对象原文记载《示例条目》，本格仅复述名称和数量',
                     '原文：“《示例条目》建议数量为2”，本格仅复述对象内容'):
            with self.subTest(text=text):
                self.units[0] = replace(self.units[0], text='《示例条目》建议数量为2')
                cell = self.one_cell(conclusion_code='issue', explanation=text, unit_ids=['u1'])
                self.assertEqual((cell.code, cell.gap), ('issue', None))

    def test_source_quote_exemption_requires_exact_cited_text_and_does_not_hide_new_claim(self):
        self.units[0] = replace(self.units[0], text='《示例条目》建议数量为2')
        for text, refs in [
            ('原文：“《示例条目》建议数量为3”', ['u1']),
            ('原文：“《示例条目》建议数量为2”', []),
            ('原文：“《示例条目》建议数量为2”；《另一手册》第三条要求逐项核对', ['u1']),
            ('对象名称为《示例条目》；《另一手册》规定逐项核对', ['u1']),
        ]:
            with self.subTest(text=text, refs=refs):
                cell = self.one_cell(explanation=text, unit_ids=refs)
                self.assertEqual((cell.code, cell.gap), ('manual_required', 'basis_claim_unsupported'))

    def test_book_claim_manual_and_invalid_basis_keep_existing_rules(self):
        cell = self.one_cell(conclusion_code='manual_required', explanation='缺少《示例手册》的要求')
        self.assertEqual((cell.code, cell.gap), ('manual_required', None))
        cell = self.one_cell(explanation='《示例手册》规定逐项核对', basis_ids=['missing'])
        self.assertEqual((cell.code, cell.gap), ('manual_required', 'source_unresolved'))

    def test_failures_reach_cells_report_and_safe_log_on_first_call_and_retry(self):
        private = 'SYNTHETIC_PRIVATE_MESSAGE_DO_NOT_LOG'
        request = httpx.Request('POST', 'https://provider.invalid')
        failures = [
            (TimeoutError(private), 'timeout'),
            (httpx.ReadTimeout(private), 'timeout'),
            (ValueError(private), 'unknown'),
            (json.JSONDecodeError(private, private, 0), 'tool_output_invalid'),
            (httpx.HTTPStatusError(private, request=request,
                                  response=httpx.Response(503, request=request)), 'provider_error'),
            (httpx.ConnectError(private), 'provider_error'),
            (RuntimeError(private), 'unknown'),
            (None, 'tool_output_invalid'),
            ({'cells': private}, 'tool_output_invalid'),
        ]
        for failure, reason in failures:
            for retry in (False, True):
                with self.subTest(failure=type(failure).__name__, retry=retry):
                    effects = [{'cells': [submission()]}] if retry else []
                    with self.assertLogs(cells.logger, level='WARNING') as logs:
                        result = self.run_group(Mock(side_effect=effects + [failure, failure]))
                    failed = [c for c in result.values() if c.gap == 'call_failed']
                    self.assertEqual(len(failed), 1 if retry else 2)
                    for cell in failed:
                        self.assertEqual((cell.code, cell.origin, cell.failure_reason),
                                         ('not_checked', 'host', reason))
                    value = self.object_report(result)
                    report.validate_report(value, binding=value['binding'])
                    self.assertTrue(value['completion']['technical_incomplete'])
                    self.assertEqual(value['completion']['call_failures'], [
                        dict(check_id=c.check_id, target_id=c.target_id, reason_code=reason) for c in failed])
                    projection = report.project_for_table(value, dict(verdict_map={
                        '合理': '合理', '不合理': '不合理', '需人工': '需人工'}))
                    self.assertEqual(projection['check_runner_report']['completion'], value['completion'])
                    self.assertIn('reason_code=' + reason, '\n'.join(logs.output))
                    self.assertIn('stage=' + ('retry' if retry else 'initial'), '\n'.join(logs.output))
                    self.assertNotIn(private, json.dumps(value) + '\n'.join(logs.output))

    def test_failure_reason_is_host_owned_and_report_rejects_uncontrolled_values(self):
        result = self.run_group(Mock(side_effect=[TimeoutError('synthetic')]))
        value = self.object_report(result)
        for mutate in (lambda v: v['cells'][0].update(failure_reason='raw exception'),
                       lambda v: v['completion']['call_failures'][0].update(reason_code='raw exception'),
                       lambda v: v['completion'].pop('call_failures')):
            changed = deepcopy(value)
            mutate(changed)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                report.validate_report(changed, binding=value['binding'])
        cell = self.one_cell(failure_reason='timeout')
        self.assertIsNone(cell.failure_reason)

    def test_supplement_call_failure_keeps_manual_result_and_records_reason(self):
        stats = {}
        first = submission(conclusion_code='manual_required', need='缺少的章节')
        model = Mock(side_effect=[{'cells': [first, submission('c2', 'g1')]},
                                  TimeoutError('SYNTHETIC_PRIVATE'), TimeoutError('SYNTHETIC_PRIVATE')])
        with self.assertLogs(cells.logger, level='WARNING') as logs:
            result = self.run_group(model, kb_search=Mock(return_value=[source()]),
                                    supplement_stats=stats)
        cell = result['c1', 'u1']
        self.assertEqual((cell.code, cell.gap, cell.origin, cell.failure_reason),
                         ('manual_required', None, 'model', 'timeout'))
        self.assertEqual(stats['rejudge_failed_calls'], 1)
        self.assertEqual(len(logs.records), 2)  # the original attempt and its one retry
        self.assertTrue(all('stage=supplement reason_code=timeout' in line for line in logs.output))
        self.assertNotIn('SYNTHETIC_PRIVATE', '\n'.join(logs.output))
        value = self.object_report(result, stats)
        report.validate_report(value, binding=value['binding'])
        self.assertEqual(value['completion']['call_failures'], [
            dict(check_id='c1', target_id='u1', reason_code='timeout')])

    def test_malformed_model_tool_output_is_classified_through_adapter(self):
        for response in (None, {'tool_calls': []}, {'tool_calls': [
                {'name': 'submit_cells', 'arguments': '{invalid'}]}):
            with self.subTest(response=response), patch.object(cells.llm, 'resolve', return_value=SimpleNamespace(model_name='qwen3.6-35b-a3b')), \
                    patch('app.llm.client.get_llm_client') as client:
                client.return_value.chat_tools_exact.return_value = response
                with self.assertLogs(cells.logger, level='WARNING'):
                    result = self.run_group(cells.model_call(object(), source_context={}))
                self.assertTrue(all(c.gap == 'call_failed' and c.failure_reason == 'tool_output_invalid'
                                    for c in result.values()))

    def test_success_and_legacy_reports_do_not_gain_technical_failures(self):
        result = self.run_group(Mock(return_value={'cells': [submission(), submission('c2', 'g1')]}))
        value = self.object_report(result)
        self.assertNotIn('call_failures', value['completion'])
        for cell in value['cells']:
            cell.pop('failure_reason', None)
        report.validate_report(value, binding=value['binding'])

    def test_cancellation_is_not_logged_or_converted(self):
        for error in (asyncio.CancelledError(), ValueError('CANCELLED')):
            with self.subTest(error=type(error).__name__), self.assertNoLogs(cells.logger):
                with self.assertRaises(type(error)) as caught:
                    self.run_group(Mock(side_effect=error))
                self.assertIs(caught.exception, error)
