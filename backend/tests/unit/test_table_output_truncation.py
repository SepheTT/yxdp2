"""Real 36-page run shape with synthetic text, host receipts and Excel export."""
from tests.support import test_env  # noqa: F401
import copy
import json
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.common_result_exit_service import submit_result, verify_submission
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.table_review_export_service import workbook_bytes
from app.services.tool_runtime.run_tool_context import RunToolContext
from tests.unit import test_document_organize_route as fixture

COLUMNS = ['药品', '整理内容']
VERSION = dict(output_schema=dict(result_contract=dict(kind='json', export_formats=['xlsx'])))


class TableOutputRecoveryTests(unittest.TestCase):
    def test_saved_row_cap_rejects_whole_batch_and_reports_actual_10000(self):
        acc=TableRowAccumulator()
        acc.table=dict(columns=COLUMNS,rows=[self.row() for _ in range(10000)])
        receipt=acc.append(dict(start_row=10000,columns=COLUMNS,rows=[self.row()]))
        self.assertFalse(receipt['ok'])
        self.assertEqual(len(acc.table['rows']),10000)
        entry,=receipt['limit_hits']
        self.assertEqual((entry['effective_value'],entry['used'],entry['attempted']),(10000,10000,1))
        self.assertEqual(entry['unfinished'][0]['remaining'],1)

    def row(self):
        return dict(cells={'药品':'合成药', '整理内容':'仅合成原文'},
            basis=[dict(source_ref='forged', quote='未交付原文')])

    def test_broken_json_only_delivers_whole_rows_and_preserves_steps(self):
        raw = json.dumps(dict(columns=COLUMNS, rows=[self.row(), self.row()]), ensure_ascii=False)
        raw = raw[:raw.rfind('{"cells"')] + '{"cells":{"药品":"unfinished'
        result = submit_result(dict(output=raw, trace=dict(steps=[dict(tool='read_skill_kb_section')])),
            version=VERSION, run_id='r')
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['verification_status'], 'needs_manual')
        self.assertEqual(len(result['output_object']['rows']), 1)
        self.assertEqual(result['output_object']['rows'][0]['status'], '需人工')
        self.assertEqual(result['trace']['steps'][0]['tool'], 'read_skill_kb_section')
        self.assertTrue(verify_submission(result, run_id='r'))
        book = load_workbook(BytesIO(workbook_bytes(result['output_object'])))
        self.assertEqual(book.active.max_row, 2)
        self.assertIn('未完成', book['整理状态']['D2'].value)

    def test_empty_invalid_schema_and_invalid_rows_remain_reviewable(self):
        for raw, count in [('',0), ('not JSON',0), ('[]',0), ('{"columns":null,"rows":[]}',0),
                (json.dumps(dict(columns=COLUMNS,rows=[self.row(), {'cells':{}}])),1)]:
            with self.subTest(raw=raw):
                result = submit_result(dict(output=raw, trace={'steps':[{'tool':'read'}]}), version=VERSION)
                self.assertEqual(result['status'], 'success')
                self.assertEqual(result['verification_status'], 'needs_manual')
                self.assertEqual(len(result['output_object']['rows']), count)
                self.assertTrue(result['trace']['steps'])

    def test_failed_execution_keeps_its_failure_and_original_trace(self):
        result = submit_result(dict(status='failed',output='',trace=dict(steps=[dict(tool='read')])), version=VERSION)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['trace']['steps'], [dict(tool='read')])

    def test_accumulator_acknowledges_replay_and_rejects_invalid_batch_atomically(self):
        acc = TableRowAccumulator()
        args = dict(start_row=0,columns=COLUMNS,rows=[self.row()])
        self.assertTrue(acc.append(args)['ok'])
        replay = acc.append(args)
        self.assertTrue(replay['ok'])
        self.assertTrue(replay['already_saved'])
        for bad in [{**args, 'start_row':1,'columns':['不同列']},
                    {**args, 'start_row':1,'rows':[self.row(),dict(cells={})]}]:
            self.assertFalse(acc.append(bad)['ok'])
            self.assertEqual(len(acc.table['rows']), 1)
        table, floor = acc.finish('{"complete":true}')
        self.assertEqual(table['rows'][0]['basis'], [])
        self.assertEqual(table['rows'][0]['status'], '需人工')
        self.assertTrue(floor['needs_manual'])
        self.assertEqual(table['completion']['status'], 'partial')

    def test_later_delivery_cannot_validate_an_earlier_undelivered_claim(self):
        row = self.row()
        source = dict(source_ref='forged', document_id='doc', document_name='合成资料',
            page_no=1, excerpt='未交付原文')
        acc = TableRowAccumulator()
        with patch('app.services.structured_table_result_service.delivered_sources', return_value=[]):
            acc.append(dict(start_row=0, columns=COLUMNS, rows=[row]))
        with patch('app.services.structured_table_result_service.delivered_sources', return_value=[source]):
            table, floor = acc.finish('{"complete":true}')
        self.assertEqual(table['rows'][0]['basis'], [])
        self.assertEqual(table['rows'][0]['status'], '需人工')
        self.assertTrue(floor['needs_manual'])


class TableOutputTruncationPG(unittest.TestCase):
    setUpClass = classmethod(fixture.DocumentOrganizePG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.DocumentOrganizePG.tearDownClass.__func__)
    connection = fixture.DocumentOrganizePG.connection
    setUp = fixture.DocumentOrganizePG.setUp
    guide = fixture.DocumentOrganizePG.guide
    draft = fixture.DocumentOrganizePG.draft
    assets = fixture.DocumentOrganizePG.assets

    def run_book(self, *, mode='batches', final='complete', step_limit=None, bad_basis=False, max_input=None, wait_for_reminder=False, stop_submitting_after=None):
        texts = [f'第{page:02d}页合成药物说明。' + '超说明书原文与推荐用法，供合成回归核对。'*60
                 for page in range(1,37)]
        width = max(map(len,texts))
        texts = [t.ljust(width,'。') for t in texts]
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid, did, version = self.draft(conn)
            run, _ = self.assets(conn,fid,did,version,texts=texts,page_start=1)
            seen, deliveries, submitted = [], [], []
            pending_rows = []
            def rows_for(results):
                return [dict(cells={'药品':f'合成药{r["page_no"]}-{i}', '整理内容':r['content']},
                    basis=[dict(source_ref=('forged' if bad_basis and i==0 else r['source_ref']),
                        quote=('伪造剂量999mg' if bad_basis and i==1 else r['content']), page_no=r['page_no'])])
                    for r in results for i in range(5)]
            def final_response():
                if final == 'exception':
                    raise RuntimeError('synthetic provider error')
                if final == 'invalid':
                    return {'content':'not JSON'}
                if final == 'protocol':
                    return {'tool_calls':[dict(id='broken',type='function',function=dict(
                        name='append_table_rows',arguments='{"rows":['))], 'finish_reason':'length'}
                if mode == 'legacy':
                    value = json.dumps(dict(columns=COLUMNS,rows=rows_for(deliveries)),ensure_ascii=False)
                    if final == 'truncated':
                        value = value[:value.rfind('{"cells"')] + '{"cells":{"药品":"partial'
                    return dict(content=value, finish_reason='length' if final=='truncated' else 'stop')
                return dict(content='{"complete":true}' if final != 'truncated' else '{"complete":',
                    finish_reason='length' if final=='truncated' else 'stop')
            def model(messages, tools, **kwargs):
                seen.append(copy.deepcopy(messages))
                if not tools or {s['function']['name'] for s in tools} == {'append_table_rows'}:
                    return final_response()
                self.assertIn('append_table_rows', [s['function']['name'] for s in tools])
                returned = [json.loads(m['content']) for m in messages if m['role']=='tool']
                if not returned:
                    return {'tool_calls':[fixture._tool_call('read_skill_kb_section',dict(
                        document_name=fixture.TITLE,page_no=1,max_chars=width))]}
                last = returned[-1]
                if mode == 'legacy' and last.get('error') == 'table_submit_required':
                    # Legacy final-JSON compatibility can explicitly acknowledge
                    # a window; it cannot silently read ahead past the host gate.
                    return {'tool_calls':[fixture._tool_call('append_table_rows', dict(
                        start_row=0, columns=COLUMNS, rows=[],
                        no_entries_reason='合成旧格式测试：本批无新增行，最终JSON另行验证'))]}
                if 'reading_progress' in last:
                    deliveries.extend(last['results'])
                    if mode=='batches':
                        pending_rows.extend(rows_for(last['results']))
                    nudge = any('[宿主表格提交提醒]' in (m.get('content') or '') for m in messages)
                    if (mode=='batches' and (not wait_for_reminder or nudge or not last['continuation'])
                            and (stop_submitting_after is None or len(submitted)//5 < stop_submitting_after)):
                        rows = pending_rows[:]
                        pending_rows.clear()
                        submitted.extend(rows)
                        return {'tool_calls':[fixture._tool_call('append_table_rows', dict(
                            start_row=len(submitted)-len(rows),columns=COLUMNS,rows=rows))]}
                if mode=='batches':
                    self.assertTrue(last['ok'],last)
                reads = [p for p in returned if 'reading_progress' in p]
                if reads[-1]['continuation']:
                    return {'tool_calls':[fixture._tool_call('read_skill_kb_section', dict(
                        continuation=reads[-1]['continuation'],max_chars=width))]}
                return final_response()
            cfg = replace(self.settings, storage_root=Path(tmp), sandbox_staged_dir=Path(tmp))
            if max_input is not None:
                cfg = replace(cfg, skill_tool_loop_max_input_tokens=max_input)
            policy = json.loads(version['agent_policy_json'])
            if step_limit is not None:
                policy['max_steps'] = step_limit
            with patch.object(runtime,'get_settings',return_value=cfg), \
                 patch.object(runtime,'stage_input_files',return_value=Path(tmp)), \
                 patch.object(runtime,'cleanup_staged_dir'), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('no sandbox')), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                result = runtime.run_tool_runtime_agent(run_id=run,system_prompt=version['system_prompt'],
                    user_input='顺序整理36页全部超说明书用药，导出Excel',bound_files=[],agent_policy=policy,
                    version_meta=version,host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True))
            book = load_workbook(result['artifacts'][0]['stored_path'])
            self.assertEqual(result['status'],'success',result.get('error'))
            self.assertEqual(book.active.max_row,len(result['output_object']['rows'])+1)
            self.assertTrue(verify_submission(result,run_id=run))
            self.assertTrue(result['trace']['steps'])
            return result, seen, book

    def test_36_pages_180_long_rows_fully_delivered_without_final_replay(self):
        result, seen, book = self.run_book()
        self.assertEqual(len(result['output_object']['rows']),180)
        self.assertGreater(len(result['output']),400000)
        self.assertEqual(result['output_object']['completion']['status'],'complete')
        self.assertEqual(result['verification_status'],'verified')
        self.assertTrue(result['output_object']['reading_progress'][0]['complete'])
        self.assertEqual(book['整理状态']['B2'].value,180)
        self.assertLess(len(json.dumps(seen[-1],ensure_ascii=False)),100000)
        self.assertEqual(sum(s['tool']=='append_table_rows' for s in result['trace']['steps']),36)

    def test_invalid_and_truncated_final_keep_all_saved_rows(self):
        for final in ('invalid','truncated','protocol'):
            with self.subTest(final=final):
                result, _, book = self.run_book(final=final)
                self.assertEqual(len(result['output_object']['rows']),180)
                self.assertEqual(result['verification_status'],'needs_manual')
                self.assertEqual(result['output_object']['completion']['status'],'partial')
                self.assertIn('未完成',book['整理状态']['D2'].value)

    def test_budget_finalization_truncation_and_provider_error_preserve_batches(self):
        for final in ('complete','truncated','exception'):
            with self.subTest(final=final):
                result, _, book = self.run_book(final=final,step_limit=12)
                self.assertEqual(len(result['output_object']['rows']),30)
                self.assertEqual(result['verification_status'],'needs_manual')
                self.assertIn('未完成',book['整理状态']['D2'].value)
                self.assertIn('tool_loop_max_steps_reached',result['warnings'])
                self.assertEqual(result['output_object']['reading_progress'][0]['next_page_no'],7)

    def test_legacy_truncated_json_recovers_whole_rows(self):
        result, _, book = self.run_book(mode='legacy',final='truncated')
        self.assertEqual(len(result['output_object']['rows']),179)
        self.assertEqual(result['output_object']['completion']['reason'],'output_truncated')
        self.assertEqual(result['verification_status'],'needs_manual')
        self.assertIn('输出被截断',book['整理状态']['D2'].value)

    def test_budget_legacy_truncated_json_recovers_whole_rows(self):
        result, _, _ = self.run_book(mode='legacy',final='truncated',step_limit=6)
        self.assertEqual(len(result['output_object']['rows']),14)
        self.assertEqual(result['verification_status'],'needs_manual')
        self.assertTrue(any(s['tool']=='tool_loop_finalize' for s in result['trace']['steps']))

    def test_saved_rows_still_reject_forged_and_undelivered_basis(self):
        result, _, book = self.run_book(bad_basis=True)
        self.assertEqual(result['verification_status'],'needs_manual')
        self.assertEqual([r['status'] for r in result['output_object']['rows'][:5]],
            ['需人工','需人工','已核对依据','已核对依据','已核对依据'])
        self.assertEqual(book.active.cell(2,4).value,'需人工')
