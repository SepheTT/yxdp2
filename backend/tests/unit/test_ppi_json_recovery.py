"""Syntax topology from item41, with synthetic values only; no model calls."""
import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from tests.unit import test_ppi_review_s1s2 as fixtures
from app.services import general_workflow_v2_executors as ex
from app.services.material_blocks import report_json
from app.services.ppi_reason_cleanup import clean_text
from app.services.ppi_review_workflow import fixed_definition, clinical_item


class SyntaxRepairTests(unittest.TestCase):
    def test_item41_sanitized_quote_and_control_topology(self):
        fixture = json.loads((Path(__file__).parents[1] / 'fixtures/ppi_json_recovery_sanitized.json').read_text())
        raw = '{"reason":"' + fixture['malformed_reason'] + '","checks":[{"verdict":"合理"}]}'
        with self.assertRaises(json.JSONDecodeError):
            json.loads(raw)
        audit = {}
        result = report_json.repair(raw, audit=audit, unwrap=False)
        self.assertEqual(result, {'reason': fixture['reason'], 'checks': [{'verdict': '合理'}]})
        self.assertEqual(set(audit['repair_actions']), {'escape_string_controls', 'escape_value_quotes'})
        self.assertTrue(audit['json_repaired'])

    def test_common_punctuation_errors_preserve_values(self):
        cases = [
            ('{"reason":"He said "hello", and left", "verdict":"合理"}',
             {'reason': 'He said "hello", and left', 'verdict': '合理'}),
            ('{"reason":"instructions: "rule": must apply", "verdict":"合理"}',
             {'reason': 'instructions: "rule": must apply', 'verdict': '合理'}),
            ('```json\n{“reason”:“PPI与“引用””,“basis”:[“GERD”,],}\n```',
             {'reason': 'PPI与“引用”', 'basis': ['GERD']}),
            ('{"reason":"行一\n行二\tPPI","basis":[1,2,],}',
             {'reason': '行一\n行二\tPPI', 'basis': [1, 2]}),
            ('{"reason":"a" "verdict":"合理"}', {'reason': 'a', 'verdict': '合理'}),
            ('{"basis":["text "inside" text","other"]}', {'basis': ['text "inside" text', 'other']}),
            ('{＂reason＂:＂合成说明＂}', {'reason': '合成说明'}),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(report_json.repair(raw, unwrap=False), expected)

    def test_quote_repair_is_not_limited_to_sixteen_insertions(self):
        text = ' '.join('"word"' for _ in range(100)) + ' end'
        self.assertEqual(report_json.repair('{"reason":"' + text + '"}'), {'reason': text})

    def test_no_truncated_completion_or_duplicate_selection(self):
        for raw in ['{"reason":"unfinished', '{"a":1,"a":2}', '{"reason":"a" "reason":"b"}',
                    '{"reason":"a",,"verdict":"合理"}', '{"reason":' + ' ' * 200000]:
            with self.subTest(raw=raw[:40]):
                self.assertIsNone(report_json.repair(raw))

    def test_strict_valid_json_is_unchanged_and_arrays_do_not_unwrap_for_ppi(self):
        expected = {'reason': 'PPI “curly quote”, NSAIDs "quoted", H.pylori', 'checks': [1]}
        audit = {}
        self.assertEqual(report_json.repair(json.dumps(expected), audit=audit), expected)
        self.assertEqual(audit, {})
        self.assertEqual(report_json.parse('[{"check_key":"dose"}]', unwrap=False), [{'check_key': 'dose'}])

    def test_l7_uses_shared_repair_and_records_syntax_audit(self):
        from app.services.material_blocks.l7_report import _parse
        repairs = []
        raw = '{"reason":"He said "word", then left"}'
        self.assertEqual(_parse(raw, repairs), {'reason': 'He said "word", then left'})
        self.assertTrue(repairs[-1]['json_repaired'])
        self.assertIn('escape_value_quotes', repairs[-1]['repair_actions'])


class ReasonCleanupTests(unittest.TestCase):
    def test_explicit_self_talk_and_resumed_clinical_paragraph(self):
        for cue in ["Let's look at the instructions", 'I will mark it as', 'with caution?',
                    'We need to output JSON', 'The prompt requires JSON']:
            text = 'PPI用于GERD。 ' + cue + ' some internal discussion.'
            self.assertEqual(clean_text(text), ('PPI用于GERD。', True))
        self.assertEqual(clean_text('合成临床理由。 I will mark it as reasonable.\n建议核实用量。'),
                         ('合成临床理由。\n建议核实用量。', True))

    def test_clinical_english_and_direct_quotations_survive(self):
        for text in ['PPI、GERD、NSAIDs、H.pylori，omeprazole与clopidogrel。',
                     'Guideline: Patients with GERD may benefit from PPI treatment. ' * 100,
                     '指南原文：“Use with caution? Assess clinical risk.”',
                     '指南原文：Use with caution? Assess clinical risk.',
                     '用药提示 "Use with caution? Assess clinical risk."',
                     "用药提示 'Use with caution?'",
                     '引用: "I will mark outcomes as clinical endpoints."']:
            self.assertEqual(clean_text(text), (text, False))
        text = '临床理由。 I will output JSON.\n指南原文：“NSAIDs may increase risk.”'
        self.assertEqual(clean_text(text), ('临床理由。\n指南原文：“NSAIDs may increase risk.”', True))


class PPIRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReviewContractTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def invocation(self, responses, version='v6'):
        definition = fixed_definition(['synthetic-guideline'], content_version=version)
        node = definition['nodes'][2]['config']['body']['nodes'][2]
        invoke = Mock(side_effect=responses)
        ctx = SimpleNamespace(table_item={'item_key': self.f.prescription['item_key'],
                                         'frozen_input_json': json.dumps(self.f.prescription)},
            table_definition=definition, table_guideline_refs=frozenset(), table_deliveries=(),
            table_guideline_passages=(), registry=self.f.registry, parent_run_id='synthetic-run',
            manifest={}, llm_invoke=invoke, table_cost={}, check_budget=Mock())
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('[]')}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription, content_version=version))})
        return ctx, node, resolver, invoke

    def test_repaired_thirteen_dimensions_need_only_one_call(self):
        model = deepcopy(self.f.model)
        model['checks'][0]['reason'] = '合成临床理由。 I will mark it as "合理", or "需人工" with caution?'
        raw = json.dumps(model, ensure_ascii=False).replace('\\"', '"')
        ctx, node, resolver, invoke = self.invocation([raw])
        result = ex.exec_llm(ctx, node, resolver)
        self.assertEqual(result.outputs['object'].value, model)
        self.assertEqual(len(result.outputs['object'].value['checks']), 13)
        self.assertTrue(result.trace['json_repaired'])
        self.assertEqual(ctx.table_cost['output_recovery'], {k: result.trace[k] for k in ('json_repaired', 'repair_actions')})
        self.assertEqual(invoke.call_count, 1)

    def test_one_format_reask_has_original_error_and_no_rejudgement_material(self):
        raw = '{"checks":'
        ctx, node, resolver, invoke = self.invocation([raw, json.dumps(self.f.model)])
        result = ex.exec_llm(ctx, node, resolver)
        self.assertEqual(invoke.call_count, 2)
        self.assertTrue(result.trace['format_reasked'])
        ctx.check_budget.assert_called_once()
        request = invoke.call_args_list[1].kwargs
        self.assertIn('不改变任何判断', request['user_message'])
        self.assertIn('不要重新判断', request['system_prompt'])
        data = json.loads(request['user_message'].split('\n')[-1])
        self.assertEqual(data['original_output'], raw)
        self.assertEqual(data['parse_error']['position'], len(raw))
        self.assertEqual(data['parse_error']['path'], '/')
        self.assertEqual(request['max_tokens'], invoke.call_args_list[0].kwargs['max_tokens'])
        self.assertEqual(result.outputs['object'].value, self.f.model)

    def test_second_failure_is_invalid_and_never_third_call(self):
        ctx, node, resolver, invoke = self.invocation(['{"checks":', '{"checks":'])
        with self.assertRaises(ex.NodeFailure) as caught:
            ex.exec_llm(ctx, node, resolver)
        self.assertEqual(caught.exception.code, 'workflow_llm_output_invalid')
        self.assertEqual(invoke.call_count, 2)
        self.assertTrue(ctx.table_cost['output_recovery']['format_reasked'])

    def test_shape_and_duplicate_key_failures_do_not_reask(self):
        for raw in ['[]', '{"checks":[],"checks":[]}']:
            ctx, node, resolver, invoke = self.invocation([raw])
            with self.assertRaises(ex.NodeFailure):
                ex.exec_llm(ctx, node, resolver)
            self.assertEqual(invoke.call_count, 1)

    def test_provider_and_cancellation_failures_are_not_json_failures(self):
        ctx, node, resolver, invoke = self.invocation(['{"checks":', ex.NodeFailure('workflow_llm_failed')])
        with self.assertRaises(ex.NodeFailure) as caught:
            ex.exec_llm(ctx, node, resolver)
        self.assertEqual(caught.exception.code, 'workflow_llm_failed')
        self.assertEqual(invoke.call_count, 2)
        ctx, node, resolver, invoke = self.invocation(['{"checks":'])
        ctx.check_budget.side_effect = ex.RunCancelled()
        with self.assertRaises(ex.RunCancelled):
            ex.exec_llm(ctx, node, resolver)
        self.assertEqual(invoke.call_count, 1)

    def test_legacy_nested_json_repair_and_reask(self):
        legacy = {'item_key': self.f.model['item_key'], 'checks_json': json.dumps(self.f.model['checks'])}
        bad = dict(legacy, checks_json='[')
        ctx, node, resolver, invoke = self.invocation([json.dumps(bad), json.dumps(legacy)], version='v2')
        result = ex.exec_llm(ctx, node, resolver)
        self.assertEqual(result.trace['original_parse_error']['path'], '/checks_json')
        self.assertEqual(invoke.call_count, 2)
        single = dict(legacy, checks_json=json.dumps(self.f.model['checks'][:1])[:-1] + ',]')
        ctx, node, resolver, invoke = self.invocation([json.dumps(single)], version='v2')
        result = ex.exec_llm(ctx, node, resolver)
        self.assertEqual(json.loads(result.outputs['object'].value['checks_json']), self.f.model['checks'][:1])
        self.assertTrue(result.trace['json_repaired'])
        self.assertEqual(invoke.call_count, 1)

    def test_cleanup_cannot_change_verdict_facts_or_evidence_in_v1_and_v6(self):
        for version in ['v1', 'v6']:
            with self.subTest(version=version):
                original = deepcopy(self.f.model)
                self.f.model['checks'][0]['reason'] = 'I will mark it as reasonable.'
                self.f.model['checks'][0]['recommendation'] = "Let's look at the instructions."
                result = self.f.run_contract(content_version=version)
                checked = result['checks'][0]
                self.assertTrue(checked['reason_cleaned'])
                self.assertTrue(result['reason_cleaned'])
                self.assertEqual(checked['reason'], '')
                self.assertEqual(checked['recommendation'], '')
                self.assertEqual(checked['verdict'], '合理')
                self.assertEqual(checked['gap_reasons'], [])
                self.assertEqual(self.f.model['checks'][0]['reason'], 'I will mark it as reasonable.')
                self.f.model = original
                baseline = self.f.run_contract(content_version=version)['checks'][0]
                for field in ('fact_refs', 'basis', 'basis_status', 'verdict', 'assessability'):
                    self.assertEqual(checked[field], baseline[field])

    def test_cleanup_precedes_soft_text_truncation(self):
        self.f.model['checks'][0]['reason'] = '临床理由。 I will output JSON. ' + 'internal text ' * 300 + '\n建议核实。'
        checked = self.f.run_contract()['checks'][0]
        self.assertEqual(checked['reason'], '临床理由。\n建议核实。')
        self.assertTrue(checked['reason_cleaned'])
        self.assertNotIn('reason_truncated', checked)
