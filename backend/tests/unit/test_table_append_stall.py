"""Synthetic replay/interruptions; real worker write-back to an isolated test PG."""
from tests.support import test_env  # noqa: F401
import copy
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_task_service as tasks
from app.services import skill_run_service as streaming
from app.core.database import utc_now_iso
from app.services.common_result_exit_service import verify_submission
from app.services.general_agent_runtime_service import DeepAgentError
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_runtime.run_tool_context import RunToolContext
from tests.unit import test_document_organize_route as fixture

COLUMNS = ['药品', '内容']


class AppendFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.acc = TableRowAccumulator()
        self.args = dict(start_row=0, columns=COLUMNS, rows=[dict(
            cells={'药品':'合成药', '内容':'合成内容'}, basis=[])])

    def test_replay_is_idempotent_even_after_later_batch_and_key_reordering(self):
        self.acc.append(self.args)
        self.acc.append({**self.args, 'start_row':1})
        replay = copy.deepcopy(self.args)
        replay['rows'][0]['cells'] = {'内容':'合成内容', '药品':'合成药'}
        for _ in range(6):
            result = self.acc.append(replay)
            self.assertTrue(result['ok'], result)
            self.assertTrue(result['already_saved'])
            self.assertEqual(result['next_start_row'], 2)
            self.assertIn('无需重复', result['notice'])
        self.assertEqual(len(self.acc.table['rows']), 2)

    def test_wrong_offset_and_changed_replay_are_actionable(self):
        self.acc.append(self.args)
        for bad in ({**self.args, 'start_row':10},
                    {**self.args, 'rows':[dict(cells={'药品':'别的药', '内容':'改了'}, basis=[])]}):
            result = self.acc.append(bad)
            self.assertFalse(result['ok'])
            self.assertEqual(result['next_start_row'], 1)
            self.assertIn('start_row 应为 1', result['notice'])
        self.assertEqual(len(self.acc.table['rows']), 1)

    def test_wrong_columns_and_cell_report_exact_field_atomically(self):
        self.acc.append(self.args)
        result = self.acc.append({**self.args, 'start_row':1, 'columns':['其他']})
        self.assertFalse(result['ok'])
        self.assertEqual(result['expected_columns'], COLUMNS)
        bad = copy.deepcopy(self.args)
        bad['start_row'] = 1
        bad['rows'].append(dict(cells={'药品':'合成药', '错误栏目':'内容'}, basis=[]))
        result = self.acc.append(bad)
        self.assertFalse(result['ok'])
        self.assertEqual(result['issues'][0]['row_index'], 2)
        self.assertIn('内容', result['issues'][0]['missing_fields'])
        self.assertIn('错误栏目', result['issues'][0]['extra_fields'])
        self.assertTrue(result['issues'][0]['fix'])
        self.assertEqual(len(self.acc.table['rows']), 1)
        bad['rows'] = [dict(cells={'药品':['bad'], '内容':'x'}, basis=[])]
        result = self.acc.append(bad)
        self.assertEqual(result['issues'][0]['field'], 'cells.药品')

    def test_basis_feedback_does_not_reject_or_upgrade_unsupported_rows(self):
        self.args['rows'][0]['basis'] = [dict(source_ref='forged', quote='未交付')]
        result = self.acc.append(self.args)
        self.assertTrue(result['ok'])
        self.assertTrue(result['needs_manual'])
        self.assertEqual(result['issues'][0]['field'], 'basis')
        self.assertIn('source_ref', result['issues'][0]['fix'])
        self.assertEqual(self.acc.table['rows'][0]['basis'], [])
        self.assertEqual(self.acc.table['rows'][0]['status'], '需人工')

    def test_basis_claim_reports_the_specific_invalid_field(self):
        source = dict(source_ref='s', excerpt='原文', page_no=1, document_id='d', document_name='doc')
        cases = [('source_ref','forged'),('quote','未交付'),('page_no',999),('document_id','other'),('document_name','other')]
        for field, value in cases:
            with self.subTest(field=field):
                acc = TableRowAccumulator()
                claim = dict(source_ref='s', quote='原文', page_no=1, document_id='d', document_name='doc')
                claim[field] = value
                args = copy.deepcopy(self.args)
                args['rows'][0]['basis'] = [claim]
                with patch('app.services.structured_table_result_service.delivered_sources',return_value=[source]):
                    result = acc.append(args)
                self.assertTrue(result['ok'])
                self.assertIn('basis[0].'+field,[i['field'] for i in result['issues']])
                self.assertEqual(acc.table['rows'][0]['basis'],[])

    def test_replay_does_not_requalify_basis_after_later_delivery(self):
        args = copy.deepcopy(self.args)
        args['rows'][0]['basis'] = [dict(source_ref='s', quote='原文')]
        self.acc.append(args)
        with patch('app.services.structured_table_result_service.delivered_sources', return_value=[
                dict(source_ref='s', excerpt='原文', page_no=1, document_id='d', document_name='doc')]):
            self.assertTrue(self.acc.append(args)['ok'])
        self.assertEqual(self.acc.table['rows'][0]['basis'], [])


class TableStallPG(unittest.TestCase):
    setUpClass = classmethod(fixture.DocumentOrganizePG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.DocumentOrganizePG.tearDownClass.__func__)
    connection = fixture.DocumentOrganizePG.connection
    setUp = fixture.DocumentOrganizePG.setUp
    guide = fixture.DocumentOrganizePG.guide
    draft = fixture.DocumentOrganizePG.draft
    assets = fixture.DocumentOrganizePG.assets

    def exercise(self, mode, *, worker=False, stream=False):
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid, did, version = self.draft(conn)
            run, ids = self.assets(conn, fid, did, version, texts=['合成原文。'], page_start=1)
            if mode == 'non_table':
                version = {**version, 'output_schema_json':json.dumps(dict(result_contract=dict(kind='text')))}
            now = utc_now_iso()
            conn.execute('UPDATE general_runs SET created_at=%s,started_at=%s WHERE run_id=%s',(now,now,run));conn.commit()
            requests, payloads = [], []
            batch = None
            def model(messages, tools, **kwargs):
                nonlocal batch
                requests.append(copy.deepcopy(messages))
                if mode == 'non_table' and not tools:
                    return dict(content='已读到的原文：合成原文。其余资料未读到，需人工核对。')
                if len(requests) == 1 or mode == 'non_table':
                    return dict(tool_calls=[fixture._tool_call('read_skill_kb_section',dict(
                        document_name=fixture.TITLE, page_no=1))])
                payload = json.loads([m['content'] for m in messages if m['role']=='tool'][-1])
                payloads.append(payload)
                if batch is None:
                    hit = payload['results'][0]
                    batch = dict(start_row=0, columns=COLUMNS, rows=[dict(
                        cells={'药品':'合成药', '内容':hit['content']}, basis=[dict(
                            source_ref=hit['source_ref'], quote=hit['content'], page_no=1)])])
                    if mode == 'empty_stall':
                        batch['start_row'] = 7
                elif mode in ('provider', 'deep_error'):
                    if mode == 'provider':
                        raise RuntimeError('synthetic provider interruption')
                    raise DeepAgentError('synthetic execution interruption', partial_trace={'steps':[dict(tool='synthetic_partial_step')]})
                elif mode == 'repair_offset':
                    if len(requests) == 3:
                        return dict(tool_calls=[fixture._tool_call('append_table_rows',{**batch,'start_row':9})])
                    if len(requests) == 4:
                        self.assertEqual(payload['next_start_row'],1)
                        self.assertIn('start_row 应为 1',payload['notice'])
                        return dict(tool_calls=[fixture._tool_call('append_table_rows',{**batch,'start_row':1})])
                    return dict(content='{"complete":true}')
                elif mode == 'repair_columns':
                    if len(requests) == 3:
                        return dict(tool_calls=[fixture._tool_call('append_table_rows',{**batch,'start_row':1,'columns':['错列']})])
                    if len(requests) == 4:
                        self.assertEqual(payload['expected_columns'],COLUMNS)
                        return dict(tool_calls=[fixture._tool_call('append_table_rows',{**batch,'start_row':1})])
                    return dict(content='{"complete":true}')
                elif mode == 'other_tool':
                    return dict(tool_calls=[fixture._tool_call('read_skill_kb_section',dict(document_name=fixture.TITLE,page_no=1))])
                return dict(tool_calls=[fixture._tool_call('append_table_rows',copy.deepcopy(batch))])
            runtime_steps = []
            cfg = replace(self.settings,storage_root=Path(tmp),sandbox_staged_dir=Path(tmp))
            policy = json.loads(version['agent_policy_json'])
            def execute(*_a, **_kw):
                result = runtime.run_tool_runtime_agent(run_id=run, system_prompt=version['system_prompt'],
                    user_input='整理全部药物导出Excel', bound_files=[],agent_policy=policy,version_meta=version,
                    host_conn=conn,run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True))
                runtime_steps.extend(result['trace']['steps'])
                return result
            with patch.object(runtime,'get_settings',return_value=cfg), \
                 patch.object(runtime,'stage_input_files',return_value=Path(tmp)), \
                 patch.object(runtime,'cleanup_staged_dir'), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('no sandbox')), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch.object(tasks,'_call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                if worker:
                    conn.execute("UPDATE general_runs SET status='queued',caller_is_admin=1 WHERE run_id=%s",(run,));conn.commit()
                    with patch.object(tasks,'get_conn',side_effect=self.connection), \
                         patch.object(tasks,'_execute_deep_agent',side_effect=execute):
                        tasks._run_task(run,dict(input_text='整理全部药物导出Excel'),{**version,'runtime_mode':'deep_agent'})
                    saved = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run,)).fetchone()
                    self.assertEqual(saved['status'],'success',saved['error_text'])
                    obj = json.loads(saved['output_object_json'])
                    trace = json.loads(saved['agent_trace_json'])
                    self.assertTrue(trace['steps'])
                    self.assertEqual(len(obj['rows']),1)
                    self.assertEqual(obj['completion']['status'],'partial')
                    self.assertTrue(trace['evidence_floor']['needs_manual'])
                    self.assertTrue(json.loads(saved['trace_json'])['agent_trace']['steps'])
                    return obj, payloads
                if stream:
                    result = streaming._finish_streamed_execution(run,version,'deep_agent',execute,conn=conn)
                    saved = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run,)).fetchone()
                    self.assertEqual(saved['status'],'success',saved['error_text'])
                    self.assertEqual(json.loads(saved['output_object_json']),result['output_object'])
                    self.assertEqual(json.loads(saved['agent_trace_json'])['steps'],result['trace']['steps'])
                    self.assertTrue(json.loads(saved['trace_json'])['agent_trace']['steps'])
                elif mode == 'non_table':
                    result = execute()
                    self.assertEqual(len(requests),6)
                    stop = [s for s in result['trace']['steps'] if s.get('tool') == 'tool_call_repeat_stop']
                    self.assertEqual([s['disposition'] for s in stop], ['finalize'])
                    self.assertIn('需人工核对', result['output'])
                    return
                else:
                    result = execute()
            self.assertEqual(result['status'],'success',result.get('error'))
            self.assertTrue(result['trace']['steps'])
            if mode == 'deep_error':
                self.assertIn('synthetic_partial_step',[step['tool'] for step in result['trace']['steps']])
            self.assertTrue(verify_submission(result,run_id=run))
            obj = result['output_object']
            book = load_workbook(result['artifacts'][0]['stored_path'])
            self.assertEqual(book.active.max_row,len(obj['rows'])+1)
            if mode.startswith('repair_'):
                self.assertEqual(obj['completion']['status'],'complete')
                self.assertEqual(len(obj['rows']),2)
            else:
                self.assertEqual(obj['completion']['status'],'not_completed' if mode=='empty_stall' else 'partial')
                self.assertEqual(result['verification_status'],'needs_manual')
                self.assertEqual(len(obj['rows']),0 if mode=='empty_stall' else 1)
                self.assertIn('工具调用重复' if 'stall' in mode or mode=='replay' or mode=='other_tool' else '中断',obj['completion']['notice'])
            return obj, payloads

    def test_repeated_saved_batch_delivers_once_and_stops_as_partial(self):
        obj, payloads = self.exercise('replay')
        self.assertEqual(obj['completion']['reason'],'tool_call_repeated')
        self.assertTrue(all(p['ok'] for p in payloads))
        self.assertTrue(any(p.get('already_saved') for p in payloads))

    def test_rejected_batch_loop_delivers_empty_reviewable_result(self):
        self.exercise('empty_stall')

    def test_wrong_offset_can_be_repaired_from_feedback(self):
        self.exercise('repair_offset')

    def test_wrong_columns_can_be_repaired_from_feedback(self):
        self.exercise('repair_columns')

    def test_provider_and_execution_interruptions_preserve_rows(self):
        for mode in ('provider','deep_error'):
            with self.subTest(mode=mode):
                self.exercise(mode)

    def test_other_tool_loop_in_table_mode_also_delivers_partial(self):
        self.exercise('other_tool')

    def test_worker_persists_partial_output_and_steps(self):
        for mode in ('replay','provider','deep_error'):
            with self.subTest(mode=mode):
                self.exercise(mode,worker=True)

    def test_non_table_loop_finalizes_after_five_identical_calls(self):
        self.exercise('non_table')

    def test_stream_persists_partial_rows_and_steps(self):
        for mode in ('replay','provider','deep_error'):
            with self.subTest(mode=mode):
                self.exercise(mode,stream=True)

    def test_stream_exception_writer_preserves_partial_trace(self):
        with self.connection() as conn:
            fid, did, version = self.draft(conn)
            run, _ = self.assets(conn,fid,did,version)
            now = utc_now_iso()
            conn.execute('UPDATE general_runs SET created_at=%s,started_at=%s,skill_version_snapshot_json=%s WHERE run_id=%s',
                (now,now,json.dumps(version,default=str),run));conn.commit()
            steps = [dict(tool='read_skill_kb_section'),dict(tool='append_table_rows')]
            error = DeepAgentError('synthetic fatal execution',partial_trace=dict(steps=steps))
            with patch.object(streaming,'get_conn',side_effect=self.connection), \
                 self.assertRaises(DeepAgentError):
                streaming._finish_streamed_execution(run,version,'deep_agent',lambda: (_ for _ in ()).throw(error),conn=conn)
            saved = conn.execute('SELECT status,agent_trace_json,trace_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()
            self.assertEqual(saved['status'],'failed')
            self.assertEqual(json.loads(saved['agent_trace_json'])['steps'],steps)
            self.assertEqual(json.loads(saved['trace_json'])['agent_trace']['steps'],steps)
