"""Synthetic protocol replay; the historical trace preserved only a preview."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path

from app.services import table_review_result_contract as contract
from app.services import general_workflow_v2_executors as ex
from app.services import general_workflow_v2_runtime as runtime
from app.services import system_settings_service as settings
from tests.unit import test_ppi_review_s1s2 as fixtures


class ResultDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ReviewContractTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture

    def test_shared_shape_drives_prompt_and_validator(self):
        schema = contract.model_result_schema()
        prompt = contract.table_review_result_prompt()
        self.assertIn(json.dumps(schema, ensure_ascii=False), prompt)
        self.assertEqual(set(schema['properties']['checks']['items']['properties']), contract.CHECK_FIELDS - {'medication_ids', 'issue_type'})
        self.assertIn('checked', prompt)
        self.assertIn('supply_days.input_refs', prompt)

    def test_compact_prose_limits_accept_boundary_and_reject_one_more_character(self):
        properties = contract.model_result_schema()['properties']['checks']['items']['properties']
        for field, limit in [('reason', 60), ('recommendation', 40)]:
            with self.subTest(field=field):
                self.assertEqual(properties[field]['maxLength'], limit)
                self.f.model['checks'][0][field] = '字' * limit
                self.assertEqual(self.f.run_contract()['verdict'], '合理')
                self.f.model['checks'][0][field] += '字'
                with self.assertRaises(contract.TableReviewProtocolError) as caught:
                    self.f.run_contract()
                self.assertIn({'code': 'maxLength', 'path': '/checks/0/' + field},
                              caught.exception.diagnostics)
                self.f.model['checks'][0][field] = '合成短句'

    def test_reasonable_verdict_allows_empty_recommendation_and_prompt_is_compact(self):
        self.f.model['checks'][0]['recommendation'] = ''
        self.assertEqual(self.f.run_contract()['verdict'], '合理')
        prompt = contract.table_review_result_prompt()
        for instruction in ['reason不超过60字', 'recommendation不超过40字',
                            'reason不超过30字且省略recommendation', '最短必要原文子串',
                            '不得在reason或recommendation中复述处方事实']:
            self.assertIn(instruction, prompt)

    def test_judge_uses_8192_and_old_budget_definition_is_unqualified(self):
        from app.services.ppi_review_workflow import fixed_definition, qualified_definition
        definition = fixed_definition(['synthetic-guideline'])
        judge = definition['nodes'][2]['config']['body']['nodes'][2]
        self.assertEqual(judge['config']['generation']['max_tokens'], 8192)
        self.assertTrue(qualified_definition(definition))
        judge['config']['generation']['max_tokens'] = 4096
        self.assertFalse(qualified_definition(definition))

    def test_all_protocol_rules_report_content_free_paths(self):
        cases = [
            ('verdict', 'secret-patient', 'enum'),
            ('issue_type', 'secret-patient', 'issue_type_mismatch'),
            ('check_key', 'secret-patient', 'enum'),
            ('reason', 12, 'type'),
            ('reason', 'secret-patient' * 400, 'maxLength'),
            ('basis', {}, 'type'),
            ('gap_reason', None, 'type'),
            ('conflict', 'secret-patient', 'type'),
            ('secret-patient', 'secret-patient', 'additionalProperties'),
        ]
        for key, value, code in cases:
            with self.subTest(key=key):
                model = deepcopy(self.f.model)
                model['checks'][0][key] = value
                with self.assertRaises(contract.TableReviewProtocolError) as caught:
                    contract.validate_table_review_result(self.f.prescription, model,
                        run_id='synthetic-run', registry=self.f.registry,
                        deliveries=(self.f.delivery,), allowed_document_ids=self.f.allowed)
                diagnostics = caught.exception.diagnostics
                self.assertTrue(any(d['code'] == code for d in diagnostics))
                self.assertNotIn('secret-patient', json.dumps(diagnostics))
                self.assertTrue(all(set(d) == {'code', 'path'} for d in diagnostics))

    def test_missing_and_duplicate_check_paths(self):
        self.f.model['checks'][0].pop('verdict')
        with self.assertRaises(contract.TableReviewProtocolError) as caught:
            self.f.run_contract()
        self.assertIn({'code': 'required', 'path': '/checks/0/verdict'}, caught.exception.diagnostics)
        self.f.model['checks'][0]['verdict'] = '合理'
        self.f.model['checks'].append(deepcopy(self.f.model['checks'][0]))
        with self.assertRaises(contract.TableReviewProtocolError) as caught:
            self.f.run_contract()
        self.assertIn({'code': 'duplicate_check_key', 'path': '/checks/13/check_key'}, caught.exception.diagnostics)

    def invoke(self, obj):
        resolver = ex.ValueResolver({'input': {'p': ex.RuntimeValue(self.f.prescription), 'r': ex.RuntimeValue(obj)}})
        node = {'config': {'prescription_ref': {'scope': 'node', 'node_id': 'input', 'output_key': 'p'},
                           'result_ref': {'scope': 'node', 'node_id': 'input', 'output_key': 'r'}}}
        ctx = SimpleNamespace(parent_run_id='synthetic-run', registry=self.f.registry,
            table_deliveries=(self.f.delivery,), manifest={'knowledge_scopes': {'guidelines': {'resolved_doc_ids': list(self.f.allowed)}}})
        return ex.exec_table_review_result(ctx, node, resolver)

    def test_normal_serialized_checks_json_replays_without_repair(self):
        obj = {'item_key': self.f.model['item_key'], 'checks_json': json.dumps(self.f.model['checks'], ensure_ascii=False)}
        self.assertIn('[{\\"check_key\\":', json.dumps(obj, ensure_ascii=False))
        self.assertEqual(self.invoke(obj).outputs['object'].value['verdict'], '合理')

    def test_historical_preview_visible_shape_is_valid_json_after_synthetic_tail(self):
        historical = json.loads((Path(__file__).parents[1] / 'fixtures/ppi_result_contract_preview.json').read_text())
        preview = historical['output_preview']
        self.assertEqual(len(preview), ex.MAX_TRACE_TEXT_CHARS)
        # Decode the outer preview's JSON-string escaping first. Complete only
        # the truncated tail with explicitly synthetic empty evidence arrays.
        fragment = preview.split('"checks_json": "', 1)[1]
        fragment = json.loads('"' + fragment + '"')
        checks = json.loads(fragment + ': [], "basis": []}]')
        self.assertEqual(checks[0]['reason'], '诊断为胃食管反流病，奥美拉唑为PPI类药物，适用于该诊断的治疗。')
        prescription = historical['prescription']
        result = contract.validate_table_review_result(prescription,
            {'item_key': prescription['item_key'], 'checks': checks}, run_id='synthetic-run',
            registry=self.f.registry, deliveries=(), allowed_document_ids=frozenset())
        self.assertEqual(result['execution_status'], 'succeeded')
        self.assertEqual(result['verdict'], '需人工')
        # This proves that the *visible* fields did not break the protocol. It
        # does not replay or validate the missing original fact_refs/basis/tail.

    def test_host_invocation_receives_shared_prompt_without_changing_frozen_asset(self):
        from app.services.ppi_review_workflow import fixed_definition, qualified_definition, clinical_item
        definition = fixed_definition(['synthetic-guideline'])
        self.assertTrue(qualified_definition(definition))
        node = definition['nodes'][2]['config']['body']['nodes'][2]
        obj = {'item_key': self.f.model['item_key'], 'checks_json': json.dumps(self.f.model['checks'], ensure_ascii=False)}
        invoke = Mock(return_value=json.dumps(obj, ensure_ascii=False))
        ctx = SimpleNamespace(table_item={'item_key': self.f.prescription['item_key']}, registry=self.f.registry,
            parent_run_id='synthetic-run', table_guideline_refs=frozenset(), table_deliveries=(),
            manifest={}, llm_invoke=invoke)
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('synthetic')}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription))})
        ex.exec_llm(ctx, node, resolver)
        self.assertEqual(invoke.call_count, 1)
        self.assertEqual(invoke.call_args.kwargs['max_tokens'], 8192)
        self.assertIn(contract.table_review_result_prompt(), invoke.call_args.kwargs['user_message'])
        self.assertTrue(qualified_definition(definition))

    def test_bad_json_and_shape_fail_with_fixed_codes_without_content(self):
        for raw, code in [('secret-patient', 'checks_json_invalid'), ('{}', 'type'), ('"secret-patient"', 'type')]:
            with self.subTest(raw=raw), self.assertRaises(ex.NodeFailure) as caught:
                self.invoke({'item_key': self.f.model['item_key'], 'checks_json': raw})
            self.assertEqual(caught.exception.code, 'workflow_table_result_invalid')
            self.assertTrue(any(d['code'] == code for d in caught.exception.rejection_diagnostics))
            self.assertNotIn('secret-patient', json.dumps(caught.exception.rejection_diagnostics))

    def test_trace_and_finished_event_preserve_only_codes_and_paths(self):
        failure = ex.NodeFailure('workflow_table_result_invalid', '处方初评协议不可用')
        failure.rejection_diagnostics = [{'code': 'enum', 'path': '/checks/0/verdict'}]
        node = {'id': 'result', 'type': 'table_review_result'}
        state = SimpleNamespace(ctx=SimpleNamespace(check_budget=lambda: None), lock=__import__('threading').Lock(),
            executions=0, run_id='synthetic', journal=[])
        with patch.object(runtime, '_journal_event'), patch.object(runtime, '_execute_node', side_effect=failure):
            entry = runtime._run_node_slot(state, node, None, owner='iteration', iteration_index=0)
        self.assertEqual(entry['rejection_diagnostics'], failure.rejection_diagnostics)
        self.assertEqual(runtime._finished_event(entry)['payload']['rejection_diagnostics'], failure.rejection_diagnostics)

    def test_thinking_task_policy_is_fixed_before_global_settings(self):
        with patch.object(settings, '_uncached_qwen36_thinking_mode', side_effect=AssertionError('global')):
            self.assertEqual(settings.get_effective_qwen36_thinking_mode(task_name='ppi_table_review_v1'),
                             ('disabled', 'ppi_table_review_required'))

    def test_task_thinking_policy_reaches_qwen36_and_qwen38_request_transport(self):
        from app.llm.request_options import apply_llm_request_options
        mode, _ = settings.get_effective_qwen36_thinking_mode(task_name='ppi_table_review_v1')
        for model in ('qwen3.6-27b', 'qwen3.8-27b'):
            payload = apply_llm_request_options({}, model_name=model, qwen36_thinking_mode=mode,
                reasoning_split=False, legacy_enable_thinking=True)
            if model.startswith('qwen3.6'):
                self.assertIs(payload['chat_template_kwargs']['enable_thinking'], False)
            else:
                self.assertIs(payload['enable_thinking'], False)
