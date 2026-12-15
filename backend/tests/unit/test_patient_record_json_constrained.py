"""Syntax recovery uses fake transports; report evidence gates remain authoritative."""
from tests.support import test_env  # noqa: F401
import copy
import json
import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import httpx
import jsonschema
from app.core.config import get_settings
from app.llm.request_options import patient_record_schema_enabled
from app.services import patient_record_result_contract as gate
from app.services.material_blocks import report_json
from tests.unit import test_patient_record_material_blocks as base


def rejection(status=400, message='unsupported response_format'):
    request = httpx.Request('POST', 'http://fixture/v1/chat/completions')
    response = httpx.Response(status, request=request, text=message)
    return httpx.HTTPStatusError('fixture rejection', request=request, response=response)


class SyntaxTests(unittest.TestCase):
    def test_single_list_only_and_duplicate_keys_stay_strict(self):
        self.assertEqual(report_json.parse('[{"a":1}]'), {'a': 1})
        self.assertEqual(report_json.parse('[{"a":1},{"a":2}]'), [{'a': 1}, {'a': 2}])
        self.assertEqual(report_json.parse('[]'), [])
        with self.assertRaisesRegex(ValueError, 'duplicate_json_key'):
            report_json.parse('[{"a":1,"a":2}]')

    def test_schema_comes_from_shared_shape_and_contains_no_literal_values(self):
        example = gate.report_shape({'encounter_id': '', 'version_id': ''})
        example['new_shared_field'] = ['fixture']
        with patch.object(gate, 'report_shape', return_value=example):
            schema = gate.report_json_schema()
        self.assertEqual(schema['required'], [key for key in example if key != 'notes'])
        self.assertEqual(schema['properties']['new_shared_field'], {'type': 'array', 'items': {'type': 'string'}})
        self.assertEqual(schema['properties']['gaps']['items']['properties']['fact_ids']['items'], {'type': 'string'})
        self.assertNotIn('enum', json.dumps(schema))
        self.assertNotIn('fixture', json.dumps(schema))
        self.assertNotIn('f1', json.dumps(schema, ensure_ascii=False))
        self.assertFalse(schema['additionalProperties'])

    def test_schema_validates_nested_shared_shape_but_not_semantics(self):
        schema = gate.report_json_schema()
        jsonschema.Draft202012Validator.check_schema(schema)
        example = gate.report_shape({'encounter_id': 'e', 'version_id': 'v'})
        jsonschema.validate(example, schema)
        example['gaps'][0]['code'] = 'out_of_enum'
        jsonschema.validate(example, schema)
        example['facts'][0]['record_refs'][0]['source_ref'] = 1
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(example, schema)

    def test_absence_example_keeps_reference_objects_and_empty_id_lists(self):
        example = gate.report_shape({'encounter_id': 'e', 'version_id': 'v'})
        schema = gate.report_json_schema()
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(example, schema)
        self.assertEqual(example['facts'][0]['record_refs'], [dict(source_ref='<source_ref>')])
        self.assertIn('未见相应记载', example['notes'][0]['text'])
        self.assertEqual(example['notes'][0]['fact_ids'], [])
        self.assertEqual(example['gaps'][0], dict(code='record_evidence_missing', fact_ids=[], detail='缺少哪项病历记载'))
        self.assertNotIn('detail', schema['properties']['gaps']['items']['required'])
        self.assertEqual(schema['properties']['facts']['items']['properties']['record_refs']['items']['type'], 'object')
        for name in ('notes', 'gaps'):
            self.assertEqual(schema['properties'][name]['items']['properties']['fact_ids']['items'], dict(type='string'))
        for ledger in (True, False):
            prompt = gate.report_prompt({'encounter_id': 'e', 'version_id': 'v'}, ledger=ledger)
            self.assertIn('已查未见（not_found）', prompt)
            self.assertIn('不自建 fact 或编造 source_ref', prompt)
            self.assertIn('引用计算结果只需写 fact_id', prompt)

    def test_two_bounded_repairs_preserve_value_text(self):
        samples = {
            '{"a":[{"x":1} {"x":2}]}': {'a': [{'x': 1}, {'x': 2}]},
            '{"a":[1 2]}': {'a': [1, 2]},
            '{"a":"b" "c":1}': {'a': 'b', 'c': 1},
            '{"a":"患者说"不舒服"，需核对"}': {'a': '患者说"不舒服"，需核对'},
            '[{"a":"核对 "慎用""}]': {'a': '核对 "慎用"'},
        }
        for raw, expected in samples.items():
            with self.subTest(raw=raw):
                self.assertEqual(report_json.repair(raw), expected)

    def test_no_truncation_prose_key_or_duplicate_repair(self):
        for raw in ('{"a":"truncated', '{"a":1', '说明 {"a":1}', '{"a":1}说明',
                    '{"a":1,"a":2}', '{"a":"x" "a":"y"}',
                    '{"broken"key":1}', '{"a":"' + '药' * 200001):
            with self.subTest(length=len(raw)):
                self.assertIsNone(report_json.repair(raw))
        self.assertIsNone(report_json.repair('[' + ' '.join('1' for _ in range(50)) + ']'))

    def test_diagnostics_only_record_class_position_type_length(self):
        for char, kind in (('"extra"', 'ASCII quote'), ('药', 'CJK'), ('5', 'digit'), ('?', 'other')):
            raw = '{"a":"阿司匹林"' + char + '}'
            try:
                report_json.parse(raw)
            except json.JSONDecodeError as error:
                diag = report_json.diagnostics(raw, error)
                self.assertEqual(diag, dict(error_type='JSONDecodeError', position=error.pos,
                                           character_class=kind, total_length=len(raw)))
                self.assertNotIn('阿司匹林', json.dumps(diag, ensure_ascii=False))
            else:
                self.fail('expected a syntax error')

    def test_setting_is_strict_and_scoped_to_qwen38(self):
        settings = replace(get_settings(), patient_record_report_json_schema=True)
        self.assertTrue(patient_record_schema_enabled(settings, 'qwen3.8-27b'))
        self.assertFalse(patient_record_schema_enabled(settings, 'other'))
        self.assertFalse(patient_record_schema_enabled(replace(settings, patient_record_report_json_schema=False), 'qwen3.8-27b'))
        try:
            with patch.dict(os.environ, {'PATIENT_RECORD_REPORT_JSON_SCHEMA': 'false'}):
                get_settings.cache_clear()
                self.assertFalse(get_settings().patient_record_report_json_schema)
            with patch.dict(os.environ, {'PATIENT_RECORD_REPORT_JSON_SCHEMA': 'invalid'}):
                get_settings.cache_clear()
                with self.assertRaises(ValueError):
                    get_settings()
        finally:
            get_settings.cache_clear()


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        # The schema is opt-in (default off since the L7 A/B, 2026-10-04); these
        # tests exercise the opted-in path.
        enabled = replace(get_settings(), patient_record_report_json_schema=True)
        patcher = patch('app.core.config.get_settings', return_value=enabled)
        patcher.start(); self.addCleanup(patcher.stop)
        base.RuntimeTests.setUp(self)
    dispatch = base.RuntimeTests.dispatch
    run_agent = base.RuntimeTests.run_agent
    response = base.RuntimeTests.response

    def test_topics_report_and_both_repair_phases_use_schemas(self):
        invalid = copy.deepcopy(self.draft)
        invalid['encounter_ref']['version_id'] = 'foreign'
        responses = [self.response({'kb_queries': []}), {'content': 'invalid JSON'},
                     self.response(invalid), self.response()]
        formats = []
        def model(*args, **kwargs):
            formats.append(kwargs.get('response_format'))
            return responses.pop(0)
        result, _ = self.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual([f['json_schema']['name'] for f in formats],
                         ['patient_record_topics'] + ['patient_record_report'] * 3)
        for fmt in formats:
            self.assertEqual(fmt['type'], 'json_schema')
            self.assertTrue(fmt['json_schema']['strict'])
        self.assertEqual(formats[1]['json_schema']['schema'], gate.report_json_schema())

    def test_list_wrapped_topics_and_report_go_through_unchanged_gate(self):
        responses = [self.response([{'kb_queries': []}]), self.response([self.draft])]
        result, steps = self.run_agent(lambda *a, **kw: responses.pop(0))
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertEqual(steps[-1]['attempts'], 2)
        self.assertNotIn('json_repaired', result['audit'])

    def test_multi_list_is_rejected_not_silently_dropped(self):
        result, steps = self.run_agent(lambda *a, **kw: self.response([self.draft, self.draft]))
        self.assertTrue(all(s['status'] == 'failed' for s in steps if s['step'] == 'material_draft_check'))
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')

    def test_setting_off_and_legacy_do_not_send_response_format(self):
        seen = []
        def model(*args, **kwargs):
            seen.append(kwargs.get('response_format'))
            return self.response()
        with patch('app.core.config.get_settings', return_value=replace(get_settings(), patient_record_report_json_schema=False)):
            self.run_agent(model)
        self.meta['skill_config_json'] = {}
        self.run_agent(model)
        self.assertEqual(seen, [None, None])

    def test_4xx_falls_back_once_and_disables_schema_for_repairs(self):
        invalid = copy.deepcopy(self.draft)
        invalid['encounter_ref']['version_id'] = 'foreign'
        formats = []
        def model(*args, **kwargs):
            formats.append(kwargs.get('response_format'))
            if len(formats) == 1:
                raise rejection(message='unsupported response_format; 阿司匹林')
            return self.response(invalid if len(formats) == 2 else self.draft)
        result, steps = self.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(formats[0]['type'], 'json_schema')
        self.assertEqual(formats[1:], [None, None])
        self.assertEqual(steps[-1]['attempts'], 3)
        self.assertEqual(sum(s['step'] == 'material_json_schema_fallback' for s in steps), 1)
        self.assertNotIn('阿司匹林', json.dumps(steps, ensure_ascii=False))

    def test_unrelated_4xx_or_5xx_does_not_fall_back(self):
        for status, body in ((400, 'invalid request'), (403, 'forbidden'), (500, 'response_format')):
            seen = []
            def model(*args, **kwargs):
                seen.append(kwargs.get('response_format'))
                raise rejection(status, body)
            with self.subTest(status=status):
                if status < 500:
                    with self.assertRaises(httpx.HTTPStatusError):
                        self.run_agent(model)
                else:
                    _, steps = self.run_agent(model)
                    self.assertFalse(any(s['step'] == 'material_json_schema_fallback' for s in steps))
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0]['type'], 'json_schema')

    def test_fallback_4xx_not_retried_and_budget_still_applies(self):
        formats = []
        def model(*args, **kwargs):
            formats.append(kwargs.get('response_format'))
            raise rejection()
        with self.assertRaises(httpx.HTTPStatusError):
            self.run_agent(model)
        self.assertEqual(len(formats), 2)
        self.assertIsNone(formats[-1])
        formats.clear()
        self.meta['skill_config_json']['material_plan']['limits'] = {'max_outer_model_attempts': 1}
        result, steps = self.run_agent(model)
        self.assertEqual(len(formats), 1)
        self.assertEqual(steps[-1]['reason'], 'outer_attempt_cap')
        self.assertEqual(steps[-1]['attempts'], 1)
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')

    def test_http_transport_sends_schema_then_fallback_and_audits_both_attempts(self):
        from app.llm.registry_runtime import ChatCompletionTarget
        from app.services import general_task_service as tasks, patient_record_models as models
        settings = replace(get_settings(), llm_enabled=True, llm_mock_mode=False, llm_retry_attempts=0)
        target = ChatCompletionTarget(settings=settings, task_name=models.SKILL_RUN_TASK,
            source_context={'source_kind': 'general_run', 'source_id': 'run', 'run_id': 'run'},
            model_name='qwen3.8-27b', api_base='http://fixture/v1', api_key='test-only', registry_mode='true',
            qwen36_thinking_mode='disabled', qwen36_thinking_source='patient_record_required',
            resolved=SimpleNamespace(capability='chat', provider_id='fixture', provider_name='fixture',
                api_base_fingerprint='fixture', model_id='fixture', model_alias='qwen3.8-27b', config_version=1))
        request = httpx.Request('POST', target.url)
        rejected = httpx.Response(400, request=request,
            json={'error': {'param': 'response_format', 'message': 'echo 阿司匹林'}})
        accepted = httpx.Response(200, request=request, json={'choices': [{'finish_reason': 'stop',
            'message': {'role': 'assistant', 'content': self.response([self.draft])['content']}}],
            'usage': {'prompt_tokens': 100}})
        client = MagicMock()
        client.__enter__.return_value = client
        client.post.side_effect = [rejected, accepted]
        def model(messages, tools, **kwargs):
            return tasks._call_llm_with_tools(messages, tools, patient_record_run_id='run', **kwargs)
        with patch.object(tasks, 'get_settings', return_value=settings), \
             patch.object(models, 'skill_run_target', return_value=target), \
             patch.object(tasks.httpx, 'Client', return_value=client), \
             patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit:
            result, steps = self.run_agent(model)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(client.post.call_count, 2)
        first, second = [call.kwargs['json'] for call in client.post.call_args_list]
        self.assertEqual(first['response_format']['type'], 'json_schema')
        self.assertNotIn('response_format', second)
        self.assertEqual(first['model'], second['model'])
        self.assertFalse(first['enable_thinking'])
        self.assertEqual(steps[-1]['attempts'], 2)
        self.assertEqual(audit.call_count, 2)
        self.assertEqual(audit.call_args_list[0].kwargs['status_code'], 400)
        self.assertEqual(audit.call_args_list[0].kwargs['generation_params']['response_format'], 'json_schema')
        from app.llm.registry_runtime import _audit_error_text
        self.assertEqual(_audit_error_text(audit.call_args_list[0].kwargs['error']), 'response_format_rejected')
        self.assertNotIn('response_format', audit.call_args_list[1].kwargs['generation_params'])

    def test_repaired_quote_and_comma_need_no_model_retry_and_leave_no_content(self):
        draft = copy.deepcopy(self.draft)
        draft['ledger'][0]['reason'] = '已核对 "剂量" 与 "频次"'
        quotes = self.response(draft)['content'].replace('\\"', '"')
        comma = self.response()['content'].replace('}, "facts"', '} "facts"', 1)
        for content in (quotes, comma):
            calls = []
            def model(*a, **kw):
                calls.append(kw)
                return {'content': content}
            with self.subTest(content=content):
                result, steps = self.run_agent(model)
                self.assertEqual(len(calls), 1)
                self.assertEqual(result['status'], 'success')
                self.assertTrue(result['audit']['json_repaired'])
                check = next(s for s in steps if s['step'] == 'material_draft_check')
                self.assertTrue(check['json_repaired'])
                self.assertEqual(check['status'], 'success')
                self.assertNotIn('阿司匹林', json.dumps(steps, ensure_ascii=False))
                self.assertNotIn('频次', json.dumps(steps, ensure_ascii=False))
                diag = next(s for s in steps if s['step'] == 'material_json_parse_error')
                self.assertEqual(set(diag), {'step', 'error_type', 'position', 'character_class', 'total_length'})

    def test_repaired_identity_forged_fact_and_ledger_still_rejected(self):
        for part in ('identity', 'fact', 'ledger'):
            draft = copy.deepcopy(self.draft)
            if part == 'identity':
                draft['encounter_ref']['version_id'] = 'foreign'
            elif part == 'fact':
                # An unknown dimension is only relabelled 'other'; an unknown field still makes the fact invalid.
                draft['facts'][0]['unexpected'] = 'invalid'
            else:
                draft['ledger'][0]['unexpected'] = 'invalid'
            content = self.response(draft)['content'].replace('}, "facts"', '} "facts"', 1)
            with self.subTest(part=part):
                result, steps = self.run_agent(lambda *a, **kw: {'content': content})
                checks = [s for s in steps if s['step'] == 'material_draft_check']
                self.assertTrue(checks)
                self.assertTrue(all(s['json_repaired'] and s['status'] == 'failed' for s in checks))
                self.assertTrue(result['audit']['json_repaired'])
                self.assertNotEqual(result['output_object'].get('analysis_completion'), 'completed')

    def test_repaired_draft_keeps_gap_normalisation_and_prose_check(self):
        draft = copy.deepcopy(self.draft)
        draft['gaps'] = [{'code': 'out_of_enum', 'fact_ids': ['f1', 'invented']}]
        draft['issues'] = [dict(problem='剂量为999mg需复核', trigger='{fact:f1}', reasoning='请核对原文',
            recommendation='请药师审核', fact_ids=['f1'], basis_refs=[])]
        content = self.response(draft)['content'].replace('}, "facts"', '} "facts"', 1)
        result, _ = self.run_agent(lambda *a, **kw: {'content': content})
        self.assertEqual(result['status'], 'success')
        self.assertTrue(result['audit']['json_repaired'])
        self.assertGreater(result['audit']['gaps_normalised'], 0)
        self.assertEqual(result['output_object']['gaps'][0], {'code': 'coverage_incomplete', 'fact_ids': ['f1']})
        issue = result['output_object']['issues'][0]
        self.assertEqual(issue['prose_check'], 'unreferenced_mentions')
        self.assertEqual(issue['record_evidence_status'], 'partial')

    def test_repaired_foreign_basis_still_fails_gate_before_existing_salvage(self):
        draft = copy.deepcopy(self.draft)
        draft['issues'] = [dict(problem='请核对 {fact:f1}', trigger='{fact:f1}', reasoning='参考 {basis:foreign}',
            recommendation='请药师审核', fact_ids=['f1'], basis_refs=[{'source_ref': 'foreign'}])]
        draft['ledger'][0]['verdict'] = 'issue:I1'
        content = self.response(draft)['content'].replace('}, "facts"', '} "facts"', 1)
        result, steps = self.run_agent(lambda *a, **kw: {'content': content})
        checks = [s for s in steps if s['step'] == 'material_draft_check']
        self.assertTrue(all(s['json_repaired'] and s['status'] == 'failed' for s in checks))
        self.assertTrue(any(r['reason'] == 'basis_not_returned_this_run' for s in checks for r in s['rejections']))
        self.assertTrue(any(s['step'] == 'material_salvage' for s in steps))
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['issues'], [])
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_checked')

    def test_unrepairable_syntax_still_gets_model_format_repair(self):
        responses = [{'content': '{"facts": ['}, self.response()]
        result, steps = self.run_agent(lambda *a, **kw: responses.pop(0))
        self.assertEqual(result['status'], 'success')
        self.assertEqual(steps[-1]['attempts'], 2)
        self.assertNotIn('json_repaired', result['audit'])


class DraftJsonObjectTransportTests(unittest.TestCase):
    def setUp(self):
        from contextlib import ExitStack

        from app.llm.registry_runtime import ChatCompletionTarget
        from app.services import general_task_service as tasks, patient_record_models as models
        from tests.unit.test_record_writing_window_recovery import window_engine

        settings = replace(get_settings(), llm_enabled=True, llm_mock_mode=False, llm_retry_attempts=0)
        target = ChatCompletionTarget(settings=settings, task_name=models.SKILL_RUN_TASK,
            source_context={'source_kind': 'general_run', 'source_id': 'run', 'run_id': 'run'},
            model_name='qwen3.6-35b-a3b', api_base='http://fixture/v1', api_key='test-only', registry_mode='true',
            qwen36_thinking_mode='disabled', qwen36_thinking_source='patient_record_required',
            resolved=SimpleNamespace(capability='chat', provider_id='fixture', provider_name='fixture',
                api_base_fingerprint='fixture', model_id='fixture', model_alias='qwen3.6-35b-a3b', config_version=1))
        self.request = httpx.Request('POST', target.url)
        self.engine = window_engine(['收费记录。'])
        self.engine.kwargs['patient_record_run_id'] = 'run'
        self.engine.call_model = tasks._call_llm_with_tools
        self.client = MagicMock()
        self.client.__enter__.return_value = self.client
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(tasks, 'get_settings', return_value=settings))
        self.resolve = stack.enter_context(patch.object(models, 'skill_run_target', return_value=target))
        stack.enter_context(patch.object(tasks.httpx, 'Client', return_value=self.client))
        self.audit = stack.enter_context(patch('app.llm.registry_runtime.record_chat_completion_attempt'))

    def format_rejection(self):
        return httpx.Response(400, request=self.request, json={'error': {
            'param': 'response_format', 'code': 'unsupported_parameter',
            'message': '合成供应商回显。'}})

    def success(self, content):
        return httpx.Response(200, request=self.request, json={'choices': [{'finish_reason': 'stop',
            'message': {'role': 'assistant', 'content': content}}], 'usage': {'prompt_tokens': 100}})

    def generate(self):
        self.engine.generate_draft(self.engine.draft_batches[0], None)

    def test_explicit_rejection_resends_the_identical_request_without_format_and_redacts_audit(self):
        from app.llm.registry_runtime import _audit_error_text

        self.client.post.side_effect = [
            self.format_rejection(), self.success('{"sections":{"context":["收费记录。[S1]"]}}')]
        self.generate()
        first, second = self.client.post.call_args_list
        self.assertEqual(first.args[0], second.args[0])
        constrained = dict(first.kwargs['json'])
        self.assertEqual(constrained.pop('response_format'), {'type': 'json_object'})
        self.assertEqual(constrained, second.kwargs['json'])
        self.assertFalse(constrained['enable_thinking'])
        self.assertFalse(constrained['chat_template_kwargs']['enable_thinking'])
        self.assertEqual(self.resolve.call_count, 2)
        self.assertEqual(self.engine.budget.attempts, 2)
        self.assertEqual(self.engine.budget.total_input, sum(self.engine.budget.estimate_tokens(
            call.kwargs['json']) for call in (first, second)))
        window, = self.engine.draft_windows
        self.assertEqual(window['status'], 'processed')
        first_attempt, second_attempt = window['attempts']
        self.assertTrue(first_attempt['format_rejected'])
        self.assertFalse(first_attempt['sent'])
        self.assertTrue(second_attempt['sent'])
        self.assertFalse(second_attempt['correction'])
        self.assertIsNone(self.engine.draft_response_format)
        first_audit, second_audit = [call.kwargs for call in self.audit.call_args_list]
        self.assertEqual(first_audit['status_code'], 400)
        self.assertEqual(first_audit['generation_params']['response_format'], 'json_object')
        self.assertEqual(_audit_error_text(first_audit['error']), 'response_format_rejected')
        self.assertEqual(first_audit['error'].response.content, b'')
        self.assertNotIn('response_format', second_audit['generation_params'])

    def test_rejection_uses_the_only_retry_and_still_needs_reserve(self):
        from app.services.material_blocks.record_writing import DraftShapeError
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        self.client.post.side_effect = [self.format_rejection(), self.success('{"sections":{"context":8}}')]
        with self.assertRaises(DraftShapeError):
            self.generate()
        self.assertEqual(self.client.post.call_count, 2)
        self.assertEqual(self.engine.coverage.compact_summary()['processed_chars'], 0)

        self.client.post.reset_mock(side_effect=True)
        self.engine.draft_response_format = {'type': 'json_object'}
        self.client.post.side_effect = [self.format_rejection()]
        # One attempt plus one call for every section would overrun the remaining budget.
        self.engine.budget.max_attempts = self.engine.budget.attempts + len(self.engine.shape.sections) + 1
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'model_attempt_cap'):
            self.generate()
        self.assertEqual(self.client.post.call_count, 1)
        self.assertEqual(self.engine.draft_windows[-1]['fallback_not_sent'], 'model_attempt_cap')
        self.assertEqual(self.engine.coverage.compact_summary()['processed_chars'], 0)

    def test_other_4xx_preserve_http_class_and_mode(self):
        from app.llm.registry_runtime import _audit_error_text

        cases = [(400, {'error': {'message': 'Invalid messages, request echoed response_format'}}),
                 (422, {'error': {'param': 'messages', 'message': 'Unknown parameter response_format'}})]
        cases.extend((status, {'error': {'code': 'unsupported_parameter', 'param': 'response_format'}})
            for status in (401, 403, 404, 429))
        for status, body in cases:
            with self.subTest(status=status):
                self.client.post.reset_mock(side_effect=True)
                self.audit.reset_mock()
                self.client.post.return_value = httpx.Response(status, request=self.request, json=body)
                with self.assertRaises(httpx.HTTPStatusError) as error:
                    self.generate()
                self.assertEqual(error.exception.response.status_code, status)
                self.assertEqual(self.engine.draft_response_format, {'type': 'json_object'})
                self.assertEqual(self.client.post.call_count, 1)
                self.assertIn(f'provider_http_error; http_status={status}',
                    _audit_error_text(self.audit.call_args.kwargs['error']))


class JsonObjectFormatRejectionTests(unittest.TestCase):
    def test_only_clear_rejections_of_the_format_are_recognized(self):
        from app.llm.request_options import json_object_format_rejected

        examples = [
            (True, {'text': 'Unknown parameter: response_format'}),
            (True, {'text': 'Unknown parameter: response_format.'}),
            (True, {'text': 'Unknown parameter: response_format,'}),
            (True, {'text': 'Unknown parameter: response_format:'}),
            (True, {'text': "Unknown parameter: 'response_format'"}),
            (True, {'text': 'Unknown parameter: response_format.type.'}),
            (False, {'text': 'Unknown parameter: response_format-extra'}),
            (False, {'text': 'Unknown parameter: response_format[other]'}),
            (False, {'text': 'Unknown parameter: response_format_extra'}),
            (False, {'text': 'Unknown parameter: response_format.unrelated'}),
            (False, {'text': 'Unknown parameter: response_format.type.other'}),
            (True, {'text': "Invalid parameter: 'response_format' of type 'json_object' is not supported"}),
            (True, {'json': {'detail': 'The response_format parameter is not supported'}}),
            (True, {'text': "Invalid value for 'response_format': json_object"}),
            (False, {'text': "Unknown parameter: 'response_format.unrelated'"}),
            (True, {'json': {'error': {'param': 'response_format.type', 'message': 'Invalid value: json_object'}}}),
            (True, {'json': {'detail': [{'loc': ['body', 'response_format', 'type'], 'type': 'literal_error'}]}}),
            (False, {'text': 'Invalid messages: unsupported response_format was included in the request'}),
            (False, {'json': {'error': {'param': 'response_format', 'message': 'Authentication failed'}}}),
            (False, {'json': {'error': {'param': 'response_format', 'code': ['unsupported_parameter']}}}),
            (False, {'json': {'detail': [{'loc': ['body', 'response_format'], 'type': 'extra_forbidden'},
                                        {'loc': ['body', 'messages'], 'type': 'literal_error'}]}}),
        ]
        request = httpx.Request('POST', 'http://fixture/v1/chat/completions')
        for expected, parts in examples:
            with self.subTest(parts=parts):
                response = httpx.Response(422, request=request, **parts)
                error = httpx.HTTPStatusError('fixture', request=request, response=response)
                self.assertEqual(json_object_format_rejected(error), expected)
