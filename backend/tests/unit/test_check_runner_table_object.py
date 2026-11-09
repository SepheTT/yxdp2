"""One synthetic object through scope, cells, sealing and table adoption."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services.check_runner import run_table_object
from app.services import user_table_review as table
from backend.tests.unit.test_check_runner_report import object_input, version, sample


def deps(**overrides):
    values = dict(scope_call=Mock(return_value={'decisions': [dict(unit_id='u1', scope_ids=['s1'], reason_label='已纳入', reason='在范围内')]}),
        cells_call=Mock(return_value={'cells': [dict(check_id='c1', target_id='u1', conclusion_code='no_concern',
            explanation='已核对', unit_ids=[], basis_ids=[], pair_ids=[])]}),
        providers={}, kb_search=Mock(return_value=[]), ddi_package=None)
    return {**values, **overrides}


class TableObjectTests(unittest.TestCase):
    def run_object(self, injected=None, obj=None, v=None):
        return run_table_object(None, run_id='run1', version_meta=v or version(), obj=obj or object_input(),
            user_id='author', emit=Mock(), deps=injected or deps())

    def test_object_sealed_and_captured_then_projected(self):
        result = self.run_object()
        self.assertEqual(result['status'], 'success')
        row = dict(status='success', parent_run_id='parent1', skill_id='skill1', skill_version_id='version1',
            skill_version_snapshot_json=version(), trace_json={'agent_trace': result['trace']},
            output_object_json=result['output_object'], inputs_json=object_input(), output_text=result['output'])
        ctx = SimpleNamespace(parent_run_id='parent1', user_table_child={'run_id': 'run1'},
                              user_table_calls=[], evidence_version={})
        with patch.object(table, 'fetch_one', return_value=row):
            child = table.capture_child(ctx, None, child_run_id='run1', frozen={'skill_id': 'skill1', 'skill_version_id': 'version1'})
        projected = table.extract_child_result(object_input(), '', child, {'conclusion_label': '结论', 'verdict_map': {'已通过': '合理', '待核对': '需人工', '有提示': '不合理'}})
        self.assertEqual(projected['verdict'], '已通过')
        self.assertIn('check_runner_report', projected)
        with self.assertRaises(ValueError):
            table.extract_child_result(dict(object_input(), item_key='other'), '', child, {'conclusion_label': '结论', 'verdict_map': {}})

    def test_model_reads_whole_author_text(self):
        injected = deps(rule_text='能力全文\n注意事项和举例：补充说明一')
        self.run_object(injected)
        for call in (injected['scope_call'], injected['cells_call']):
            messages = call.call_args.args[0]
            self.assertIn('注意事项和举例：补充说明一', messages[-1]['content'])

    def test_zero_cells_only_calls_scope(self):
        injected = deps(scope_call=Mock(return_value={'decisions': [dict(unit_id='u1', scope_ids=[], reason_label='只作参考', reason='范围外')]}))
        with patch('app.services.check_runner._basis_providers', side_effect=AssertionError('prepared')), \
             patch('app.services.check_runner.basis.collect', side_effect=AssertionError('basis prepared')), \
             patch('app.services.check_runner.cells.run_group', side_effect=AssertionError('cells prepared')):
            result = self.run_object(injected)
        injected['scope_call'].assert_called_once()
        injected['cells_call'].assert_not_called(); injected['kb_search'].assert_not_called()
        self.assertEqual(result['output_object']['completion']['status'], 'nothing_to_check')

    def test_failed_or_missing_cells_and_scope_pending_are_retryable_with_report(self):
        for injected, gap in [(deps(cells_call=Mock(side_effect=RuntimeError('call failed'))), 'call_failed'),
                              (deps(cells_call=Mock(return_value={'cells': []})), 'not_submitted'),
                              (deps(cells_call=Mock(return_value={'cells': [{'check_id': 'c1'}]})), 'not_submitted'),
                              (deps(scope_call=Mock(return_value=None)), None)]:
            with self.subTest(gap=gap):
                result = self.run_object(injected)
                self.assertEqual(result['status'], 'failed')
                self.assertTrue(result['output_object']['completion']['technical_incomplete'])
                if gap: self.assertEqual(result['output_object']['cells'][0]['gap'], gap)

    def test_business_manual_and_unresolved_sources_are_successful(self):
        for code, refs in [('manual_required', []), ('issue', ['missing'])]:
            injected = deps(cells_call=Mock(return_value={'cells': [dict(check_id='c1', target_id='u1', conclusion_code=code,
                explanation='请核对', unit_ids=refs, basis_ids=[], pair_ids=[])]}))
            result = self.run_object(injected)
            self.assertEqual(result['status'], 'success')
            self.assertEqual(result['output_object']['verdict'], '需人工')

    def test_provider_and_kb_errors_warn_and_control_errors_propagate(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        v = version(); v['output_schema_json']['result_contract']['checks'][0]['tools'] = ['drug_label']
        result = self.run_object(deps(providers={'drug_label': Mock(side_effect=RuntimeError('failed'))},
                                      kb_search=Mock(side_effect=RuntimeError('failed'))), v=v)
        self.assertTrue(result['warnings'])
        self.assertEqual(result['output_object']['basis_gaps']['module_missing']['drug_label']['u1'], ['module_error'])
        with self.assertRaises(ProviderQuotaExhausted):
            self.run_object(deps(kb_search=Mock(side_effect=ProviderQuotaExhausted())))

    def test_fake_modules_bind_every_row_and_shared_package_stays_open(self):
        v=version(); check=v['output_schema_json']['result_contract']['checks'][0]
        check['tools']=['drug_label','drug_interaction_db']
        v['skill_config_json']['tool_bindings']={name:{'name':'名称'} for name in check['tools']}
        obj=object_input(); obj['rows'].append(dict(row=3,fields={'名称':'名称二'})); obj['row_indices'].append(3)
        package=Mock(version='fixture-v1',source_label='资料包一')
        package.ingredients.side_effect=lambda name:[{'名称一':'entry1','名称二':'entry2'}[name]]
        package._pair.return_value=('Minor','对照正文')
        provider=Mock(return_value={'results':[], 'reason_codes':['not_found']})
        decisions=[dict(unit_id=f'u{i}',scope_ids=['s1'],reason_label='已纳入',reason='在范围内') for i in (1,2)]
        submissions=[dict(check_id='c1',target_id=f'u{i}',conclusion_code='no_concern',explanation='已核对',
                          unit_ids=[],basis_ids=[],pair_ids=[]) for i in (1,2)]
        result=self.run_object(deps(scope_call=Mock(return_value={'decisions':decisions}),
            cells_call=Mock(return_value={'cells':submissions}), providers={'drug_label':provider},ddi_package=package),obj=obj,v=v)
        self.assertEqual([args.args[0] for args in provider.call_args_list],[{'name':'名称一'},{'name':'名称二'}])
        self.assertEqual(package.ingredients.call_args_list,[unittest.mock.call('名称一'),unittest.mock.call('名称二')])
        package.close.assert_not_called()
        pair=result['output_object']['pairs'][0]
        self.assertEqual((pair['status_label'],pair['level_label']),('命中','轻微'))
        self.assertEqual(result['output_object']['ddi_package'],'fixture-v1')

    def test_package_load_failure_warns_without_stopping_object(self):
        v=version(); v['output_schema_json']['result_contract']['checks'][0]['tools']=['drug_interaction_db']
        injected=deps(); injected.pop('ddi_package')
        injected['load_ddi_package']=Mock(side_effect=ValueError('ddi_package_hash_mismatch'))
        result=self.run_object(injected,v=v)
        self.assertIn('check_runner_ddi_package_error',result['warnings'])
        self.assertIsNone(result['output_object']['ddi_package'])

    def test_revalidation_rejects_changed_frozen_input(self):
        injected=deps(revalidate=Mock(return_value=dict(object_input(),file_hash='changed')))
        with self.assertRaisesRegex(ValueError,'check_runner_input_changed'): self.run_object(injected)

    def test_summary_prioritizes_execution_status_over_partial_report(self):
        row = dict(item_index=0, item_key='item1', status='failed', attempt=1, error_code='check_runner_incomplete',
            frozen_input_json=object_input(), result_json={'result': {'verdict': '需人工', 'findings': []}})
        with patch('app.services.table_review_service.authorize', return_value=({'status': 'success'}, {})), \
             patch('app.services.table_review_service.read_access', return_value=(None, None)), \
             patch('app.services.workflow_v2_iteration_store.items', return_value=[row]), \
             patch('app.services.runtime_limits.table_completion', return_value={}):
            result = table.summary(None, 'parent1', user_id='author')
        self.assertEqual(result['counts']['technical_failures'], 1)
        self.assertEqual(result['items'][0]['result']['verdict'], '需人工')


class RuntimeBranchTests(unittest.TestCase):
    def test_new_contract_bypasses_legacy_parser_and_sandbox(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services import check_runner
        events=[]
        def execute(conn, **kwargs):
            kwargs['emit']('check_runner_scope', 'running', '正在判断范围')
            return {'status': 'success', 'output_object': sample()}
        with patch('app.services.check_items_contract.declaration', side_effect=AssertionError('legacy parsed')), \
             patch.object(check_runner, '_host_object', return_value=object_input()), \
             patch('app.services.common_result_exit_service.submission_input', return_value={'text': '输入'}), \
             patch.object(check_runner, 'run_table_object', side_effect=execute) as run, \
             patch.object(runtime, '_persist_artifacts', return_value=[]), \
             patch.object(runtime, 'stage_input_files', side_effect=AssertionError('sandbox staged')):
            runtime.run_tool_runtime_agent(run_id='run1', system_prompt='能力全文', user_input='输入', bound_files=[],
                agent_policy={}, version_meta=version(), progress_callback=events.append)
        self.assertEqual(run.call_args.kwargs['deps']['rule_text'], '能力全文')
        self.assertEqual(events[0]['event_type'], 'check_runner_scope')
        self.assertEqual(events[0]['status'], 'running')
        self.assertEqual(run.call_args.kwargs['obj'], object_input())

    def test_general_executor_preserves_exact_declaration_in_runtime_metadata(self):
        from app.services import general_task_service as tasks
        from app.services.check_runner.contract import declaration
        v=version()
        v['skill_config_json']=json.dumps(v['skill_config_json'])
        v['output_schema_json']=json.dumps(v['output_schema_json'])
        def run(**kwargs):
            self.assertEqual(declaration(kwargs['version_meta'])['schema_version'],'check_runner/v1')
            self.assertTrue(kwargs['version_meta']['evidence_required'])
            return {'status':'success'}
        with patch.object(tasks,'_build_system_prompt',return_value='核对名称'), \
             patch.object(tasks,'_extract_model_config',return_value={}), \
             patch.object(tasks,'_resolve_version_authoring_bundle',return_value=None), \
             patch('app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent',side_effect=run):
            result=tasks._execute_deep_agent.__wrapped__('run1',v,'合成输入',None)
        self.assertEqual(result['status'],'success')

    def test_old_contract_does_not_enter_new_runtime(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        with patch('app.services.check_runner.run_table_object', side_effect=AssertionError('new branch')), \
             patch.object(runtime, 'get_settings', side_effect=RuntimeError('legacy path reached')):
            with self.assertRaisesRegex(RuntimeError, 'legacy path reached'):
                runtime.run_tool_runtime_agent(run_id='run1', system_prompt='', user_input='输入', bound_files=[],
                    agent_policy={}, version_meta={})


class ParentExecutionTests(unittest.TestCase):
    def test_failed_child_report_is_persisted_and_retryable(self):
        from app.services import workflow_v2_iteration_store as store
        from app.services.general_workflow_v2_executors import NodeFailure
        from backend.tests.unit.test_check_runner_report import sample
        for failure, invalid in ((False, False), (True, False), (True, True)):
            value=sample()
            if invalid: value['binding']['table_ref']['item_key']='other'
            value['cells'][0].update(code='not_checked', code_label='未检查', gap='call_failed', gap_label='调用失败',
                                     origin='host', basis_ids=[])
            from app.services.check_runner import ledger
            from app.services.check_runner.model import Cell
            missing=Cell('c1','u1','not_checked',origin='host',gap='call_failed')
            value['completion']=ledger.completion([missing],value['coverage']); value['verdict']='需人工'
            row=dict(item_index=0,item_key='item1',status='pending',attempt=0,
                     frozen_input_json=json.dumps(object_input()),result_json='{}')
            definition=table.definition('核对名称',reviewer={'skill_id':'skill1'})
            ctx=SimpleNamespace(conn_factory=lambda:nullcontext(None),parent_run_id='parent1',check_budget=Mock(),
                deadline=time.monotonic()+60,cancel_probe=None,llm_invoke_factory=None,document_section_definition=None,
                user_table_definition=definition,table_journal_drain=None)
            child={'run_id':'run1','status':'failed','check_runner_report':value}
            def callback(index, item_ctx):
                item_ctx.user_table_child=child
                if failure: raise NodeFailure('workflow_skill_run_failed','未完成')
                return None,table.extract_child_result(object_input(),'',child,table.DEFAULT_RESULT_FORMAT),None,None
            def update(conn, saved, **kwargs):
                return {**saved,'status':kwargs.get('status',saved['status']),'attempt':1}
            def dispatch(rows, *, start, observe, **kwargs):
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=1) as pool:
                    task=start(rows[0],pool); task.future.result(); observe(task)
            with self.subTest(failure=failure), patch.object(store,'items',return_value=[row]), \
                 patch.object(store,'update_table',side_effect=update) as save, \
                 patch.object(table,'fetch_one',return_value={'status':'failed'}), \
                 patch('app.services.workflow_item_dispatch.dispatch_items',side_effect=dispatch):
                results=table.execute_items(ctx,callback)
            self.assertEqual(save.call_args.kwargs['status'],'failed')
            if invalid: self.assertNotIn('result',save.call_args.kwargs['result'])
            else: self.assertIn('check_runner_report',save.call_args.kwargs['result']['result'])
            self.assertEqual(results[0]['status'],'failed')


class TableObjectPersistencePGTests(unittest.TestCase):
    """Real terminal writers in an isolated schema, with synthetic model inputs."""
    @classmethod
    def setUpClass(cls):
        import uuid
        from app.core.database import get_conn
        cls.manager = get_conn()
        cls.conn = cls.manager.__enter__()
        cls.schema = 'runner_' + uuid.uuid4().hex
        cls.conn.execute(f'CREATE SCHEMA {cls.schema}')
        cls.conn.execute(f'SET search_path={cls.schema},public')
        cls.conn.execute('CREATE TABLE general_runs (LIKE public.general_runs INCLUDING DEFAULTS)')
        cls.conn.execute('CREATE TABLE skill_data_tables (skill_id text, enabled boolean)')
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.conn.execute(f'DROP SCHEMA {cls.schema} CASCADE')
        cls.conn.execute('RESET search_path')
        cls.conn.commit()
        cls.manager.__exit__(None, None, None)

    def exercise(self, *, stream, incomplete):
        from contextlib import ExitStack
        from app.core.database import loads_json
        from app.services import general_task_service as tasks, skill_run_service as streams
        v = dict(version(), runtime_status='ready', bundle_root_path='fixture')
        injected = deps(cells_call=Mock(return_value={'cells': []})) if incomplete else deps()
        def execute(run_id, version_meta, *args, **kwargs):
            original = loads_json(self.conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['inputs_json'], {})
            return run_table_object(self.conn, run_id=run_id, version_meta=version_meta, obj=object_input(),
                user_id='system', emit=Mock(), deps={**injected, 'original_input': original})
        with ExitStack() as stack:
            for target, value in [
                ('app.services.general_agent_runtime_service.resolve_bound_files', []),
                ('app.services.general_task_service._build_file_role_context', {'system': '', 'data': ''}),
                ('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids', []),
                ('app.services.runtime_limits.freeze_version', {}),
                ('app.services.content_deployment_service.capture_content_release_run_proof', None),
                ('app.services.general_task_service._ensure_skill_runs_create_accept', None),
                ('app.services.general_task_service._validate_launch_contract_runtime_files', None),
                ('app.services.general_task_service.append_general_run_event', None),
                ('app.services.general_run_event_service.append_general_run_event', None),
                ('app.services.record_per_object_fanout.finish_terminal_run', None),
            ]:
                stack.enter_context(patch(target, return_value=value))
            stack.enter_context(patch.object(tasks, '_enrich_version_with_skill_metadata', side_effect=lambda conn, version, **kw: version))
            stack.enter_context(patch.object(tasks, 'build_skill_version_snapshot', side_effect=lambda version, **kw: version))
            stack.enter_context(patch.object(tasks, 'run_heartbeat_sync', side_effect=lambda *a, **kw: nullcontext()))
            stack.enter_context(patch.object(tasks, '_execute_deep_agent', side_effect=execute))
            self.conn.execute('DELETE FROM general_runs'); self.conn.commit()
            if stream:
                self.conn.execute('''INSERT INTO general_runs
                    (run_id,skill_id,skill_version_id,user_id,status,engine_profile,runtime_mode,execution_protocol,input_text,
                     inputs_json,skill_version_snapshot_json,created_at)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                    ('run1', 'skill1', 'version1', 'system', 'running', 'general_flexible', 'deep_agent',
                     'tool_runtime_v1', '合成输入', json.dumps({'input_text': '合成输入'}), json.dumps(v),
                     # Relative to now: a fixed date overflows the int duration_ms after ~24.8 days.
                     datetime.now(timezone.utc).isoformat()))
                self.conn.commit()
                streams._finish_streamed_execution('run1', v, 'deep_agent', lambda: execute('run1', v), conn=self.conn)
            else:
                def run():
                    return tasks.run_skill_sync(self.conn, skill_id='skill1', version=v, input_text='合成输入',
                        user_id='system', run_id_override='run1', lifecycle_enforcement='allow_non_active', run_purpose='studio_eval')
                if incomplete:
                    with self.assertRaises(tasks._RecordedRunError): run()
                else: run()
        saved = self.conn.execute('SELECT status,output_object_json,trace_json FROM general_runs WHERE run_id=%s', ('run1',)).fetchone()
        self.assertEqual(saved['status'], 'failed' if incomplete else 'success')
        report = loads_json(saved['output_object_json'], {})
        self.assertEqual(report['schema_version'], 'check_runner/v1')
        self.assertEqual(report['completion']['technical_incomplete'], incomplete)
        self.assertIn('result_submission', loads_json(saved['trace_json'], {})['agent_trace'])

    def test_sync_persists_complete_and_partial_reports(self):
        for incomplete in (False, True):
            with self.subTest(incomplete=incomplete): self.exercise(stream=False, incomplete=incomplete)

    def test_stream_persists_complete_and_partial_reports(self):
        for incomplete in (False, True):
            with self.subTest(incomplete=incomplete): self.exercise(stream=True, incomplete=incomplete)

    def test_real_label_wiring_falls_back_to_package_with_level_and_reason(self):
        """Real module wiring: no hospital catalogue for this run, so the package answers."""
        import os
        from pathlib import Path
        import tempfile
        from scripts.labels.build_label_package import build
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        source = Path(temp.name) / 'source.json'
        source.write_text(json.dumps({'说明书': [{
            '主表': {'来源网站': 'site_a', '记录ID': '1', '通用名称': '甲药片', '企业名称': '某甲公司', '用法用量': '整节说明一'},
            '规格列表': [{'序号': 1, '规格': '10mg'}], '批准文号列表': [], '分类路径': [], '章节条目': [],
            '质检': {'结论': '通过'}}]}, ensure_ascii=False), encoding='utf-8')
        build(source, Path(temp.name) / 'package', package_version='test-v1')
        v = version()
        contract = v['output_schema_json']['result_contract']
        contract['checks'][0]['tools'] = ['drug_label']
        v['skill_config_json'] = {'check_runner': {'version': 1}, 'tool_bindings': {'drug_label': {'name': '名称'}},
                                  'tool_options': {'drug_label': {'sections': ['用法用量']}}}
        obj = dict(object_input(), rows=[dict(row=2, fields={'名称': '甲药片'})])
        injected = deps(cells_call=Mock(return_value={'cells': [dict(check_id='c1', target_id='u1', conclusion_code='no_concern',
            explanation='已核对', unit_ids=['u1'], basis_ids=['b1'], pair_ids=[])]}))
        injected.pop('providers')
        # The shared library's primary setting wins over the compatibility key.
        # Do not inherit a developer's unrelated package instead of this fixture.
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': '',
                                     'CHECK_RUNNER_LABEL_PACKAGE': str(Path(temp.name) / 'package')}):
            result = run_table_object(self.conn, run_id='run-label', version_meta=v, obj=obj,
                                      user_id='system', emit=Mock(), deps=injected)
        report = result['output_object']
        self.assertEqual(result['status'], 'success', result.get('warnings'))
        self.assertEqual(len(report['basis']), 1)
        item = report['basis'][0]
        self.assertEqual(item['title'], '甲药片（某甲公司，无文号）〔通用名一致，规格未对上或未提供〕')
        self.assertEqual((item['kind'], item['section'], item['text']), ('label', '用法用量', '整节说明一'))
        self.assertEqual(item['locator']['provider'], 'package')
        self.assertIn('label_catalog_scope_unavailable', item['locator']['fallback_reasons'])
        self.assertEqual(report['cells'][0]['basis_ids'], ['b1'])
