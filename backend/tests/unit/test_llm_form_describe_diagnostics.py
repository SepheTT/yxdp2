"""Describe failures exercise the real exact client with synthetic HTTP responses."""
from tests.support import test_env  # noqa: F401
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.schemas.authoring_assist import ReferenceSuggestionOutput
from app.schemas.authoring_form import FormDescribeOutput
from tests.unit.test_llm_client_determinism import _settings
from tests.unit.test_llm_client_visual_exact import _resolved


class FormDescribeDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.task = 'general_capability_authoring_v1'
        self.resolved = replace(_resolved(capability='chat', task_name=self.task),
            model_name='qwen3.6-35b-a3b', api_key='synthetic-transport-credential')
        self.client = LLMClient.__new__(LLMClient)
        self.client.settings = _settings()
        self.client._http = MagicMock()
        self.body = dict(choices=[dict(finish_reason='stop', message=dict(content='', tool_calls=[]))],
            usage=dict(prompt_tokens=10, completion_tokens=5))
        response = self.client._http.post.return_value
        response.status_code = 200
        response.json.return_value = self.body
        self.enterContext(patch.object(self.client, '_record_attempt_audit'))
        self.enterContext(patch('app.llm.client.get_effective_qwen36_thinking_mode', return_value=('disabled', 'test')))
        self.enterContext(patch.dict(os.environ, {'LLM_EVALUATION_CAPTURE_DIR': ''}))

    def arguments(self, raw, *, name='submit_form_sections_v1'):
        self.body['choices'][0]['message']['tool_calls'] = [dict(type='function',
            function=dict(name=name, arguments=raw))]

    def call(self, model=FormDescribeOutput):
        return self.client.call_structured_exact(task_name=self.task, resolved=self.resolved,
            context=dict(user_text='合成作者原文'), output_model=model,
            source_context=dict(source_kind='sandbox', source_id='synthetic:describe', user_id='actor'),
            max_attempts=1)

    def failure(self, raw, error=ValidationError):
        self.arguments(raw)
        with patch('app.llm.registry_runtime._write_evaluation_capture') as writer, \
                self.assertLogs('app.llm.client', 'WARNING') as logs:
            with self.assertRaises(error) as raised:
                self.call()
            writer.assert_not_called()
        lines = [line for line in logs.output if 'form_describe_structured_failure ' in line]
        self.assertEqual(len(lines), 1)
        self.assertNotIn('\n', lines[0])
        payload = json.loads(lines[0].split('form_describe_structured_failure ', 1)[1])
        self.assertEqual(payload['source_id'], 'synthetic:describe')
        self.assertTrue(payload['logical_call_id'].startswith('llml_'))
        self.assertEqual(payload['exception_type'], error.__name__)
        self.assertEqual(payload['raw_length'], len(raw))
        self.assertEqual(payload['raw_sha256'], hashlib.sha256(raw.encode()).hexdigest())
        self.assertLessEqual(len(payload['safe_fragment']), 3000)
        return payload, raised.exception, '\n'.join(logs.output)

    def test_validation_failure_keeps_safe_arguments_and_error_field_without_input_or_ctx(self):
        raw = json.dumps(dict(processing='bad', multi_step=False, name='合成名称',
            sections=dict(purpose=['合成原话']), writing_sections=[dict(requirement='缺少标题')]), ensure_ascii=False)
        payload, exc, log = self.failure(raw)
        fragment = json.loads(payload['safe_fragment'])
        self.assertEqual(fragment['sections']['purpose'], [dict(type='string', length=len('合成原话'))])
        self.assertEqual(fragment['processing'], dict(type='string', length=3))
        self.assertFalse(fragment['multi_step'])
        self.assertEqual(payload['fragment_kind'], 'redacted_structure')
        self.assertNotIn('合成原话', log)
        self.assertIn(dict(type='literal_error', loc=['processing']), payload['errors'])
        self.assertIn(dict(type='missing', loc=['writing_sections', 0, 'title']), payload['errors'])
        self.assertNotIn('input_value', log)
        self.assertNotIn('ctx', log)
        self.assertIsInstance(exc, ValidationError)
        self.assertFalse(payload['truncated'])

    def test_nested_credentials_headers_and_urls_are_removed_in_short_payload(self):
        forbidden = ['nested-credential-value', 'list-credential-value', 'header-credential-value',
            'url-credential-value', 'dynamic-key-credential']
        raw = json.dumps(dict(processing='bad', multi_step=False,
            name='安全名称',
            sections=dict(purpose=['安全原话', '前缀 https://host.invalid/url-credential-value 后缀']),
            diagnostics=dict(api_key=dict(children=['nested-credential-value']),
                token=['list-credential-value'], headers=dict(custom='header-credential-value'),
                endpoint='https://host.invalid/url-credential-value',
                text='前缀 https://host.invalid/url-credential-value 后缀',
                **{'https://host.invalid/dynamic-key-credential': 'value'})))
        payload, _, log = self.failure(raw)
        for secret in forbidden:
            self.assertNotIn(secret, log)
        self.assertNotIn('https://', log)
        self.assertNotIn('synthetic-transport-credential', log)
        self.assertEqual(json.loads(payload['safe_fragment'])['name'], dict(type='string', length=4))
        self.assertFalse(payload['truncated'])

    def test_bare_keys_and_unknown_fields_remove_their_entire_subtree(self):
        raw = json.dumps(dict(processing='bad', multi_step=False, name='安全名称',
            sections=dict(purpose=['安全原话'], key=dict(purpose=['bare-key-credential']),
                keys=[dict(purpose=['bare-keys-credential'])],
                unexpected=dict(purpose=['unknown-field-credential'])),
            task_intent=dict(kind='writing', source_quotes=['安全依据'],
                key='nested-bare-credential')))
        payload, _, log = self.failure(raw)
        self.assertEqual(json.loads(payload['safe_fragment'])['task_intent']['source_quotes'],
            [dict(type='string', length=4)])
        self.assertFalse(payload['truncated'])
        for secret in ('bare-key-credential', 'bare-keys-credential', 'unknown-field-credential', 'nested-bare-credential'):
            self.assertNotIn(secret, log)

    def test_secrets_crossing_fragment_boundary_are_redacted_before_truncation(self):
        prefix = json.dumps(dict(processing='bad', multi_step=False, name=''), separators=(',', ':'))[:-2]
        raw = json.dumps(dict(processing='bad', multi_step=False,
            name='x' * (2992 - len(prefix) - len(' Bearer ')) + ' Bearer credential-at-boundary ' + 'x' * 500),
            separators=(',', ':'))
        self.assertEqual(raw.index('credential-at-boundary'), 2992)
        payload, _, log = self.failure(raw)
        self.assertNotIn('credential-at-boundary', log)
        self.assertNotIn('credential-at-', log)
        self.assertFalse(payload['truncated'], 'opaque text should fit even when the original crosses the limit')

    def test_free_text_credentials_are_opaque_even_with_inline_json_plain_key_or_lowercase_bearer(self):
        samples = ['说明 {"api_key":"synthetic-inline-credential"}',
            '说明 key=synthetic-plain-credential', '说明 bearer synthetic-bearer-credential']
        for text in samples:
            with self.subTest(text=text):
                raw = json.dumps(dict(processing='bad', multi_step=False, name=text,
                    sections=dict(purpose=[text]), writing_sections=[dict(title='正文', requirement=text)]))
                payload, _, log = self.failure(raw)
                fragment = json.loads(payload['safe_fragment'])
                self.assertEqual(fragment['name'], dict(type='string', length=len(text)))
                self.assertEqual(fragment['writing_sections'][0]['requirement'], dict(type='string', length=len(text)))
                for secret in ('synthetic-inline-credential', 'synthetic-plain-credential', 'synthetic-bearer-credential'):
                    self.assertNotIn(secret, log)

    def test_large_structure_is_bounded_after_opaque_projection(self):
        raw = json.dumps(dict(processing='bad', multi_step=False, name='synthetic-opaque-credential',
            sections=dict(purpose=['说明 {"key":"synthetic-opaque-credential"}'] * 250)))
        payload, _, log = self.failure(raw)
        self.assertTrue(payload['truncated'])
        self.assertEqual(len(payload['safe_fragment']), 3000)
        self.assertNotIn('synthetic-opaque-credential', log)

    def test_number_values_are_opaque_and_bool_null_remain_structural(self):
        raw = json.dumps(dict(processing='bad', multi_step=False, name=123456789,
            batch_plan=None, sections=dict(purpose=[987654321])))
        payload, _, log = self.failure(raw)
        fragment = json.loads(payload['safe_fragment'])
        self.assertEqual(fragment['name'], dict(type='number', length=9))
        self.assertIsNone(fragment['batch_plan'])
        self.assertNotIn('123456789', log)
        self.assertNotIn('987654321', log)

    def test_invalid_json_keeps_only_structure_and_original_error_position(self):
        raw = '{"name":"unsafe-text", "headers":{"x":"header-secret"}, "url":"https://host/secret", "token": '
        payload, exc, log = self.failure(raw, json.JSONDecodeError)
        self.assertEqual(payload['fragment_kind'], 'structure_only')
        self.assertIn('{', payload['safe_fragment'])
        self.assertEqual(payload['json_error']['pos'], len(raw))
        self.assertIsInstance(exc, json.JSONDecodeError)
        for text in ('unsafe-text', 'header-secret', 'https://', 'host/secret'):
            self.assertNotIn(text, log)

    def test_content_fallback_is_observed_when_named_arguments_are_absent(self):
        raw = '{"processing":"bad", "multi_step":false, "name":"合成名称"}'
        self.arguments('{"password":"unrelated-tool-secret"}', name='unrelated_tool')
        self.body['choices'][0]['message']['content'] = raw
        with self.assertLogs('app.llm.client', 'WARNING') as logs, self.assertRaises(ValidationError):
            self.call()
        self.assertIn(hashlib.sha256(raw.encode()).hexdigest(), '\n'.join(logs.output))
        self.assertNotIn('unrelated-tool-secret', '\n'.join(logs.output))

    def test_stringified_nested_json_is_redacted_recursively(self):
        raw = json.dumps(dict(processing='bad', multi_step=False, name='合成',
            sections=json.dumps(dict(purpose=['原话'], api_key=dict(value='stringified-credential')))))
        payload, _, log = self.failure(raw)
        self.assertEqual(json.loads(payload['safe_fragment'])['sections'],
            dict(type='string', length=len(json.loads(raw)['sections'])))
        self.assertNotIn('原话', log)
        self.assertNotIn('stringified-credential', log)

    def test_dynamic_validation_locations_do_not_echo_untrusted_keys(self):
        raw = json.dumps(dict(processing='encounter', multi_step=False, name='合成',
            task_intent=dict(kind='writing', source_quotes=['依据'],
                **{'https://host.invalid/location-secret': 'location-value'})))
        payload, _, log = self.failure(raw)
        self.assertNotIn('location-secret', log)
        self.assertNotIn('location-value', log)
        self.assertEqual(payload['errors'][0]['loc'], ['task_intent', '<field>'])

    def test_describe_success_is_quiet_and_reference_failure_has_its_own_event(self):
        with patch('app.llm.client.logging.getLogger') as logger:
            self.arguments(json.dumps(dict(processing='encounter', multi_step=False, name='合成', sections={})))
            output, _ = self.call()
            self.assertEqual(output['processing'], 'encounter')
            self.arguments('{"reviewed_ids":"invalid"}', name='submit_reference_scope_v1')
            with self.assertRaises(ValidationError):
                self.call(ReferenceSuggestionOutput)
            self.assertEqual(logger.return_value.warning.call_count, 1)
            self.assertEqual(logger.return_value.warning.call_args.args[1], 'reference_suggestion_structured_failure')

    def test_diagnostic_failure_does_not_replace_original_schema_error(self):
        self.arguments('{"processing":"bad"}')
        with patch('app.llm.form_describe_diagnostics.describe_failure_log', side_effect=RuntimeError('logger failed')):
            with self.assertRaises(ValidationError):
                self.call()

    def test_opt_in_file_capture_remains_available_for_describe(self):
        self.arguments('{"processing":"bad"}')
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'LLM_EVALUATION_CAPTURE_DIR': directory}):
            with self.assertLogs('app.llm.client', 'WARNING'), self.assertRaises(ValidationError):
                self.call()
            self.assertEqual(len(list(Path(directory).glob('*.json'))), 1)


if __name__ == '__main__':
    unittest.main()
