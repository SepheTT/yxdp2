"""Pinned batch inspect declarations, default precedence and compatibility."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.api.v1 import skill_runs as api
from app.schemas.auth import CurrentUser
from app.services import table_review_tool_inputs as service, user_table_review
from app.services.check_runner import tools
from app.services.check_runner.model import ToolSpec
from backend.tests.unit.test_check_runner_report import version


class TableToolInputsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'sample.csv'
        with self.path.open('w', newline='') as out:
            csv.writer(out).writerows([['编号', '名称'], ['1', '项目一']])
        self.graph = user_table_review.definition('核对', reviewer={'skill_id': 'skill1', 'skill_version_id': 'version1'})
        self.version = version()
        self.version['output_schema_json']['result_contract']['checks'][0]['tools'] = ['module_one']
        self.registry = {'module_one': ToolSpec(name='module_one', label='模块一', purpose='核对',
                         inputs=(('value', '输入值', True), ('extra', '补充', False)), default_options={}),
                         'module_two': ToolSpec(name='module_two', label='模块二', purpose='核对', inputs=(), default_options={})}
        registry_patch = patch.dict(tools.REGISTRY, self.registry, clear=True)
        registry_patch.start()
        self.addCleanup(registry_patch.stop)
        self.user = CurrentUser(user_id='author', display_name='测试者', role='member', auth_method='debug')

    def inspect(self, trial=None, graph=None, child=None):
        target = {'version': {'compiled_dsl_json': self.graph if graph is None else graph}}
        with patch('app.services.table_review_entry_service.require_workflow', return_value=target), \
             patch('app.services.table_review_entry_service.file_path_and_name', return_value=(self.path, '原始表.csv')), \
             patch.object(service, 'fetch_one', side_effect=[self.version if child is None else child, trial]) as read:
            result = api.inspect_table_review_endpoint(api.TableReviewInspectRequest(
                skill_id='batch', skill_version_id='batch-v1', file_id='file'), None, self.user)
        return result['data'], read

    def test_config_wins_and_schema_matches_trial_inspect(self):
        self.version['skill_config_json']['tool_bindings'] = {'module_one': {'value': '名称'}}
        result, read = self.inspect()
        self.assertEqual(result['tool_bindings_default'], {'module_one': {'value': '名称'}})
        self.assertEqual(read.call_count, 1)
        from app.api.v1 import skill_test
        with patch.object(skill_test, '_require_check_runner_trial_version', return_value=self.version), \
             patch('app.services.table_review_entry_service.file_path', return_value=self.path):
            trial = skill_test.api_inspect_check_runner_trial('skill1', 'version1',
                skill_test.CheckRunnerTrialInspectRequest(file_id='file'), None, self.user)
        self.assertEqual(result['tool_inputs'], trial['tool_inputs'])
        self.assertEqual([x['tool'] for x in result['tool_inputs']], ['module_one'])

    def test_trial_default_and_pinned_version(self):
        for stage in ('fill', 'list'):
            with self.subTest(stage=stage):
                trial = {'options_json': json.dumps({'check_runner_trial': {'stage': stage,
                         'mapping': {'tool_inputs': {'module_one': {'value': '名称'}}}}})}
                result, read = self.inspect(trial)
                self.assertEqual(result['tool_bindings_default'], {'module_one': {'value': '名称'}})
                self.assertEqual(read.call_args_list[0].args[2], ('skill1', 'version1'))
                self.assertEqual(read.call_args_list[1].args[2], ('skill1', 'version1'))
                query = read.call_args_list[1].args[1]
                self.assertIn("status='success'", query)
                self.assertIn("WHEN 'fill' THEN 0 ELSE 1 END, created_at DESC, run_id DESC", query)

    def test_no_defaults(self):
        result, _ = self.inspect()
        self.assertTrue(result['tool_inputs'])
        self.assertEqual(result['tool_bindings_default'], {})

    def test_defaults_filter_missing_headers_and_disabled_modules(self):
        bindings = {'module_one': {'value': '名称', 'extra': '已删除'}, 'module_two': {}}
        self.version['skill_config_json']['tool_bindings'] = bindings
        result, _ = self.inspect()
        self.assertEqual(result['tool_bindings_default'], {'module_one': {'value': '名称'}})
        self.version['skill_config_json']['tool_bindings'] = {}
        result, _ = self.inspect({'options_json': {'check_runner_trial': {'stage': 'fill', 'mapping': {'tool_inputs': bindings}}}})
        self.assertEqual(result['tool_bindings_default'], {'module_one': {'value': '名称'}})

    def test_inspect_returns_original_file_name_for_hand_off_display(self):
        result, _ = self.inspect()
        self.assertEqual(result['file_name'], '原始表.csv')

    def test_config_filtered_empty_does_not_fall_back_to_trial(self):
        self.version['skill_config_json']['tool_bindings'] = {'module_one': {'value': '已删除'}}
        result, read = self.inspect()
        self.assertEqual(result['tool_bindings_default'], {})
        self.assertEqual(read.call_count, 1)

    def test_non_check_runner_has_no_new_fields(self):
        result, _ = self.inspect(child={'skill_version_id': 'version1'})
        self.assertNotIn('tool_inputs', result)
        self.assertNotIn('tool_bindings_default', result)

    def test_legacy_and_unpinned_have_no_new_fields(self):
        for graph in ({}, user_table_review.definition('核对'),
                      user_table_review.definition('核对', reviewer={'skill_id': 'skill1'})):
            with self.subTest(graph=graph):
                # Legacy inspection retains its own parser; the new projection never queries versions.
                with patch('app.services.table_review_entry_service.inspect_table', return_value={'fields': {'名称': '名称'}}):
                    result, read = self.inspect(graph=graph)
                self.assertNotIn('tool_inputs', result)
                self.assertNotIn('tool_bindings_default', result)
                read.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class BatchMappingAcceptsModuleColumnsTests(unittest.TestCase):
    """Preview/start validate module columns against the pinned reviewer; runtime reads check structure."""
    setUp = TableToolInputsTests.setUp

    def mapping(self, tool_inputs):
        return {'sheet': 'CSV', 'header_rows': [1], 'data_start_row': 2, 'mapping_version': 'user-table-coordinates/v1',
                'column_mapping': {'编号': 'A', '名称': 'B'}, 'group_key_field': '编号', 'tool_inputs': tool_inputs}

    def preview(self, tool_inputs):
        from types import SimpleNamespace
        target = {'version': {'compiled_dsl_json': self.graph}}
        with patch('app.services.table_review_entry_service.require_workflow', return_value=target), \
             patch('app.services.table_review_entry_service.file_path', return_value=self.path), \
             patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='member')), \
             patch.object(service, 'fetch_one', return_value=self.version):
            return api.preview_table_review_endpoint(api.TableReviewPreviewRequest(
                skill_id='batch', skill_version_id='batch-v1', file_id='file', mapping=self.mapping(tool_inputs)), None, self.user)

    def test_preview_accepts_declared_module_columns(self):
        result = self.preview({'module_one': {'value': '名称'}})['data']
        self.assertTrue(result['ready'])

    def test_preview_rejects_missing_required_or_unknown_module(self):
        from fastapi import HTTPException
        for tool_inputs in ({'module_one': {'extra': '名称'}}, {'module_two': {}}, {'unknown': {'value': '名称'}}):
            with self.subTest(tool_inputs=tool_inputs), self.assertRaises(HTTPException) as caught:
                self.preview(tool_inputs)
            self.assertIn(caught.exception.detail, ('tool_inputs_required', 'tool_inputs_invalid'))

    def test_runtime_read_checks_structure_without_pinned_declaration(self):
        from types import SimpleNamespace
        def read(tool_inputs):
            with patch('app.services.table_review_entry_service.file_path', return_value=self.path), \
                 patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='member')):
                return user_table_review.read_material(None, {'file': 'file', 'mapping': json.dumps(self.mapping(tool_inputs))}, 'author')
        material = read({'module_one': {'value': '名称'}})
        self.assertEqual(material['objects'][0]['tool_inputs'] if 'tool_inputs' in material['objects'][0] else material.get('tool_inputs'),
                         {'module_one': {'value': '名称'}})
        for bad in ({'unknown': {'value': '名称'}}, {'module_one': {'value': '不存在的列'}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                read(bad)
