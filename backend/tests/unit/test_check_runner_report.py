"""Synthetic object reports and the host submission boundary."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from app.services.check_runner import report, contract
from app.services.check_runner.model import BasisItem, Cell, CheckItem, Group, Scope, ScopeDecision, Unit
from app.services.common_result_exit_service import submit_result, verify_submission, adopt_child_result


def version():
    return dict(skill_version_id='version1', skill_id='skill1', runtime_mode='deep_agent',
        execution_protocol='tool_runtime_v1', evidence_required=True,
        skill_config_json={'check_runner': {'version': 1}},
        output_schema_json={'result_contract': dict(schema_version='check_runner/v1', kind='check_runner_report',
            result_scope='all',
            scopes=[dict(scope_id='s1', text='所有条目', mode='each')],
            checks=[dict(check_id='c1', label='检查一', instruction='核对名称', source_quote='核对名称', scope_id='s1')])})


def object_input():
    return dict(item_key='item1', file_id='file1', file_hash='hash1', sheet='表1', group_key='组1',
                row_indices=[2], rows=[dict(row=2, fields={'名称': '名称一'})], gaps=[])


def sample():
    obj = object_input()
    binding = report.binding_for(run_id='run1', version_id='version1', obj=obj)
    return report.object_report(binding=binding, group=Group('g1', '组1', ('u1',)),
        units=[Unit('u1', 'g1', '名称：名称一', obj['rows'][0]['fields'], {'row': 2})],
        scopes=[Scope('s1', '所有条目', 'each')], checks=[CheckItem('c1', '检查一', '核对名称', 's1')],
        decisions=[ScopeDecision('u1', ['s1'], '已纳入', '在范围内')],
        cells=[Cell('c1', 'u1', 'no_concern', '已核对', basis_ids=['b1'])], pairs=[],
        basis=[BasisItem('b1', 'guideline', '资料一', '章节一', 1, '原文一', 'ref1', {'provider': 'fixture'})],
        basis_gaps={}, ddi_package=None, result_scope='all')


class ReportTests(unittest.TestCase):
    def test_fields_labels_and_validation(self):
        value = sample()
        report.validate_report(value, binding=value['binding'])
        self.assertTrue({'binding', 'group', 'units', 'scopes', 'checks', 'cells', 'pairs', 'basis',
                         'basis_gaps', 'coverage', 'completion', 'verdict', 'ddi_package'} <= value.keys())
        self.assertEqual(value['cells'][0]['code_label'], '未见可疑')
        self.assertIn('gap_label', value['cells'][0])
        self.assertEqual(value['completion']['status'], 'complete')

    def test_references_binding_labels_and_accounting_cannot_be_tampered(self):
        original = sample()
        changes = [lambda r: r['cells'][0].update(unit_ids=['missing']),
                   lambda r: r['cells'][0].update(basis_ids=['missing']),
                   lambda r: r['cells'][0].update(pair_ids=['missing']),
                   lambda r: r['checks'][0].update(scope_id='missing'),
                   lambda r: r['binding'].update(input_hash='changed'),
                   lambda r: r['cells'][0].update(code_label='changed'),
                   lambda r: r['completion'].update(technical_incomplete=True),
                   lambda r: r['cells'].clear()]
        for change in changes:
            value = deepcopy(original); change(value)
            with self.subTest(change=change), self.assertRaises(ValueError):
                report.validate_report(value, binding=original['binding'])

    def test_projection_maps_author_labels_and_rejects_wrong_item(self):
        value = sample()
        value['display'] = {'shown':['issue','manual_required','not_checked','no_concern'], 'counts':['not_applicable','out_of_scope']}
        fmt = dict(item_key='item1', verdict_map={'已通过': '合理', '有提示': '不合理', '待核对': '需人工'})
        projected = report.project_for_table(value, fmt)
        self.assertEqual(projected['item_key'], 'item1')
        self.assertEqual(projected['child_run_id'], 'run1')
        self.assertEqual(projected['verdict'], '已通过')
        self.assertEqual(projected['findings'][0]['basis_text'], '原文一')
        with self.assertRaises(ValueError): report.project_for_table(value, dict(fmt, item_key='other'))

    def test_host_exit_seals_checks_input_and_final_contract(self):
        from app.services.general_task_service import _validate_general_authoring_result_contract
        value = sample(); v = version(); original = {'text': '合成输入'}
        with patch('app.services.check_items_contract.declaration', side_effect=AssertionError('legacy parsed')):
            result = submit_result(dict(status='success', output_object=value, output='结果'), version=v,
                run_id='run1', original_input=original, check_runner_binding=value['binding'], check_runner_object=object_input())
            self.assertTrue(verify_submission(result, run_id='run1', original_input=original, check_input=True))
            self.assertEqual(submit_result(result, version=v, run_id='run1', original_input=original), result)
            _validate_general_authoring_result_contract(v, result)
            adopted = adopt_child_result(result, run_id='run1', version_id='version1', original_input=original, check_input=True)
            self.assertEqual(adopted['output_object'], value)
            for mutate in (lambda r: r['output_object']['cells'][0].update(explanation='changed'),
                           lambda r: r['trace'].pop('result_submission')):
                invalid = deepcopy(result); mutate(invalid)
                with self.assertRaises(ValueError):
                    submit_result(invalid, version=v, run_id='run1', original_input=original)
                with self.assertRaises(ValueError): _validate_general_authoring_result_contract(v, invalid)
            with self.assertRaises(ValueError):
                submit_result(result, version=v, run_id='run1', original_input={'text': 'changed'})

    def test_checker_authoring_is_an_explicit_opt_in(self):
        with patch.dict('os.environ', {}, clear=True): self.assertFalse(contract.authoring_enabled())
        with patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': '1'}): self.assertTrue(contract.authoring_enabled())
