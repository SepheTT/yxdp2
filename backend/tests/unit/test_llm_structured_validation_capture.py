"""Schema failures retain the successful transport and pre-coercion output."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.schemas.authoring_assist import ReferenceSuggestionOutput
from tests.unit.test_llm_client_determinism import _settings
from tests.unit.test_llm_client_visual_exact import _resolved


class StructuredValidationCaptureTests(unittest.TestCase):
    def setUp(self):
        self.task = 'general_capability_authoring_v1'
        self.resolved = replace(_resolved(capability='chat', task_name=self.task),
            model_name='qwen3.6-35b-a3b', api_key='synthetic-capture-secret')
        self.client = LLMClient.__new__(LLMClient)
        self.client.settings = _settings()
        self.client._http = MagicMock()
        self.raw = dict(reviewed_ids='["R00001"]', aspects=json.dumps([
            dict(aspect_id='a', suggested=[dict(id='R00001', reason='原文', dependency='invalid')], possible=[])]))
        self.body = dict(id='provider-response', choices=[dict(finish_reason='stop', message=dict(
            content='', tool_calls=[dict(id='tool', type='function', function=dict(
                name='submit_reference_scope_v1', arguments=json.dumps(self.raw, ensure_ascii=False)))]))],
            usage=dict(prompt_tokens=10, completion_tokens=5))
        response = self.client._http.post.return_value
        response.status_code = 200
        response.json.return_value = self.body
        self.audit = self.enterContext(patch.object(self.client, '_record_attempt_audit'))
        self.enterContext(patch('app.llm.client.get_effective_qwen36_thinking_mode', return_value=('disabled', 'test')))

    def call(self):
        return self.client.call_structured_exact(task_name=self.task, resolved=self.resolved,
            context=dict(author_text='合成作者原文'), output_model=ReferenceSuggestionOutput,
            source_context=dict(source_kind='sandbox', source_id='synthetic:validation', user_id='actor'),
            max_attempts=1)

    def test_failure_captures_original_decoded_response_raw_and_each_schema_error(self):
        original = deepcopy(self.raw)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,
                {'LLM_EVALUATION_CAPTURE_DIR': directory}):
            with self.assertRaises(ValidationError) as raised:
                self.call()
            files = list(Path(directory).glob('*.json'))
            self.assertEqual(len(files), 1)
            saved = json.loads(files[0].read_text())
            self.assertEqual(saved['response'], self.body)
            failure = saved['structured_validation']
            self.assertEqual(failure['raw_before_container_coercion'], original)
            self.assertIsInstance(failure['raw_before_container_coercion']['aspects'], str)
            self.assertEqual(failure['errors'], json.loads(raised.exception.json(include_url=False)))
            self.assertEqual(failure['errors'][0]['loc'], ['aspects', 0, 'suggested', 0, 'dependency'])
            self.assertIn('input', failure['errors'][0])
            self.assertIn('ctx', failure['errors'][0])
            self.assertEqual(failure['output_model'], 'ReferenceSuggestionOutput')
            self.assertEqual(failure['source_context']['source_id'], 'synthetic:validation')
            self.assertEqual(len(failure['prompt_hash']), 64)
            self.assertEqual(len(failure['request_hash']), 64)
            self.assertEqual(saved['attempt'], 0)
            self.assertTrue(saved['logical_call_id'].startswith('llml_'))
            self.assertNotIn('synthetic-capture-secret', files[0].read_text())
            self.assertNotIn('authorization', files[0].read_text().lower())
            self.assertNotIn('headers', saved['request'])
        self.client._http.post.assert_called_once()
        self.audit.assert_called_once()
        self.assertEqual(self.audit.call_args.kwargs['status_code'], 200)
        self.assertIsNone(self.audit.call_args.kwargs['error'])

    def test_without_opt_in_preserves_failure_and_never_calls_capture_writer(self):
        with patch.dict(os.environ, {'LLM_EVALUATION_CAPTURE_DIR': ''}), \
                patch('app.llm.registry_runtime._write_evaluation_capture') as capture:
            with self.assertRaises(ValidationError):
                self.call()
            capture.assert_not_called()
        self.audit.assert_called_once()

    def test_capture_enabled_success_has_one_http_and_one_success_audit(self):
        output = dict(reviewed_ids=['R00001'], aspects=[dict(aspect_id='a', suggested=[], possible=[])])
        self.body['choices'][0]['message']['tool_calls'][0]['function']['arguments'] = json.dumps(output)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,
                {'LLM_EVALUATION_CAPTURE_DIR': directory}):
            parsed, _ = self.call()
            self.assertEqual(parsed, output)
            self.assertEqual(list(Path(directory).glob('*.json')), [])
        self.client._http.post.assert_called_once()
        self.audit.assert_called_once()
        self.assertIsNone(self.audit.call_args.kwargs['error'])

    def test_capture_write_failure_does_not_mask_schema_error_and_marks_missing_evidence(self):
        with patch.dict(os.environ, {'LLM_EVALUATION_CAPTURE_DIR': '/synthetic/capture'}), \
                patch('app.llm.registry_runtime._write_evaluation_capture', side_effect=OSError('synthetic write failure')):
            with self.assertLogs('app.llm.client', level='WARNING') as logs:
                with self.assertRaises(ValidationError) as raised:
                    self.call()
            self.assertEqual(raised.exception.evaluation_capture_status, 'failed')
            self.assertEqual(len(raised.exception.errors()), 1)
            self.assertTrue(any('structured_validation_capture_failed' in line for line in logs.output))
            self.assertTrue(all('合成作者原文' not in line and 'synthetic-capture-secret' not in line for line in logs.output))
        self.client._http.post.assert_called_once()
        self.audit.assert_called_once()


if __name__ == '__main__':
    unittest.main()
