"""Safe response classifications plus persisted target/attempt/API projection."""
import json
import unittest
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

from tests.unit import test_authoring_analysis as fixtures
from app.services.authoring_annotation_service import AnnotationOutputError, parse_annotation_submission


class SubmissionDiagnosticsTests(unittest.TestCase):
    def test_failure_classifications_never_include_payload(self):
        base = fixtures.response()
        call = base['tool_calls'][0]
        cases = [
            ('invalid_finish_reason', dict(finish_reason='length')),
            ('non_empty_content', dict(content='private original or provider explanation')),
            ('tool_call_count', dict(raw_tool_calls=[])),
            ('tool_call_count', dict(tool_calls=base['tool_calls'] * 2)),
            ('tool_call_name', dict(tool_calls=[dict(call, name='execute')])),
            ('arguments_type', dict(tool_calls=[dict(call, arguments={})])),
            ('arguments_json', dict(tool_calls=[dict(call, arguments='{private')])),
            ('arguments_keys', dict(tool_calls=[dict(call, arguments='[]')])),
            ('arguments_keys', dict(tool_calls=[dict(call, arguments='{}')])),
            ('arguments_keys', dict(tool_calls=[dict(call, arguments=json.dumps(dict(
                annotations=[], required_information=[], replacement='private')))])),
            ('schema_error', dict(tool_calls=[dict(call, arguments=json.dumps(dict(
                annotations=[{'private': 'original'}], required_information=[])))])),
        ]
        for category, changes in cases:
            with self.subTest(category=category), self.assertRaises(AnnotationOutputError) as caught:
                parse_annotation_submission({**base, **changes})
            self.assertEqual(str(caught.exception), 'analysis_' + category)
            self.assertEqual(caught.exception.reason_code, str(caught.exception))

    def test_single_submit_stop_and_tool_calls_accepted(self):
        for finish in ('stop', 'tool_calls'):
            output = parse_annotation_submission({**fixtures.response(), 'finish_reason': finish})
            self.assertEqual(output.annotations, ())
            self.assertEqual(output.required_information, ())


class PersistedDiagnosticsTests(unittest.TestCase):
    setUp = fixtures.AnalysisTests.setUp
    tearDown = fixtures.AnalysisTests.tearDown
    begin = fixtures.AnalysisTests.begin
    run_target = fixtures.AnalysisTests.run_target

    def test_category_persisted_without_raw_response(self):
        self.model.chat_tools_exact.return_value = {**fixtures.response(), 'content': 'PRIVATE-PAYLOAD'}
        state = self.run_target(self.begin(targets=['t0']))
        target = state.targets[0]
        self.assertEqual(target.reason_code, 'analysis_non_empty_content')
        attempts = json.loads(target.attempts_json)
        self.assertEqual(attempts['a1']['reason_code'], target.reason_code)
        self.assertNotIn('PRIVATE-PAYLOAD', state.model_dump_json())
        self.assertIsNone(state.message)
        self.assertFalse(target.model_analyzed)

    def test_required_information_quote_mismatch_is_failed(self):
        self.model.chat_tools_exact.return_value = fixtures.response(dict(required_information=[dict(
            section='checks', field_key='checks', quote='private absent quote', label='年龄')]))
        state = self.run_target(self.begin(targets=['t0']))
        self.assertEqual(state.targets[0].reason_code, 'analysis_envelope_quote_mismatch')

    def test_other_envelope_error_is_safe_and_not_completed(self):
        state = self.begin(targets=['t0'])
        with patch.object(self.service, '_envelope', side_effect=ValueError('PRIVATE-PAYLOAD')):
            state = self.run_target(state)
        self.assertEqual(state.targets[0].reason_code, 'analysis_envelope_error')
        self.assertNotIn('PRIVATE-PAYLOAD', state.model_dump_json())


class FrontendFailureMessageTests(unittest.TestCase):
    def test_safe_plain_language_failure_component(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        result = subprocess.run([str(frontend / 'node_modules/.bin/tsx'),
            'src/components/skill-studio/authoring-v3/AnalysisFailureMessage.test.tsx'],
            cwd=frontend, env=dict(os.environ), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('pass 3', result.stdout)
