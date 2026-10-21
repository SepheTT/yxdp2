"""A provider rejection mid-run closes record runs like a budget stop; synthetic data only."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch

import httpx

from app.services import general_task_service as svc
from app.services.general_agent_runtime_service import DeepAgentError
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit import test_s3_record_budget_report as s3
from tests.unit import test_skill_tool_loop_budget as transport


def provider_400():
    request = httpx.Request('POST', 'http://127.0.0.1:1/v1/chat/completions')
    response = httpx.Response(400, request=request, json={'error': {
        'code': 'invalid_parameter_error', 'type': 'invalid_request_error', 'message': '合成服务商报错'}})
    return httpx.HTTPStatusError('400 Bad Request', request=request, response=response)


class RecordMidwayProviderErrorTests(unittest.TestCase):
    setUp = s3.S3BudgetReportTests.setUp
    add_rows = s3.S3BudgetReportTests.add_rows
    dispatch = s3.S3BudgetReportTests.dispatch
    make = s3.S3BudgetReportTests.make
    empty_report = s3.S3BudgetReportTests.empty_report
    runtime = s3.S3BudgetReportTests.runtime

    def exercise(self, *, fail_round, closing_fails=False):
        self.add_rows('procedure', 22)
        calls = []
        def model(messages, tools, **kwargs):
            calls.append(bool(tools))
            if tools and len(calls) == fail_round:
                raise provider_400()
            if tools:
                return dict(tool_calls=[dict(id=f'read-{len(calls)}', type='function', function=dict(
                    name='patient_record_read_original', arguments=json.dumps(dict(page_no=17))))])
            if closing_fails:
                raise provider_400()
            material = json.loads(messages[2]['content'])['prepared_materials'][0]
            item = material['items'][0]
            draft = self.empty_report()
            draft['facts'] = [{k: item[k] for k in ('fact_id', 'dimension', 'record_refs')}]
            return dict(content=json.dumps(draft), finish_reason='stop')
        return self.runtime(model), calls

    def test_midway_400_delivers_completed_facts_and_marks_rest_manual(self):
        result, calls = self.exercise(fail_round=3)
        self.assertEqual(calls, [True, True, True, False])  # failed round, then one closing call
        self.assertEqual(result['status'], 'success', result.get('error'))
        self.assertEqual(result['verification_status'], 'needs_manual')
        report = result['output_object']
        self.assertEqual(len(report['facts']), 1)
        self.assertEqual(report['facts'][0]['record_evidence_status'], 'verified')
        self.assertNotEqual(report['analysis_completion'], 'completed')
        self.assertTrue(any('模型服务中途报错' in g['detail'] for g in report['gaps']))
        self.assertIn('tool_loop_provider_error_reached', result['warnings'])
        steps = result['trace']['steps']
        error = next(s for s in steps if s.get('tool') == 'model_provider_error')
        self.assertEqual(error['round'], 3)
        self.assertIn('invalid_parameter_error', error['error'])
        self.assertNotIn('合成服务商报错', json.dumps(steps, ensure_ascii=False))
        self.assertEqual(next(s for s in steps if s.get('tool') == 'tool_loop_finalize')['reason'], 'provider_error')

    def test_midway_400_with_failed_closing_still_reports_needs_manual(self):
        result, calls = self.exercise(fail_round=2, closing_fails=True)
        self.assertEqual(calls, [True, True, False])  # the closing 400 is not retried
        self.assertEqual(result['status'], 'success', result.get('error'))
        self.assertEqual(result['verification_status'], 'needs_manual')
        report = result['output_object']
        self.assertFalse(report['facts'])
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertIn('模型服务中途报错', report['report_degradation']['detail'])
        self.assertNotIn('报告格式不合格', report['report_degradation']['detail'])

    def test_first_round_400_still_fails_the_run(self):
        with self.assertRaises(DeepAgentError):
            self.exercise(fail_round=1)


class ProviderRejectionNotRetriedTests(unittest.TestCase):
    setUp = transport.TransportBudgetTests.setUp

    def test_tool_round_4xx_posts_once(self):
        response = httpx.Response(400, request=httpx.Request('POST', self.target.url),
            json={'error': {'code': 'invalid_parameter_error'}})
        budget = ToolLoopBudget(self.cfg)
        with patch.object(svc, 'guarded_post', return_value=response) as post, budget.activate():
            with self.assertRaises(httpx.HTTPStatusError):
                svc._call_llm_with_tools([{'role': 'user', 'content': 'question'}], transport.TOOLS)
        self.assertEqual(post.call_count, 1)


if __name__ == '__main__':
    unittest.main()
