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
    def test_download_uses_existing_manual_label_without_repeating_stored_explanation_prefix(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from app.services.user_table_review_export_service import render_check_runner_workbook

        value = sample()
        explanation = '【待人工核对】合成出处未对上'
        value['cells'][0].update(code='manual_required', code_label='需人工', explanation=explanation)
        data = render_check_runner_workbook(dict(items=[dict(row_indices=[2], result=dict(check_runner_report=value))]))
        with BytesIO(data) as buffer:
            workbook = load_workbook(buffer)
            try:
                self.assertEqual(list(workbook['核查清单'].values)[1][3:5], ('需人工', '合成出处未对上'))
            finally:
                workbook.close()
        self.assertEqual(value['cells'][0]['explanation'], explanation)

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

    def test_batch_display_keeps_signed_partial_problem_and_rejects_unverified_reports(self):
        # This module imports fetch_one by name. Import it before replacing
        # the database function so later tests retain the real dependency.
        from app.services import table_review_service
        import json
        from app.services.check_runner import _host_object
        from app.services.general_task_service import build_skill_version_snapshot
        from app.services.skill_result_view_service import _verified_display_report, display_outcome

        v = version()
        v['output_schema_json']['result_contract']['checks'].append(
            dict(check_id='c2', label='检查二', instruction='核对数量', source_quote='核对数量', scope_id='s1'))
        obj = object_input()
        source = {key: obj[key] for key in ('file_id', 'file_hash', 'sheet')}
        frozen = {key: value for key, value in obj.items() if key not in source}
        frozen['cell_refs'] = {'A2': {**source, 'coordinate': 'A2'}}
        tool_inputs = {'drug_label': {'name': '名称'}}
        parent = 'parent1'
        with patch('app.core.database.fetch_one', side_effect=[
                {'parent_run_id': parent, 'user_id': 'owner'},
                {'frozen_input_json': json.dumps(frozen), 'result_json': json.dumps({'child_run': {'run_id': 'run1'}})},
                {'inputs_json': json.dumps({'_table_review': {'inputs': {'mapping': {'tool_inputs': tool_inputs}}}})},
        ]), patch.object(table_review_service, 'execution_access', return_value=(True, None)):
            obj = _host_object(None, 'run1', '', {'parent_run_id': parent, 'item_key': 'item1'})
        binding = report.binding_for(run_id='run1', version_id='version1', obj=obj)
        value = report.object_report(binding=binding, group=Group('g1', '组1', ('u1',)),
            units=[Unit('u1', 'g1', '合成条目', obj['rows'][0]['fields'], {**source, 'row': 2})],
            scopes=[Scope('s1', '所有条目', 'each')],
            checks=[CheckItem('c1', '检查一', '核对名称', 's1'), CheckItem('c2', '检查二', '核对数量', 's1')],
            decisions=[ScopeDecision('u1', ['s1'], '已纳入', '在范围内')],
            cells=[Cell('c1', 'u1', 'issue', '存在合成问题', unit_ids=['u1']),
                   Cell('c2', 'u1', 'not_checked', '没有收到结论', origin='host', gap='not_submitted')],
            pairs=[], basis=[], basis_gaps={}, ddi_package=None, result_scope='all')
        original = {'text': '合成输入'}
        result = submit_result(dict(status='success', output_object=value), version=v,
            run_id='run1', original_input=original, check_runner_binding=binding, check_runner_object=obj)
        self.assertEqual(result['status'], 'failed')
        adopted = adopt_child_result(result, run_id='run1', version_id='version1', original_input=original, check_input=True)
        saved = report.project_for_table(adopted['output_object'],
            {'item_key': 'item1', 'verdict_map': {'合理': '合理', '不合理': '不合理', '需人工': '需人工'}})
        item = dict(profile='user_table_review/v1', item_key='item1', frozen_input_json=json.dumps(frozen),
                    result_json=json.dumps({'result': saved}))
        child = dict(run_id='run1', skill_version_id='version1', status=result['status'], output=result['output'],
                     inputs_json=json.dumps(original), output_object_json=json.dumps(value),
                     trace_json=json.dumps({'agent_trace': result['trace']}),
                     skill_version_snapshot_json=json.dumps(build_skill_version_snapshot(v)))
        row = dict(label='组1', state='not_checked', execution_status='failed', result_completion={'state': 'incomplete'})
        verified = _verified_display_report(item, child, None, table_tool_inputs=tool_inputs)
        self.assertEqual(verified, value)
        self.assertEqual(display_outcome(row, verified), ('problem', '组1 · 检查一'))

        for invalid_item, invalid_child, invalid_tools in (
            (dict(item, result_json='{}'), child, tool_inputs),
            (item, dict(child, inputs_json=json.dumps({'text': '错输入'})), tool_inputs),
            (item, dict(child, trace_json='{}'), tool_inputs),
            (dict(item, item_key='other'), child, tool_inputs),
            (item, child, {'other': {'column': '名称'}}),
        ):
            self.assertIsNone(_verified_display_report(invalid_item, invalid_child, None, table_tool_inputs=invalid_tools))
        self.assertEqual(display_outcome(row, None), ('not_finished', None))

    def test_checker_authoring_is_an_explicit_opt_in(self):
        with patch.dict('os.environ', {}, clear=True): self.assertFalse(contract.authoring_enabled())
        with patch.dict('os.environ', {'CHECK_RUNNER_AUTHORING': '1'}): self.assertTrue(contract.authoring_enabled())
