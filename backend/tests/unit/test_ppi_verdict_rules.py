"""Synthetic rule restoration, compact transport and shared workbook projection."""
import json
import unittest
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from openpyxl import load_workbook

from app.services import table_review_result_contract as contract
from app.services import general_workflow_v2_executors as ex
from app.services.table_review_projection import project
from app.services.table_review_export_service import workbook_bytes
from app.services.ppi_review_workflow import fixed_definition, clinical_item
from tests.unit import test_ppi_review_s1s2 as fixtures


class VerdictRulesTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReviewContractTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_reasonable_without_guidelines_has_facts_and_explicit_status(self):
        for c in self.f.model['checks']:
            c['basis'] = []
        result = self.f.run_contract(deliveries=())
        self.assertEqual(result['verdict'], '合理')
        self.assertTrue(all(c['basis_status'] == '未引用指南' and c['fact_refs'] and not c['basis']
                            for c in result['checks']))
        self.f.model['checks'][0]['fact_refs'] = []
        self.assertEqual(self.f.run_contract()['verdict'], '需人工')

    def test_unreasonable_needs_same_item_delivered_basis(self):
        self.f.model['checks'][0].update(verdict='不合理', basis=[])
        result = self.f.run_contract()
        self.assertEqual(result['verdict'], '需人工')
        self.assertEqual(result['checks'][0]['basis_status'], '依据未核实')
        self.assertIn('依据未核实', result['checks'][0]['reason'])
        self.f.model['checks'][0]['basis'] = [dict(source_ref=self.f.receipt.source_ref, quote=self.f.delivery.text)]
        self.assertEqual(self.f.run_contract()['verdict'], '不合理')
        self.assertEqual(self.f.run_contract(deliveries=())['verdict'], '需人工')

    def test_genuine_manual_gaps_remain_and_valid_unreasonable_wins(self):
        for changes in [dict(assessability='missing', gap_reason='诊断含糊'),
                        dict(assessability='not_checked'), dict(conflict=True),
                        dict(verdict='需人工', gap_reason='必要数据缺失')]:
            with self.subTest(changes=changes):
                original = deepcopy(self.f.model)
                self.f.model['checks'][0].update(changes)
                self.assertEqual(self.f.run_contract()['verdict'], '需人工')
                self.f.model['checks'][2]['verdict'] = '不合理'
                self.assertEqual(self.f.run_contract()['verdict'], '不合理')
                self.f.model = original

    def test_na_ignored_but_mandatory_dimension_and_missing_checks_not_skipped(self):
        c = self.f.model['checks'][-1]
        c.update(assessability='not_applicable', basis=[])
        self.assertEqual(self.f.run_contract()['verdict'], '合理')
        c.update(verdict='需人工')
        # An internally contradictory NA is rejected to manual by validation.
        self.assertEqual(self.f.run_contract()['verdict'], '需人工')
        self.f.model['checks'].pop()
        self.assertEqual(self.f.run_contract()['verdict'], '需人工')
        self.f.model['checks'][0]['assessability'] = 'not_applicable'
        self.assertIn('required_dimension_not_applicable_invalid', self.f.run_contract()['checks'][0]['gap_reasons'])
        self.assertEqual(contract.aggregate_prescription_verdict([
            {'assessability': 'not_applicable', 'verdict': '需人工'}]), '合理')

    def test_compact_forms_keep_coverage_and_fact_binding(self):
        original = deepcopy(self.f.model)
        for c in self.f.model['checks']:
            for key in ['issue_type', 'recommendation', 'basis']:
                c.pop(key)
        self.f.model['checks'][-1]['assessability'] = 'not_applicable'
        result = self.f.run_contract(deliveries=())
        self.assertEqual(result['verdict'], '合理')
        self.assertTrue(all(c['issue_type'] == c['check_key'] and c['recommendation'] == '' for c in result['checks']))
        self.assertLess(len(json.dumps(self.f.model)), len(json.dumps(original)))
        self.f.model['checks'][-1]['fact_refs'] = []
        self.assertEqual(self.f.run_contract()['verdict'], '需人工')

    def invoke(self, raw):
        definition = fixed_definition(['synthetic-guideline'])
        judge = definition['nodes'][2]['config']['body']['nodes'][2]
        invoke = Mock(return_value=raw)
        ctx = SimpleNamespace(table_item={'item_key': self.f.prescription['item_key']},
            table_guideline_refs=frozenset(), table_deliveries=(), table_guideline_passages=(),
            registry=self.f.registry, parent_run_id='synthetic-run', manifest={}, llm_invoke=invoke,
            check_budget=Mock(), table_cost={})
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('[]')}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription))})
        return ex.exec_llm(ctx, judge, resolver), invoke

    def test_native_transport_and_legacy_valid_transport_share_contract(self):
        for obj in [self.f.model, {'item_key': self.f.model['item_key'],
                    'checks_json': json.dumps(self.f.model['checks'])}]:
            result, invoke = self.invoke(json.dumps(obj))
            decoded = contract.decode_table_review_result(result.outputs['object'].value)
            self.assertEqual(decoded, self.f.model)
            prompt = invoke.call_args.kwargs['user_message']
            self.assertIn('直接返回checks数组对象', prompt)
            self.assertIn('此宿主契约优先于旧模板', prompt)

    def test_unrecoverable_json_and_invalid_shape_have_content_free_diagnostics(self):
        legacy = {'item_key': 'synthetic', 'checks_json': json.dumps(self.f.model['checks']) + '}'}
        for raw, code, path in [
            ('```json\n' + json.dumps(legacy) + '}', 'json_object_invalid', '/'),
            (json.dumps(legacy), 'checks_json_invalid', '/checks_json'),
            (json.dumps({'item_key': 'secret-patient', 'checks_json': []}), 'type', '/checks_json'),
            (json.dumps({'item_key': 'secret-patient'}), 'required', '/checks_json')]:
            with self.subTest(code=code), self.assertRaises(ex.NodeFailure) as caught:
                self.invoke(raw)
            self.assertEqual(caught.exception.code, 'workflow_llm_output_invalid')
            self.assertIn({'code': code, 'path': path}, caught.exception.rejection_diagnostics)
            self.assertNotIn('secret-patient', json.dumps(caught.exception.rejection_diagnostics))
        # Direct native output has neither escaping nor a second closing delimiter.
        self.invoke(json.dumps(self.f.model))

    def test_counts_and_workbook_follow_validated_prescription_verdicts(self):
        rows = []
        for index, verdict in enumerate(['合理', '不合理', '需人工']):
            self.f.model['checks'][0]['verdict'] = verdict
            result = self.f.run_contract()
            rows.append(dict(profile='ppi_table_review/v1', frozen_input_json=json.dumps(self.f.prescription),
                result_json=json.dumps({'result': result}), status='success', item_index=index,
                item_key=self.f.prescription['item_key'], error_code=None, attempt=1,
                cost_json='{}', attempts_json='[]'))
        projection = project(rows)
        self.assertEqual([projection['counts'][k] for k in ['合理', '不合理', '需人工']], [1, 1, 1])
        book = load_workbook(BytesIO(workbook_bytes(projection)))
        self.addCleanup(book.close)
        self.assertEqual([book['逐处方'].cell(i, 6).value for i in [2, 3, 4]], ['合理', '不合理', '需人工'])
        self.assertEqual(book['检查明细'].cell(1, 10).value, '指南依据状态')
        self.assertEqual(book['检查明细'].cell(2, 10).value, '已引用指南')
        for c in self.f.model['checks']:
            c['basis'] = []
            c['verdict'] = '合理'
        rows[0]['result_json'] = json.dumps({'result': self.f.run_contract()})
        unquoted_book = load_workbook(BytesIO(workbook_bytes(project(rows))))
        self.addCleanup(unquoted_book.close)
        self.assertEqual(unquoted_book['检查明细'].cell(2, 9).value, None)
        self.assertEqual(unquoted_book['检查明细'].cell(2, 10).value, '未引用指南')
        stats = {r[1]: r[2] for r in book['统计'].iter_rows(min_row=2, values_only=True) if r[0] == '总体'}
        self.assertEqual([stats[k] for k in ['合理', '不合理', '需人工']], [1, 1, 1])
