"""Exact transport compatibility/cancellation/cost; fake HTTP, isolated PG audit."""
import contextlib
import json
import unittest
import uuid
from dataclasses import replace
from unittest.mock import MagicMock, patch

import httpx
from app.core.config import get_settings
from app.core.database import get_conn, fetch_all, execute
from app.llm.client import LLMClient, LLMCallCancelled
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services.llm_registry_service import ResolvedProvider


class ExactTransportTests(unittest.TestCase):
    def setUp(self):
        self.client = LLMClient.__new__(LLMClient)
        self.client.settings = replace(get_settings(), llm_retry_attempts=2, llm_retry_backoff_seconds=0.2)
        self.client._http = MagicMock()
        self.source_id = 'general_authoring_analysis:offline:' + uuid.uuid4().hex
        self.resolved = ResolvedProvider(provider_id='offline-p', provider_name='offline',
            api_base='https://example.invalid/v1', api_key='offline-key', api_base_fingerprint='a'*16,
            model_id='offline-m', model_alias='offline-alias', model_name='qwen3.8-27b', capability='chat',
            task_name='general_capability_authoring_v1', config_version=57)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('app.llm.client.assert_exact_resolved_provider', return_value=self.resolved))
        self.stack.enter_context(patch('app.llm.client.get_effective_qwen36_thinking_mode', return_value=('disabled', 'offline')))
        self.audit = self.stack.enter_context(patch.object(self.client, '_record_attempt_audit'))
        self.post = self.stack.enter_context(patch('app.llm.client.guarded_post'))
        self.post.return_value = httpx.Response(200, request=httpx.Request('POST', 'https://example.invalid'),
            json=dict(choices=[dict(finish_reason='tool_calls', message=dict(content=None, tool_calls=[dict(
                id='c', type='function', function=dict(name='submit_annotations', arguments='{"annotations":[],"required_information":[]}'))]))],
                usage=dict(prompt_tokens=20, completion_tokens=8)))

    def call(self, **kw):
        return self.client.chat_tools_exact(task_name='general_capability_authoring_v1', resolved=self.resolved,
            messages=[], tools=[], source_context=dict(source_kind='sandbox', source_id=self.source_id, user_id='offline'),
            budget_seconds=10.0, **kw)

    def test_default_none_preserves_old_fields_controls_and_adds_metadata(self):
        result = self.call()
        self.assertEqual(result['tool_calls'][0]['name'], 'submit_annotations')
        self.assertEqual(result['finish_reason'], 'tool_calls')
        self.assertEqual(result['usage'], {'prompt_tokens': 20, 'completion_tokens': 8})
        self.assertEqual(result['logical_call_id'], self.audit.call_args.kwargs['logical_call_id'])
        self.assertEqual(result['request_hash'], self.audit.call_args.kwargs['request_hash'])
        payload = self.post.call_args.kwargs['json']
        self.assertEqual((payload['model'], payload['max_tokens'], payload['temperature'], payload['top_p']),
                         ('qwen3.8-27b', 8000, 0.0, 1.0))

    def test_cancel_before_attempt_sends_and_audits_nothing(self):
        with self.assertRaises(LLMCallCancelled):
            self.call(should_continue=lambda: False)
        self.post.assert_not_called()
        self.audit.assert_not_called()

    def test_completed_http_audited_before_cancel(self):
        checks = [True, False]
        with self.assertRaises(LLMCallCancelled):
            self.call(should_continue=lambda: checks.pop(0))
        self.post.assert_called_once()
        self.audit.assert_called_once()
        self.assertEqual(self.audit.call_args.kwargs['usage']['completion_tokens'], 8)

    def test_cancel_on_error_prevents_retry_and_sleep_after_audit(self):
        self.post.side_effect = httpx.ReadTimeout('offline')
        with patch('app.llm.client.time.sleep') as sleep:
            checks = [True, False]
            with self.assertRaises(LLMCallCancelled):
                self.call(should_continue=lambda: checks.pop(0))
        self.assertEqual(self.post.call_count, 1)
        self.audit.assert_called_once()
        sleep.assert_not_called()

    def test_cancel_during_backoff_stops_next_transport_attempt(self):
        self.post.side_effect = httpx.ReadTimeout('offline')
        continuing = [True]
        def sleep(_seconds):
            continuing[0] = False
        with patch('app.llm.client.time.sleep', side_effect=sleep):
            with self.assertRaises(LLMCallCancelled):
                self.call(should_continue=lambda: continuing[0])
        self.assertEqual(self.post.call_count, 1)
        self.audit.assert_called_once()

    def test_retry_indices_cost_and_shared_budget(self):
        successful = self.post.return_value
        self.post.side_effect = [httpx.ReadTimeout('offline'), successful]
        now = [0.0]
        with patch('app.llm.client.time.monotonic', side_effect=lambda: now[0]), \
             patch('app.llm.client.time.sleep', side_effect=lambda s: now.__setitem__(0, now[0] + s)):
            result = self.call(should_continue=lambda: True)
        audits = [c.kwargs for c in self.audit.call_args_list]
        self.assertEqual([a['retry_index'] for a in audits], [0, 1])
        self.assertEqual({a['logical_call_id'] for a in audits}, {result['logical_call_id']})
        self.assertLess(self.post.call_args_list[1].kwargs['timeout'].read,
                        self.post.call_args_list[0].kwargs['timeout'].read)

    def test_quota_never_retries(self):
        self.post.side_effect = ProviderQuotaExhausted(status_code=429)
        with self.assertRaises(ProviderQuotaExhausted):
            self.call(should_continue=lambda: True)
        self.assertEqual(self.post.call_count, 1)
        self.audit.assert_called_once()

    def test_existing_retry_cap_never_extended(self):
        self.post.side_effect = httpx.ReadTimeout('offline')
        with patch('app.llm.client.time.sleep'):
            with self.assertRaises(httpx.ReadTimeout):
                self.call()
        self.assertEqual(self.post.call_count, 3)
        self.assertEqual(self.audit.call_count, 3)

    def test_cancelled_success_written_to_existing_pg_audit(self):
        # Restore the real audit writer, keeping the provider as a fake.
        self.audit.side_effect = lambda **kw: LLMClient._record_attempt_audit(self.client, **kw)
        with self.assertRaises(LLMCallCancelled):
            checks = [True, False]
            self.call(should_continue=lambda: checks.pop(0))
        try:
            with get_conn() as conn:
                rows = fetch_all(conn, 'SELECT logical_call_id, retry_index, prompt_tokens, completion_tokens, source_kind FROM llm_call_audit WHERE source_id = %s', (self.source_id,))
            self.assertEqual(len(rows), 1)
            self.assertEqual((rows[0]['source_kind'], rows[0]['prompt_tokens'], rows[0]['completion_tokens']), ('sandbox', 20, 8))
        finally:
            with get_conn() as conn:
                execute(conn, 'DELETE FROM llm_call_audit WHERE source_id = %s', (self.source_id,))
                conn.commit()

    def test_invalid_provider_json_is_audited_and_never_retried(self):
        self.post.return_value = httpx.Response(200, request=httpx.Request('POST', 'https://example.invalid'), content=b'{')
        with self.assertRaises(ValueError):
            self.call()
        self.assertEqual(self.post.call_count, 1)
        self.audit.assert_called_once()
        self.assertEqual(self.audit.call_args.kwargs['status_code'], 200)
