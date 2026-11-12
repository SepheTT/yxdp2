import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from app.core.forbidden_models import ForbiddenModelError
from app.llm.client import LLMCallCancelled, _task_max_tokens
from app.llm.provider_quota import ProviderQuotaExhausted
from app.services import llm_registry_service as registry
from app.services import system_settings_service as settings_service
from app.services.check_runner import llm


class CheckRunnerRouteTests(unittest.TestCase):
    def row(self, model_id='model-1'):
        return {'model_id': model_id, 'model_name': 'qwen3.8-27b', 'model_alias': 'model',
                'capabilities': ['chat'], 'api_base': 'https://provider.invalid/v1'}

    def test_routes_created_and_existing_routes_are_idempotent(self):
        conn = object()
        with patch.object(registry, 'fetch_all', return_value=[self.row()]), \
             patch.object(llm, 'fetch_one', return_value=None), \
             patch.object(registry, 'seed_task_route_if_missing') as upsert:
            self.assertEqual(llm.ensure_routes(conn), 'model-1')
            self.assertEqual({c.kwargs['task_name'] for c in upsert.call_args_list},
                             set(llm.TASKS))
            self.assertEqual(upsert.call_count, 3)
            for call in upsert.call_args_list:
                self.assertIs(call.args[0], conn)
                self.assertEqual(call.kwargs['model_id'], 'model-1')
                self.assertEqual(call.kwargs['capability'], 'chat')
        with patch.object(registry, 'fetch_all', return_value=[self.row()]), \
             patch.object(llm, 'fetch_one', return_value={**self.row(), 'capability': 'chat'}), \
             patch.object(registry, 'seed_task_route_if_missing') as upsert:
            self.assertEqual(llm.ensure_routes(conn), 'model-1')
            upsert.assert_not_called()

    def test_missing_chat_model_is_rejected(self):
        for rows in ([], [{**self.row(), 'capabilities': ['vision']}]):
            with self.subTest(rows=rows), patch.object(registry, 'fetch_all', return_value=rows), \
                 patch.object(llm, 'fetch_one', return_value=None), \
                 patch.object(registry, 'seed_task_route_if_missing') as upsert:
                with self.assertRaisesRegex(ValueError, 'NOT_REGISTERED'):
                    llm.ensure_routes(object())
                upsert.assert_not_called()

    def test_multiple_providers_require_one_existing_choice(self):
        rows = [self.row(), self.row('model-2')]
        for routes in ([None, None, None], [rows[0], rows[1], None]):
            with self.subTest(routes=routes), patch.object(registry, 'fetch_all', return_value=rows), \
                 patch.object(llm, 'fetch_one', side_effect=routes), \
                 patch.object(registry, 'seed_task_route_if_missing') as upsert:
                with self.assertRaisesRegex(ValueError, 'AMBIGUOUS'):
                    llm.ensure_routes(object())
                upsert.assert_not_called()
        # Even a prior explicit task choice cannot disambiguate two defaults.
        with patch.object(registry, 'fetch_all', return_value=rows), \
             patch.object(llm, 'fetch_one', side_effect=[{**rows[1], 'capability': 'chat'}, None, None]):
            with self.assertRaisesRegex(ValueError, 'AMBIGUOUS'):
                llm.ensure_routes(object())

    def test_existing_explicit_route_or_capability_is_preserved(self):
        for route in ({**self.row('old-model'), 'capability': 'chat'},
                      {**self.row(), 'capability': 'embedding'}):
            with self.subTest(route=route), patch.object(registry, 'fetch_all', return_value=[self.row()]), \
                 patch.object(llm, 'fetch_one', return_value=route), \
                 patch.object(registry, 'seed_task_route_if_missing') as upsert:
                llm.ensure_routes(object())
                upsert.assert_not_called()

    def test_existing_routes_and_selected_provider_pass_policy_gates(self):
        for gate in ('assert_model_allowed', 'assert_api_base_allowed'):
            for route in (None, {**self.row(), 'capability': 'chat'}):
                with self.subTest(gate=gate, route=route), \
                     patch.object(registry, 'fetch_all', return_value=[self.row()]), \
                     patch.object(llm, 'fetch_one', return_value=route), \
                     patch.object(registry if route is None else llm, gate, side_effect=ForbiddenModelError('blocked')), \
                     patch.object(registry, 'seed_task_route_if_missing') as upsert:
                    with self.assertRaises(ForbiddenModelError):
                        llm.ensure_routes(object())
                    upsert.assert_not_called()

    def test_resolve_ensures_before_exact_lookup_for_each_call(self):
        target = SimpleNamespace(model_name='qwen3.8-27b', api_base=self.row()['api_base'])
        conn = object()
        events = []
        with patch.object(llm, 'ensure_routes', side_effect=lambda c: events.append(('ensure', c))), \
             patch.object(registry, 'resolve_provider_for_exact_task_route',
                          side_effect=lambda *a, **kw: (events.append(('resolve', kw['task_name'])), target)[1]) as exact, \
             patch.object(registry, 'resolve_provider_for_task', side_effect=AssertionError('fallback')):
            for task in (llm.SCOPE_TASK, llm.CELLS_TASK):
                self.assertIs(llm.resolve(conn, task), target)
                self.assertEqual(exact.call_args.kwargs, {'task_name': task, 'capability': 'chat'})
        self.assertEqual(events, [('ensure', conn), ('resolve', llm.SCOPE_TASK),
                                  ('ensure', conn), ('resolve', llm.CELLS_TASK)])

    def test_resolve_rejects_wrong_model_and_policy_failures(self):
        target = SimpleNamespace(model_name='other-model', api_base=self.row()['api_base'])
        with patch.object(llm, 'ensure_routes'), \
             patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=target):
            self.assertIs(llm.resolve(object(), llm.SCOPE_TASK), target)
            target.model_name = 'qwen3.8-27b'
            for gate in ('assert_model_allowed', 'assert_api_base_allowed'):
                with self.subTest(gate=gate), patch.object(llm, gate, side_effect=ForbiddenModelError('blocked')):
                    with self.assertRaises(ForbiddenModelError):
                        llm.resolve(object(), llm.CELLS_TASK)

    def test_unknown_task_is_rejected_before_ensure(self):
        with patch.object(llm, 'ensure_routes') as ensure:
            with self.assertRaisesRegex(ValueError, 'TASK_UNKNOWN'):
                llm.resolve(object(), 'unknown-task')
            ensure.assert_not_called()

    def test_tasks_disable_thinking_and_use_explicit_output_budget(self):
        for task in llm.TASKS:
            with self.subTest(task=task), patch.object(settings_service, '_read_setting',
                                                      side_effect=AssertionError('global override')):
                self.assertEqual(settings_service.get_effective_qwen36_thinking_mode(task_name=task)[0], 'disabled')
                self.assertEqual(_task_max_tokens(task, 2000), 8000)

    def test_startup_missing_model_is_logged_with_transaction_rollback(self):
        source = Path(__file__).resolve().parents[2] / 'app' / 'main.py'
        tree = ast.parse(source.read_text())
        blocks = []
        for node in ast.walk(tree):
            body = getattr(node, 'body', None)
            if not isinstance(body, list):
                continue
            for i, stmt in enumerate(body[:-1]):
                if isinstance(stmt, ast.ImportFrom) and stmt.module == 'app.services.check_runner.llm':
                    blocks.append(body[i:i + 2])
        self.assertEqual(len(blocks), 1)
        conn, logger = Mock(), Mock()
        conn.transaction.return_value.__enter__ = Mock()
        conn.transaction.return_value.__exit__ = Mock(return_value=False)
        with patch.object(llm, 'ensure_routes', side_effect=ValueError('CHECK_RUNNER_QWEN_NOT_REGISTERED')) as ensure:
            exec(compile(ast.Module(body=blocks[0], type_ignores=[]), str(source), 'exec'),
                 {'conn': conn, 'logger': logger})
        ensure.assert_called_once_with(conn)
        logger.error.assert_called_once()
        self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0], ValueError)


class CheckRunnerCallTests(unittest.TestCase):
    def setUp(self):
        self.conn = object()
        self.messages = [{'role': 'user', 'content': '检查一'}]
        self.tool = {'type': 'function', 'function': {'name': 'submit_cells', 'parameters': {'type': 'object'}}}
        self.source_context = {'source_kind': 'general_run', 'source_id': 'run-1'}
        self.client = Mock()
        self.client.chat_tools_exact.return_value = {
            'tool_calls': [{'name': 'submit_cells', 'arguments': {'cells': []}}],
            'usage': {'completion_tokens': 10}, 'logical_call_id': 'call-1',
        }
        self.target = SimpleNamespace(model_name='qwen3.8-27b')
        self.client.chat_tools_exact.return_value['model_name'] = self.target.model_name
        self.resolve = patch.object(llm, 'resolve', return_value=self.target).start()
        self.addCleanup(patch.stopall)

    def call(self, **kwargs):
        return llm.call_tool(self.conn, llm.CELLS_TASK, self.messages, self.tool,
                             source_context=self.source_context, client=self.client, **kwargs)

    def test_missing_or_different_identity_never_accepts_valid_tool_output(self):
        response = self.client.chat_tools_exact.return_value
        for name in (None, 'another-registered-model'):
            with self.subTest(model_name=name):
                response['model_name'] = name
                with self.assertRaisesRegex(ValueError, 'CHECK_RUNNER_MODEL_MISMATCH'):
                    self.call()

    def test_explicit_identity_mismatch_is_rejected_even_for_malformed_output(self):
        self.client.chat_tools_exact.return_value = {'model_name': 'another-registered-model', 'tool_calls': []}
        with self.assertRaisesRegex(ValueError, 'CHECK_RUNNER_MODEL_MISMATCH'):
            self.call()

    def test_only_matching_tool_is_accepted(self):
        self.client.chat_tools_exact.return_value['tool_calls'] = [
            {'name': 'other_tool', 'arguments': {'cells': []}}]
        self.assertIsNone(self.call())
        self.client.chat_tools_exact.return_value['tool_calls'].append(
            {'name': 'submit_cells', 'arguments': {'cells': []}})
        self.assertEqual(self.call().args, {'cells': []})

    def test_arguments_accept_json_object_and_dict_with_usage_and_call_id(self):
        for args in ('{"cells": []}', {'cells': []}, '{}'):
            with self.subTest(args=args):
                response = self.client.chat_tools_exact.return_value
                response['tool_calls'][0]['arguments'] = args
                result = self.call()
                self.assertIsInstance(result, llm.CallResult)
                self.assertEqual(result.args, {} if args == '{}' else {'cells': []})
                self.assertIs(result.usage, response['usage'])
                self.assertEqual(result.logical_call_id, 'call-1')

    def test_invalid_arguments_or_response_return_none(self):
        for args in ([], '[]', 'null', '1', '"text"', '{broken', None):
            with self.subTest(args=args):
                self.client.chat_tools_exact.return_value['tool_calls'][0]['arguments'] = args
                self.assertIsNone(self.call())
        for response in (None, [], {}, {'tool_calls': []}, {'tool_calls': 'bad'},
                         {'tool_calls': [None, {}, 'bad'], 'model_name': 'qwen3.8-27b'}):
            with self.subTest(response=response):
                if isinstance(response, dict):response['model_name'] = self.target.model_name
                self.client.chat_tools_exact.return_value = response
                self.assertIsNone(self.call())

    def test_callback_budget_and_context_are_forwarded_unchanged(self):
        should_continue = Mock(return_value=True)
        self.call(should_continue=should_continue, budget_seconds=17)
        self.resolve.assert_called_once_with(self.conn, llm.CELLS_TASK)
        self.client.chat_tools_exact.assert_called_once_with(
            task_name=llm.CELLS_TASK, resolved=self.target, messages=self.messages,
            tools=[self.tool], source_context=self.source_context,
            should_continue=should_continue, budget_seconds=17)
        should_continue.assert_not_called()

    def test_default_budget_and_optional_audit_id(self):
        response = self.client.chat_tools_exact.return_value
        response.pop('logical_call_id')
        self.assertIsNone(self.call().logical_call_id)
        self.assertEqual(self.client.chat_tools_exact.call_args.kwargs['budget_seconds'], 300)

    def test_default_client_uses_existing_cached_client(self):
        with patch('app.llm.client.get_llm_client', return_value=self.client) as get_client:
            result = llm.call_tool(self.conn, llm.SCOPE_TASK, self.messages, self.tool,
                                   source_context=self.source_context)
        self.assertEqual(result.args, {'cells': []})
        get_client.assert_called_once_with()

    def test_control_and_network_errors_propagate_unchanged(self):
        for error in (LLMCallCancelled('cancelled'), ProviderQuotaExhausted(status_code=429),
                      httpx.ConnectError('unavailable'), httpx.TimeoutException('deadline')):
            with self.subTest(error=type(error).__name__):
                self.client.chat_tools_exact.side_effect = error
                with self.assertRaises(type(error)) as caught:
                    self.call()
                self.assertIs(caught.exception, error)


if __name__ == '__main__':
    unittest.main()
