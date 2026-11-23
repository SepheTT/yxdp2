"""Only requirement-review format errors receive one bounded correction."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.llm.client import LLMClient
from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.authoring_assist import OutputDefinitionDraft, RequirementReviewOutput
from app.services import authoring_assist_service as assist
from app.services.llm_registry_service import ResolvedProvider


class StructuredReplyClient:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def call_structured_exact(self, **kwargs):
        self.calls.append({**kwargs, 'context': deepcopy(kwargs['context'])})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return kwargs['output_model'].model_validate(json.loads(reply)).model_dump(), {}


def valid_review(topic):
    return dict(job=dict(what=topic, object='一份表格'), split=dict(needed=False, parts=[]),
                written={key: dict(status='没写', quote='') for key in
                         ('判断标准', '结论选项', '结果样子', '依据资料', '需要的数据')},
                issues=[], questions=[], documents=[])


class ReviewFormatRetryTests(unittest.TestCase):
    def setUp(self):
        self.route = object()
        for target, kwargs in (
            ('app.services.authoring_assist_service.sessions._assert_route_stable', {'return_value': self.route}),
            ('app.services.authoring_assist_service.library_facts', {'return_value': []}),
            ('app.services.authoring_assist_service.match_documents', {'return_value': []}),
        ):
            self.enterContext(patch(target, **kwargs))

    def review(self, client, topic='用药'):
        form = AuthoringFormInput(name=topic, purpose=f'检查{topic}表格。', checks='按作者给定规则核对。',
                                  output='列出问题。')
        before = form.model_dump()
        result = assist.review_requirement(object(), form, user_id='u', is_admin=False, llm_client=client)
        self.assertEqual(form.model_dump(), before)
        return result

    def test_json_decode_error_gets_position_feedback_and_one_retry_for_three_objects(self):
        malformed = '{\n"job": RAW_PRIVATE_REPLY}'
        error = None
        try:
            json.loads(malformed)
        except json.JSONDecodeError as exc:
            error = exc
        for topic in ('用药', '收费', '检查检验'):
            with self.subTest(topic=topic):
                client = StructuredReplyClient(malformed, json.dumps(valid_review(topic)))
                with self.assertLogs(assist.logger, level='WARNING') as logs:
                    result = self.review(client, topic)
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(client.calls), 2)
                feedback = client.calls[1]['context']['previous_format_error']
                self.assertEqual(json.loads(feedback), dict(error='JSONDecodeError', message=error.msg,
                    line=error.lineno, column=error.colno, position=error.pos))
                self.assertNotIn('RAW_PRIVATE_REPLY', feedback)
                self.assertNotIn('RAW_PRIVATE_REPLY', '\n'.join(logs.output))
                self.assertTrue(all(call['resolved'] is self.route for call in client.calls))
                self.assertEqual(client.calls[0]['source_context'], client.calls[1]['source_context'])

    def test_invalid_nested_advice_is_discarded_without_retry_or_echoing_input(self):
        for topic in ('用药', '收费', '检查检验'):
            with self.subTest(topic=topic):
                invalid = valid_review(topic)
                invalid['issues'] = [dict(kind='其他', problem={'private': 'RAW_PRIVATE_REPLY'}, suggestion='建议核对')]
                client = StructuredReplyClient(json.dumps(invalid), json.dumps(valid_review(topic)))
                with patch.object(assist.logger, 'warning') as warning:
                    result = self.review(client, topic)
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(result['discarded_items']['issues'], 1)
                self.assertEqual(result['issues'], [])
                self.assertNotIn('RAW_PRIVATE_REPLY', json.dumps(result))
                warning.assert_not_called()

    def test_second_format_error_fails_after_two_total_calls(self):
        for last_reply in ('{', '[invalid'):
            with self.subTest(last_reply=last_reply):
                client = StructuredReplyClient('{', last_reply, json.dumps(valid_review('收费')))
                result = self.review(client, '收费')
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['reason'], 'output_invalid')
                self.assertEqual(len(client.calls), 2)
                self.assertEqual(len(client.replies), 1)

    def test_parseable_second_reply_is_kept_even_when_an_optional_review_block_is_bad(self):
        invalid = valid_review('收费')
        del invalid['job']
        client = StructuredReplyClient('{', json.dumps(invalid), json.dumps(valid_review('收费')))
        result = self.review(client, '收费')
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['discarded_items']['job'], 1)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(len(client.replies), 1)

    def test_provider_and_transport_errors_are_not_retried(self):
        for failure in (ValueError('provider rejected'), RuntimeError('provider unavailable'),
                        TimeoutError('timeout'), ConnectionError('connection interrupted')):
            with self.subTest(failure=type(failure).__name__):
                client = StructuredReplyClient(failure, json.dumps(valid_review('用药')))
                result = self.review(client)
                self.assertEqual((result['status'], result['reason']), ('failed', 'model_failed'))
                self.assertEqual(len(client.calls), 1)

    def test_transport_failure_after_format_retry_does_not_make_a_third_call(self):
        client = StructuredReplyClient('{', TimeoutError('timeout'), json.dumps(valid_review('用药')))
        result = self.review(client)
        self.assertEqual((result['status'], result['reason']), ('failed', 'model_failed'))
        self.assertEqual(len(client.calls), 2)

    def test_shape_proposal_keeps_its_existing_call_behavior(self):
        client = StructuredReplyClient(ValueError('existing retry'), '{"tables": [], "sections": []}')
        output, error = assist._call(object(), OutputDefinitionDraft, {'instruction': '排结果样子'},
                                    user_id='u', purpose='output_definition', llm_client=client)
        self.assertIsNone(error)
        self.assertEqual(output['tables'], [])
        self.assertEqual(len(client.calls), 2)
        self.assertIn('existing retry', client.calls[1]['context']['previous_format_error'])


class ReviewHTTPAttemptTests(unittest.TestCase):
    """Exercise the real structured client, quota guard and HTTP retry loop."""
    def setUp(self):
        self.route = ResolvedProvider(provider_id='review-http-' + uuid4().hex, provider_name='offline',
            api_base='http://127.0.0.1:9000/v1', api_key='offline-key', api_base_fingerprint='offline',
            model_id='offline-model', model_alias='offline-review', model_name='qwen3.6-35b-a3b',
            capability='chat', task_name=assist.sessions.GENERAL_AUTHORING_TASK, config_version=1)
        self.enterContext(patch.object(assist.sessions, '_assert_route_stable', return_value=self.route))
        self.enterContext(patch.object(assist, 'library_facts', return_value=[]))
        self.enterContext(patch.object(assist, 'match_documents', return_value=[]))
        self.enterContext(patch('app.llm.client.get_effective_qwen36_thinking_mode', return_value=('disabled', 'test')))
        self.sleep = self.enterContext(patch('app.llm.client.time.sleep'))

    def client(self, *outcomes):
        client = LLMClient()
        client._http.close()
        client.settings = replace(client.settings, llm_retry_attempts=2, redis_url='')
        requests = []

        def reply(request):
            requests.append(request)
            outcome = outcomes[min(len(requests) - 1, len(outcomes) - 1)]
            if isinstance(outcome, type) and issubclass(outcome, httpx.HTTPError):
                raise outcome('offline transport failure', request=request)
            if isinstance(outcome, tuple):
                status, body = outcome
                return httpx.Response(status, json=body)
            payload = json.loads(request.content)
            tool = payload['tools'][-1]['function']['name']
            arguments = outcome if isinstance(outcome, str) else json.dumps(outcome)
            return httpx.Response(200, json=dict(choices=[dict(finish_reason='tool_calls', message=dict(
                content=None, tool_calls=[dict(type='function', function=dict(name=tool, arguments=arguments))]))],
                usage=dict(prompt_tokens=10, completion_tokens=5)))

        client._http = httpx.Client(transport=httpx.MockTransport(reply))
        self.addCleanup(client._http.close)
        audit = self.enterContext(patch.object(client, '_record_attempt_audit'))
        return client, requests, audit

    def review(self, client, topic='用药'):
        form = AuthoringFormInput(name=topic, purpose=f'检查{topic}表格。', output='列出问题。')
        return assist.review_requirement(object(), form, user_id='u', is_admin=False, llm_client=client)

    def test_transport_errors_make_only_one_actual_post(self):
        for error in (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout,
                      httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError):
            with self.subTest(error=error.__name__):
                client, requests, audit = self.client(error)
                result = self.review(client)
                self.assertEqual((result['status'], result['reason']), ('failed', 'model_failed'))
                self.assertEqual(len(requests), 1)
                self.assertEqual(audit.call_count, 1)
        self.sleep.assert_not_called()

    def test_supplier_status_errors_including_response_format_rejection_do_not_resend(self):
        for status in (400, 401, 403, 429, 500, 502, 503):
            with self.subTest(status=status):
                client, requests, audit = self.client((status, {'error': {'message': 'response_format rejected'}}))
                result = self.review(client)
                self.assertEqual((result['status'], result['reason']), ('failed', 'model_failed'))
                self.assertEqual(len(requests), 1)
                self.assertEqual(audit.call_count, 1)
        self.sleep.assert_not_called()

    def test_quota_rejection_is_not_retried(self):
        client, requests, audit = self.client((429, {'error': {'code': 'insufficient_quota'}}))
        result = self.review(client)
        self.assertEqual((result['status'], result['reason']), ('failed', 'model_failed'))
        self.assertEqual(len(requests), 1)
        self.assertEqual(audit.call_count, 1)

    def test_real_client_format_errors_get_one_correction_for_three_objects(self):
        for topic in ('用药', '收费', '检查检验'):
            with self.subTest(topic=topic):
                client, requests, audit = self.client('{', valid_review(topic))
                result = self.review(client, topic)
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(requests), 2)
                self.assertEqual(audit.call_count, 2)
                second_context = json.loads(json.loads(requests[1].content)['messages'][1]['content'])['context']
                self.assertEqual(json.loads(second_context['previous_format_error'])['error'], 'JSONDecodeError')
                self.assertEqual([call.kwargs['retry_index'] for call in audit.call_args_list], [0, 0])

    def test_unusable_top_level_object_exercises_actual_validation_retry(self):
        client, requests, _ = self.client(dict(overall_summary='这是回答说明，但没有提交审阅结构',
                                                overall_risk_level='medium'), valid_review('收费'))
        result = self.review(client)
        self.assertEqual(result['status'], 'done')
        self.assertEqual(len(requests), 2)
        context = json.loads(json.loads(requests[1].content)['messages'][1]['content'])['context']
        self.assertEqual(json.loads(context['previous_format_error'])['error'], 'ValidationError')
        self.assertNotIn('这是回答说明', context['previous_format_error'])

    def test_object_referencing_no_usable_review_fields_uses_its_one_retry(self):
        client, requests, _ = self.client(dict(questions=None, job='invalid'), valid_review('检查检验'))
        result = self.review(client)
        self.assertEqual((result['status'], len(requests)), ('done', 2))

    def test_parseable_missing_job_does_not_make_a_second_actual_post(self):
        invalid = valid_review('收费')
        del invalid['job']
        client, requests, audit = self.client(invalid, valid_review('收费'))
        result = self.review(client, '收费')
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['discarded_items']['job'], 1)
        self.assertEqual(len(requests), 1)
        self.assertEqual(audit.call_count, 1)

    def test_second_format_error_stops_after_two_actual_posts(self):
        client, requests, audit = self.client('{')
        result = self.review(client)
        self.assertEqual((result['status'], result['reason']), ('failed', 'output_invalid'))
        self.assertEqual(len(requests), 2)
        self.assertEqual(audit.call_count, 2)

    def test_error_on_format_correction_never_makes_a_third_post(self):
        for outcome in (httpx.ReadTimeout, (500, {'error': {'message': 'supplier failed'}})):
            with self.subTest(outcome=outcome):
                client, requests, audit = self.client('{', outcome)
                result = self.review(client)
                self.assertEqual((result['status'], result['reason']), ('failed', 'model_failed'))
                self.assertEqual(len(requests), 2)
                self.assertEqual(audit.call_count, 2)

    def test_other_exact_calls_keep_configured_transport_retries(self):
        client, requests, audit = self.client(httpx.ReadTimeout)
        with self.assertRaises(httpx.ReadTimeout):
            client.call_structured_exact(task_name=self.route.task_name, resolved=self.route,
                output_model=OutputDefinitionDraft, context={})
        self.assertEqual(len(requests), 3)
        self.assertEqual([call.kwargs['retry_index'] for call in audit.call_args_list], [0, 1, 2])


if __name__ == '__main__':
    unittest.main()
