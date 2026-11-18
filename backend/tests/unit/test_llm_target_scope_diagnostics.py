"""Target scope diagnostics use only synthetic provider replies, never raw text logs."""
from tests.support import test_env  # noqa: F401

import hashlib
import json
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.services.authoring_target_scope import TargetScopeOutput
from tests.unit import test_llm_form_describe_diagnostics as describe_tests


class TargetScopeDiagnosticsTests(unittest.TestCase):
    setUp = describe_tests.FormDescribeDiagnosticsTests.setUp

    def arguments(self, raw, *, name='submit_target_scope_v1'):
        describe_tests.FormDescribeDiagnosticsTests.arguments(self, raw, name=name)

    def call(self):
        return describe_tests.FormDescribeDiagnosticsTests.call(self, model=TargetScopeOutput)

    def failure(self, raw, error=ValidationError):
        self.arguments(raw)
        with patch('app.llm.registry_runtime._write_evaluation_capture') as writer, \
                self.assertLogs('app.llm.client', 'WARNING') as logs:
            with self.assertRaises(error) as raised:
                self.call()
            writer.assert_not_called()
        lines = [line for line in logs.output if 'target_scope_structured_failure ' in line]
        self.assertEqual(len(lines), 1)
        payload = json.loads(lines[0].split('target_scope_structured_failure ', 1)[1])
        self.assertEqual(payload['exception_type'], error.__name__)
        self.assertEqual(payload['raw_length'], len(raw))
        self.assertEqual(payload['raw_sha256'], hashlib.sha256(raw.encode()).hexdigest())
        self.assertLessEqual(len(payload['safe_fragment']), 3000)
        self.assertIsInstance(raised.exception, error)
        return payload, '\n'.join(logs.output)

    def test_validation_loc_and_original_tool_argument_structure_without_free_text(self):
        raw = json.dumps(dict(status='suggested', source_id='synthetic-source',
            field_values={}, author_quote='synthetic-author-secret', unsupported_conditions=[]))
        payload, log = self.failure(raw)
        self.assertIn(dict(type='missing', loc=['nonmatching_policy']), payload['errors'])
        self.assertIn(dict(type='missing', loc=['nonmatching_author_quote']), payload['errors'])
        fragment = json.loads(payload['safe_fragment'])
        self.assertEqual(fragment['source_id'], dict(type='string', length=16))
        self.assertEqual(fragment['field_values'], {})
        self.assertEqual(payload['raw_source'], 'tool_arguments')
        self.assertNotIn('synthetic-author-secret', log)
        self.assertNotIn('synthetic-transport-credential', log)

    def test_nested_free_text_unknown_keys_and_validation_locations_are_redacted(self):
        raw = json.dumps(dict(status='bad', source_id=None, field_values={
            'https://host.invalid/dynamic-secret': {'value':'nested-credential-secret'}},
            author_quote='Bearer author-secret', unsupported_conditions=['condition-secret'],
            nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None,
            target_class=dict(class_name='class-secret', author_quote='quote-secret'),
            api_key=dict(author_quote='nested-secret')))
        payload, log = self.failure(raw)
        self.assertIn(dict(type='list_type', loc=['field_values', '<field>']), payload['errors'])
        fragment = json.loads(payload['safe_fragment'])
        self.assertEqual(fragment['target_class']['class_name'], dict(type='string', length=12))
        for value in ('dynamic-secret', 'nested-credential-secret', 'author-secret', 'condition-secret',
                      'class-secret', 'quote-secret', 'nested-secret', 'https://'):
            self.assertNotIn(value, log)

    def test_malformed_json_is_only_punctuation_and_position(self):
        raw = '{"status":"unsafe-text", "author_quote":"header-secret'
        payload, log = self.failure(raw, json.JSONDecodeError)
        self.assertEqual(payload['fragment_kind'], 'structure_only')
        self.assertIn('json_error', payload)
        self.assertNotIn('unsafe-text', log)
        self.assertNotIn('header-secret', log)

    def test_success_does_not_log_diagnostics(self):
        self.arguments(json.dumps(dict(status='unsupported', source_id=None, field_values={},
            author_quote='synthetic', unsupported_conditions=['synthetic'],
            nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None)))
        with patch('app.llm.client.logging.getLogger') as logger:
            result, _ = self.call()
        self.assertEqual(result['status'], 'unsupported')
        logger.return_value.warning.assert_not_called()

    def test_diagnostic_failure_does_not_replace_original_validation_error(self):
        self.arguments('{"status":"bad"}')
        with patch('app.llm.form_describe_diagnostics.target_scope_failure_log',
                   side_effect=RuntimeError('logger failed')):
            with self.assertRaises(ValidationError):
                self.call()


if __name__ == '__main__':
    unittest.main()
