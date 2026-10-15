"""Whole-table trial with synthetic material and fake model calls."""
from copy import deepcopy
from pathlib import Path
import csv
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.services import check_runner as runner
# setUp patches app.core.database.fetch_one at its source. Import every module that binds it by
# name first, so a first import during a patch cannot capture the mock for later test modules.
import app.api.v1.skill_test  # noqa: F401
import app.services.common_result_exit_service  # noqa: F401
import app.services.deep_agent_tool_runtime_service  # noqa: F401
import app.services.general_task_service  # noqa: F401
import app.services.skill_run_service  # noqa: F401
import app.services.table_review_entry_service  # noqa: F401
from backend.tests.unit.test_check_runner_report import version


def mapping():
    return dict(sheet='表1', header_rows=[1], data_start_row=2,
        column_mapping={'分组号': 'A', '名称': 'B', '备注': 'C'},
        mapping_version='user-table-coordinates/v1', group_key_field='分组号', group_continuation='previous')


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'sample.csv'
        with self.path.open('w', encoding='utf-8', newline='') as handle:
            csv.writer(handle).writerows([['分组号', '名称', '备注'], ['', '名称0', '说明'],
                ['组1', '名称1', '说明'], ['', '名称2', '说明'], ['', '名称3', '说明'],
                ['组2', '名称4', '说明'], ['', '名称5', '说明'], ['', '名称6', '说明'],
                ['组3', '名称7', '说明'], ['', '名称8', '说明']])
        self.v = version()
        self.v['logic_notes'] = '核对名称；注意事项：名称都在范围内'
        self.v['input_schema_json'] = {'fields': [dict(key='text', type='text', required=True)]}
        self.options = dict(stage='list', limit=2, mapping=mapping(), file_id='file1')
        self.row = dict(run_id='list1', user_id='author', caller_is_admin=False, skill_id='skill1',
            skill_version_id='version1', run_purpose='studio_eval', status='success',
            options_json={'check_runner_trial': self.options}, inputs_json={'text': '试做：整表样例'},
            skill_version_snapshot_json={'_check_runner_contract': runner.contract.declaration(self.v)})
        self.saved = None
        def fetch(conn, sql, params=()):
            if 'skill_versions' in sql: return self.v
            if 'encounter_run_bindings' in sql: return None
            if 'general_runs' in sql: return self.saved if params[0] == 'list1' and self.row['run_id'] != 'list1' else self.row
            raise AssertionError(sql)
        self.fetch = patch('app.core.database.fetch_one', side_effect=fetch); self.fetch.start(); self.addCleanup(self.fetch.stop)
        self.file = patch('app.services.table_review_entry_service.file_path', return_value=self.path)
        self.resolve_file = self.file.start(); self.addCleanup(self.file.stop)
        self.prompt = patch('app.services.general_task_service._build_system_prompt', side_effect=lambda v, **kw: v['logic_notes'])
        self.prompt.start(); self.addCleanup(self.prompt.stop)
        def scope_call(messages, tool):
            lines = messages[-1]['content'].split('条目（编号 | 内容）：\n')[1].splitlines()
            return {'decisions': [dict(unit_id=line.split(' | ')[0], scope_ids=['s1'], reason_label='已纳入', reason='在范围内') for line in lines]}
        self.scope = Mock(side_effect=scope_call)
        def cells_call(messages, tool):
            lines = messages[-1]['content'].split('要填的格（检查项编号 | 名称 | 原话 | 范围 | 目标）：\n')[1].split('\n范围判断')[0].splitlines()
            return {'cells': [dict(check_id=line.split(' | ')[0], target_id=line.split('目标：')[1].split(' | ')[0],
                conclusion_code='no_concern', explanation='已核对', unit_ids=[], basis_ids=[], pair_ids=[]) for line in lines]}
        self.cells = Mock(side_effect=cells_call)

    def run_trial(self, **deps):
        return runner.run_trial(None, run_id=self.row['run_id'], version_meta=self.v,
            options=runner.TrialOptions.model_validate(self.options), emit=Mock(),
            deps=dict(scope_call=self.scope, cells_call=self.cells, providers={}, kb_search=Mock(return_value=[]), **deps))

    def list_then_fill(self):
        result = self.run_trial()
        self.saved = deepcopy(self.row)
        self.saved.update(output_object_json=result['output_object'], output=result['output'], trace_json={'agent_trace': result['trace']})
        self.row = deepcopy(self.row); self.row['run_id'] = 'fill1'
        self.options = {**self.options, 'stage': 'fill', 'list_run_id': 'list1'}
        self.row['options_json'] = {'check_runner_trial': self.options}
        return result

    def test_list_counts_cross_group_batch_and_no_basis_or_cells(self):
        with patch.object(runner, 'run_table_object', side_effect=AssertionError('object flow')), \
             patch('app.services.check_runner.basis.collect', side_effect=AssertionError('basis')):
            report = self.run_trial()['output_object']
        self.assertEqual(report['coverage']['total'], 9)
        self.assertEqual(len(report['coverage']['unassigned']), 1)
        self.assertEqual(len(report['groups']), 3)
        self.assertEqual(len(report['units']), 9)
        self.assertEqual(report['objects'], [])
        self.scope.assert_called_once(); self.cells.assert_not_called()
        self.assertIn('u9 |', self.scope.call_args.args[0][-1]['content'])

    def test_fill_uses_object_flow_and_saved_decisions(self):
        self.list_then_fill(); self.scope.reset_mock()
        with patch.object(runner, 'run_table_object', wraps=runner.run_table_object) as objects:
            result = self.run_trial()
        self.assertEqual(len(result['output_object']['objects']), 2)
        self.assertEqual(objects.call_count, 2)
        self.scope.assert_not_called()
        self.assertEqual(result['status'], 'success', result)

    def test_stage_and_limit_types_rejected(self):
        for changes in [dict(stage='other'), dict(stage=1), dict(limit=0), dict(limit=11), dict(limit=True),
                        dict(limit='2'), dict(limit=2.5), dict(stage='fill'), dict(mapping=[]), dict(file_id='')]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                runner.TrialOptions.model_validate({**self.options, **changes})

    def test_file_mapping_scope_and_author_drift_rejected(self):
        self.list_then_fill()
        original = self.path.read_bytes()
        row, saved, options, v = deepcopy((self.row, self.saved, self.options, self.v))
        for change in ('file', 'mapping', 'scope', 'user', 'version'):
            with self.subTest(change=change):
                self.row, self.saved, self.options, self.v = deepcopy((row, saved, options, v))
                self.row['options_json'] = {'check_runner_trial': self.options}
                self.path.write_bytes(original)
                if change == 'file': self.path.write_bytes(original + b'\n')
                if change == 'mapping': self.options['mapping']['data_start_row'] = 999
                if change == 'scope': self.v['logic_notes'] += '补充说明'
                if change == 'user': self.saved['user_id'] = 'other'
                if change == 'version': self.saved['skill_version_id'] = 'other'
                with self.assertRaisesRegex(ValueError, '清单已过期，请重新列清单'):
                    self.run_trial()

    def test_file_access_uses_persisted_actor_and_denies_cross_user(self):
        self.resolve_file.side_effect = ValueError('file_not_accessible')
        with self.assertRaisesRegex(ValueError, 'file_not_accessible'): self.run_trial()
        self.assertEqual(self.resolve_file.call_args.args[2:], ('author', False))

    def test_purpose_version_and_binding_from_host(self):
        for purpose in ('production_review', 'other'):
            self.row['run_purpose'] = purpose
            self.assertIsNone(runner.resolve_trial(None, 'list1', self.v, {'check_runner_trial': {'stage': 'bad'}}))
        self.row['run_purpose'] = 'studio_eval'
        self.row['skill_version_id'] = 'other'
        with self.assertRaises(ValueError): runner.resolve_trial(None, 'list1', self.v, {'check_runner_trial': self.options})
        self.row['skill_version_id'] = 'version1'
        self.row['options_json']['_table_object_binding'] = {'item_key': 'item1'}
        with self.assertRaises(ValueError): runner.resolve_trial(None, 'list1', self.v, {'check_runner_trial': self.options})

    def test_host_fills_required_text_and_sealed_trial_survives_exit(self):
        inputs = runner.trial_inputs(self.v, {}, self.options)
        self.assertEqual(inputs, {'text': '试做：整表样例'})
        self.assertEqual(runner.trial_inputs(self.v, {'text': '说明'}, self.options)['text'], '说明')
        result = self.run_trial()
        from app.services.common_result_exit_service import submit_result, verify_submission
        from app.services.general_task_service import _validate_general_authoring_result_contract
        result = submit_result(result, version=self.v, run_id='list1', original_input=self.row['inputs_json'])
        _validate_general_authoring_result_contract(self.v, result)
        self.assertTrue(verify_submission(result, run_id='list1', version_id='version1'))
        changed = deepcopy(result); changed['output_object']['coverage']['total'] = 10
        with self.assertRaises(ValueError): submit_result(changed, version=self.v, run_id='list1')

    def test_request_cannot_replace_persisted_options_or_version(self):
        requested = {'check_runner_trial': {**self.options, 'file_id': 'other'}}
        selected = runner.resolve_trial(None, 'list1', self.v, requested)
        self.assertEqual(selected.file_id, 'file1')
        self.row['skill_version_snapshot_json'] = {}
        with self.assertRaises(ValueError): runner.resolve_trial(None, 'list1', self.v, requested)

    def test_runtime_dispatches_trial_without_object_or_sandbox(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        with patch.object(runner, 'run_trial', return_value={'status': 'success'}) as trial, \
             patch.object(runner, '_host_object', side_effect=AssertionError('object bound')), \
             patch.object(runtime, 'stage_input_files', side_effect=AssertionError('sandbox')):
            runtime.run_tool_runtime_agent(run_id='list1', system_prompt='', user_input='', bound_files=[],
                agent_policy={}, version_meta=self.v, check_runner_trial=runner.TrialOptions.model_validate(self.options))
        self.assertEqual(trial.call_args.kwargs['options'].stage, 'list')

    def test_general_executor_passes_typed_trial_and_ignores_self_reported_purpose(self):
        from app.services import general_task_service as tasks
        from app.services import deep_agent_tool_runtime_service as runtime
        for persisted, claimed in [('studio_eval', 'production_review'), ('production_review', 'studio_eval')]:
            self.row['run_purpose'] = persisted
            with patch.object(tasks, 'fetch_one', side_effect=lambda *a, **kw: self.row if 'encounter_run_bindings' not in a[1] else None), \
                 patch.object(tasks, '_extract_model_config', return_value={}), \
                 patch.object(tasks, '_resolve_version_authoring_bundle', return_value=None), \
                 patch.object(runtime, 'run_tool_runtime_agent', return_value={'status': 'success'}) as run:
                tasks._execute_deep_agent.__wrapped__('list1', self.v, '', None, conn=object(),
                    runtime_options={'check_runner_trial': self.options}, run_purpose=claimed)
            selected = run.call_args.kwargs['check_runner_trial']
            self.assertEqual(selected is None, persisted != 'studio_eval')
            if selected is not None: self.assertIsInstance(selected, runner.TrialOptions)

    def test_preview_supplies_text_before_validation_and_persistence(self):
        import asyncio
        from unittest.mock import AsyncMock
        from app.api.v1 import skill_test
        from app.schemas.auth import CurrentUser
        async def stream():
            yield 'result'
        req = skill_test.SavedVersionPreviewRequest(runtime_options={'check_runner_trial': self.options})
        with patch.object(skill_test, 'fetch_one', side_effect=[dict(skill_id='skill1', owner_user_id='author'), self.v]), \
             patch('app.services.skill_run_service.stream_skill_run', new_callable=AsyncMock, return_value=('list1', stream())) as start:
            # A private loop: asyncio.run() would clear the thread's current loop for later tests.
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(skill_test.api_preview_saved_version('skill1', 'version1', req, conn=None,
                    current_user=CurrentUser('author', 'member', '名称', 'debug')))
            finally:
                loop.close()
        self.assertEqual(start.call_args.kwargs['inputs'], {'text': '试做：整表样例'})
        self.assertEqual(start.call_args.kwargs['run_purpose'], 'studio_eval')

    def test_partial_fill_retains_valid_report_and_cancellation_propagates(self):
        self.list_then_fill()
        self.cells.return_value = {'cells': []}; self.cells.side_effect = None
        result = self.run_trial()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(len(result['output_object']['objects']), 2)
        self.assertTrue(result['output_object']['objects'][0]['completion']['technical_incomplete'])
        from app.services.common_result_exit_service import submit_result
        changed = deepcopy(result); changed['status'] = 'success'
        with self.assertRaisesRegex(ValueError, 'check_runner_execution_status_invalid'):
            submit_result(changed, version=self.v, run_id='fill1', original_input=self.row['inputs_json'])
        from app.llm.client import LLMCallCancelled
        with self.assertRaises(LLMCallCancelled): self.run_trial(should_continue=lambda: False)


class TrialPersistencePGTests(unittest.TestCase):
    """Real host records, file visibility and persisted list reuse in a private schema."""
    @classmethod
    def setUpClass(cls):
        import uuid
        from app.core.database import get_conn
        cls.manager = get_conn(); cls.conn = cls.manager.__enter__()
        cls.schema = 'trial_' + uuid.uuid4().hex
        cls.conn.execute(f'CREATE SCHEMA {cls.schema}')
        cls.conn.execute(f'SET search_path={cls.schema},public')
        for name in ('general_runs', 'skill_versions', 'files'):
            cls.conn.execute(f'CREATE TABLE {name} (LIKE public.{name} INCLUDING DEFAULTS)')
        cls.conn.execute('CREATE TABLE encounter_run_bindings (run_id text)')
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls):
        # Pooled connections keep session settings; never hand a private search_path back to the pool.
        cls.conn.rollback(); cls.conn.execute(f'DROP SCHEMA {cls.schema} CASCADE'); cls.conn.execute('RESET search_path'); cls.conn.commit()
        cls.manager.__exit__(None, None, None)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'sample.csv'
        with self.path.open('w', encoding='utf-8', newline='') as handle:
            csv.writer(handle).writerows([['分组号', '名称', '备注'], ['', '名称0', '说明'],
                ['组1', '名称1', '说明'], ['', '名称2', '说明'], ['', '名称3', '说明'],
                ['组2', '名称4', '说明'], ['', '名称5', '说明'], ['', '名称6', '说明'],
                ['组3', '名称7', '说明'], ['', '名称8', '说明']])
        self.v = version(); self.v['logic_notes'] = '核对名称'
        self.options = dict(stage='list', limit=2, mapping=mapping(), file_id='file1')
        for name in ('general_runs', 'skill_versions', 'files'): self.conn.execute(f'DELETE FROM {name}')
        self.conn.execute('''INSERT INTO skill_versions
            (skill_id,skill_version_id,version_label,runtime_mode,execution_protocol,authoring_meta_json,
             skill_config_json,output_schema_json,logic_notes,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            ('skill1', 'version1', 'v1', 'deep_agent', 'tool_runtime_v1', json.dumps({'evidence_required': True}),
             json.dumps(self.v['skill_config_json']), json.dumps(self.v['output_schema_json']), '核对名称', '2026-10-15'))
        import hashlib
        self.conn.execute('''INSERT INTO files (file_id,original_name,stored_path,file_sha256,file_size_bytes,
            owner_user_id,visibility_scope,lifecycle_status,source_channel,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''', ('file1', 'sample.csv', str(self.path),
            hashlib.sha256(self.path.read_bytes()).hexdigest(), self.path.stat().st_size,
            'author', 'user', 'active', 'upload', '2026-10-15'))
        self.conn.commit()

    def create_run(self, run_id, options, user_id='author', purpose='studio_eval'):
        self.conn.execute('''INSERT INTO general_runs
            (run_id,skill_id,skill_version_id,user_id,status,engine_profile,runtime_mode,execution_protocol,
             input_text,inputs_json,options_json,skill_version_snapshot_json,run_purpose,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (run_id, 'skill1', 'version1', user_id, 'running', 'general_flexible', 'deep_agent', 'tool_runtime_v1',
             '试做：整表样例', json.dumps({'text': '试做：整表样例'}), json.dumps({'check_runner_trial': options}),
             json.dumps({'_check_runner_contract': runner.contract.declaration(self.v)}), purpose, '2026-10-15'))
        self.conn.commit()

    def execute(self, run_id, options):
        def scope_call(messages, tool):
            lines = messages[-1]['content'].split('条目（编号 | 内容）：\n')[1].splitlines()
            return {'decisions': [dict(unit_id=line.split(' | ')[0], scope_ids=['s1'], reason_label='已纳入', reason='在范围内') for line in lines]}
        def cells_call(messages, tool):
            lines = messages[-1]['content'].split('要填的格（检查项编号 | 名称 | 原话 | 范围 | 目标）：\n')[1].split('\n范围判断')[0].splitlines()
            return {'cells': [dict(check_id=line.split(' | ')[0], target_id=line.split('目标：')[1].split(' | ')[0],
                conclusion_code='no_concern', explanation='已核对', unit_ids=[], basis_ids=[], pair_ids=[]) for line in lines]}
        return runner.run_trial(self.conn, run_id=run_id, version_meta=self.v,
            options=runner.TrialOptions.model_validate(options), emit=Mock(),
            deps=dict(scope_call=Mock(side_effect=scope_call), cells_call=Mock(side_effect=cells_call), providers={}, kb_search=Mock(return_value=[])))

    def save_list(self):
        self.create_run('list1', self.options)
        result = self.execute('list1', self.options)
        self.conn.execute('UPDATE general_runs SET status=%s,output=%s,output_object_json=%s,trace_json=%s WHERE run_id=%s',
            (result['status'], result['output'], json.dumps(result['output_object']), json.dumps({'agent_trace': result['trace']}), 'list1'))
        self.conn.commit()
        return result

    def test_persisted_list_reused_by_fill_and_real_file_visibility(self):
        self.assertEqual(self.save_list()['output_object']['coverage']['total'], 9)
        options = {**self.options, 'stage': 'fill', 'list_run_id': 'list1'}
        self.create_run('fill1', options)
        with patch('app.services.check_runner.scope.model_call', side_effect=AssertionError('new decisions')):
            self.assertEqual(len(self.execute('fill1', options)['output_object']['objects']), 2)
        self.create_run('other1', self.options, user_id='other')
        with self.assertRaisesRegex(ValueError, 'not found or is not visible'): self.execute('other1', self.options)

    def test_persisted_purpose_and_file_mapping_drift(self):
        self.save_list()
        self.create_run('production1', {'stage': 'invalid'}, purpose='production_review')
        self.assertIsNone(runner.resolve_trial(self.conn, 'production1', self.v, {'check_runner_trial': self.options}))
        options = {**self.options, 'stage': 'fill', 'list_run_id': 'list1'}
        self.create_run('fill1', options)
        original = self.path.read_bytes()
        self.path.write_bytes(original + b'\n')
        with self.assertRaisesRegex(ValueError, '清单已过期，请重新列清单'): self.execute('fill1', options)
        self.path.write_bytes(original)
        options['mapping'] = {**mapping(), 'group_continuation': None}
        self.create_run('fill2', options)
        with self.assertRaisesRegex(ValueError, '清单已过期，请重新列清单'): self.execute('fill2', options)


if __name__ == '__main__': unittest.main()
