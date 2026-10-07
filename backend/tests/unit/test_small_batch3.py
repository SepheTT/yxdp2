"""Empty-batch recovery and floor metadata export regressions; no live model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from app.services.evidence_floor_service import audit_evidence_floor
from app.services.structured_table_result_service import TABLE_BASIS_PROMPT
from app.services.table_review_export_service import workbook_bytes
from app.services.tool_runtime.table_rows_tool import SCHEMA
from app.services.user_table_review import extract_child_result, DEFAULT_RESULT_FORMAT
from scripts.acceptance.platform_live_check import check_export
from tests.unit import test_organize_rows_rejected as organize_fixture
from tests.unit import test_document_organize_route as runtime_fixture
from tests.unit.test_table_export_readable import projection


class EmptyBatchRecovery(unittest.TestCase):
    setUp = organize_fixture.OrganizeRowsRejectedTests.setUp
    hit = organize_fixture.OrganizeRowsRejectedTests.hit
    read = organize_fixture.OrganizeRowsRejectedTests.read
    append = organize_fixture.OrganizeRowsRejectedTests.append

    def test_seven_saved_rows_recover_after_twelve_empty_rejections(self):
        hit = self.hit('合成逐字原文。', 'one')
        self.read(hit)
        for _ in range(7):
            result = self.append(hit, hit['content'])
            self.acc.returned('append_table_rows', result)
        self.read(hit); self.read(hit)
        original = deepcopy(self.acc.table)
        args = dict(start_row=7, columns=['内容'], rows=[])
        for _ in range(12):
            result = self.acc.append(args)
            self.assertFalse(result['ok'])
            self.assertIn('若本节确无条目，请填写 no_entries_reason（一句话说明本节为何无条目）',
                          str(result['issues']))
            self.assertIn('续读已暂停', result['notice'])
            self.assertIn('start_row=7', result['notice'])
            self.acc.returned('append_table_rows', result)
            self.assertIsNotNone(self.acc.before_read('read_skill_kb_section', {}))
            self.assertEqual(self.acc.table, original)
        result = self.acc.append(dict(args, no_entries_reason='本节仅有目录，没有待整理条目。'))
        self.assertTrue(result['ok'])
        self.assertEqual(result['saved_rows'], 7)
        self.assertFalse(self.acc.pending_rejection)
        self.acc.returned('append_table_rows', result)
        self.assertIsNone(self.acc.before_read('read_skill_kb_section', {}))
        self.assertEqual(self.acc.table, original)
        table, floor = self.acc.finish('{"complete":true}')
        self.assertEqual(table['completion']['status'], 'complete')
        self.assertFalse(floor['needs_manual'])
        self.assertEqual([r['status'] for r in table['rows']], ['已核对依据'] * 7)
        self.assertEqual(self.acc.steps[-1]['reason'], '本节仅有目录，没有待整理条目。')

    def test_invalid_no_entries_cannot_open_gate_or_add_rows(self):
        hit = self.hit('目录。', 'one')
        self.read(hit); self.read(hit)
        for reason in (None, '', '  ', 1, '长' * 1001):
            with self.subTest(reason_type=type(reason).__name__):
                result = self.acc.append(dict(start_row=0, columns=['内容'], rows=[], no_entries_reason=reason))
                self.assertFalse(result['ok'])
                self.acc.returned('append_table_rows', result)
                self.assertIsNotNone(self.acc.before_read('search_skill_kb', {}))
                self.assertIsNone(self.acc.table)
        for start in (1, False, '0'):
            with self.subTest(start=start):
                result = self.acc.append(dict(start_row=start, columns=['内容'], rows=[], no_entries_reason='只有目录。'))
                self.assertFalse(result['ok'])
                self.acc.returned('append_table_rows', result)
                self.assertIsNotNone(self.acc.before_read('read_skill_kb_section', {}))

    def test_no_entries_needs_actual_read_and_keeps_column_contract(self):
        args = dict(start_row=0, columns=['内容'], rows=[], no_entries_reason='只有目录。')
        self.assertFalse(self.acc.append(args)['ok'])
        hit = self.hit('已交付原文。', 'one')
        self.read(hit)
        self.append(hit, hit['content'])
        self.read(hit); self.read(hit)
        result = self.acc.append(dict(args, start_row=1, columns=['其他']))
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'columns_mismatch')
        self.acc.returned('append_table_rows', result)
        self.assertIsNotNone(self.acc.before_read('read_skill_kb_section', {}))

    def test_reason_does_not_qualify_fabricated_row(self):
        hit = self.hit('只有目录。', 'one')
        self.read(hit); self.read(hit)
        result = self.acc.append(dict(start_row=0, columns=['内容'], no_entries_reason='只有目录。',
            rows=[dict(cells={'内容':'编造剂量9999mg'}, basis=[dict(source_ref=hit['source_ref'], quote='未交付9999mg')])]))
        self.assertTrue(result['ok'])
        self.assertEqual(self.acc.table['rows'][0]['status'], '需人工')
        self.assertEqual(self.acc.table['rows'][0]['basis'], [])
        self.assertTrue(self.acc.floor['needs_manual'])

    def test_schema_and_prompt_explain_explicit_empty_confirmation(self):
        function = SCHEMA['function']
        params = function['parameters']
        self.assertIn('no_entries_reason', function['description'])
        self.assertEqual(params['properties']['rows']['minItems'], 0)
        reason = params['properties']['no_entries_reason']
        self.assertEqual(reason['minLength'], 1)
        self.assertIn('一句话', reason['description'])
        self.assertIn('一句话', TABLE_BASIS_PROMPT)


class FloorMetadataExport(unittest.TestCase):
    def test_recent_floor_summary_exports_with_chinese_headers(self):
        record = dict(item_key='one', rows=[dict(row=2, fields={'剂量':'80mg'})])
        for judgement in ('合理', '不合理', '需人工'):
            with self.subTest(judgement=judgement):
                floor = audit_evidence_floor('总体结论：合理\n1. 结论：'+judgement+'，原剂量80mg。', records=record)
                self.assertIn('business_verdict', floor['findings'][0])
                child = dict(run_id='child', status='success', evidence_floor=floor)
                result = extract_child_result(record, floor['output'], child, DEFAULT_RESULT_FORMAT)
                data = projection()
                data['items'][0]['result'] = result
                data['items'][0]['status'] = result['verdict']
                for finding in result['findings']:
                    finding['用户附加列'] = '保留内容'
                before = deepcopy(data)
                raw = workbook_bytes(data)
                check_export(raw)  # Same validator as live acceptance, no execution.
                book = load_workbook(BytesIO(raw))
                self.addCleanup(book.close)
                headers = [c.value for c in book['结论明细'][1]]
                self.assertEqual(headers, ['对象序号', '检查项', '结论', '理由', '依据', '依据核对',
                                           '需人工原因', '被拒引用', '用户附加列'])
                self.assertEqual(book['逐对象']['F2'].value, result['verdict'])
                for row, finding in zip(book['结论明细'].iter_rows(min_row=2, values_only=True), result['findings']):
                    self.assertEqual(row[2], finding['verdict'])
                    self.assertEqual(row[3], finding['reason'])
                    self.assertEqual(row[-1], '保留内容')
                    if finding['verdict'] == '需人工':
                        self.assertTrue(row[6])
                self.assertEqual(data, before)  # Persisted floor metadata stays intact.


class EmptyBatchRuntimePG(unittest.TestCase):
    setUpClass = classmethod(runtime_fixture.DocumentOrganizePG.setUpClass.__func__)
    tearDownClass = classmethod(runtime_fixture.DocumentOrganizePG.tearDownClass.__func__)
    connection = runtime_fixture.DocumentOrganizePG.connection
    setUp = runtime_fixture.DocumentOrganizePG.setUp
    guide = runtime_fixture.DocumentOrganizePG.guide
    draft = runtime_fixture.DocumentOrganizePG.draft
    assets = runtime_fixture.DocumentOrganizePG.assets

    def test_rejected_empty_then_explicit_confirmation_resumes_and_exports_seven_rows(self):
        runtime = runtime_fixture.runtime
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid, did, version = self.draft(conn)
            texts = ['合成用药条目。'] + ['本节为目录说明。'] * 3
            run, _ = self.assets(conn, fid, did, version, texts=texts, page_start=1)
            observed = []
            stage = 0

            def model(messages, tools, **kwargs):
                nonlocal stage
                last = next((json.loads(m['content']) for m in reversed(messages) if m['role'] == 'tool'), {})
                observed.append(last)
                stage += 1
                call = runtime_fixture._tool_call
                empty = dict(start_row=7, columns=['内容'], rows=[])
                if stage == 1:
                    return dict(tool_calls=[call('read_skill_kb_section',
                        dict(document_name=runtime_fixture.TITLE, page_no=1, max_chars=len(texts[0])))])
                if stage == 2:
                    hit = last['results'][0]
                    return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=['内容'],
                        rows=[dict(cells={'内容':f'合成条目{i}'}, basis=[dict(source_ref=hit['source_ref'],
                            quote=hit['content'], page_no=1)]) for i in range(7)]))])
                if stage in (3, 4, 5, 8):
                    reads = [p for p in observed if p.get('continuation')]
                    return dict(tool_calls=[call('read_skill_kb_section',
                        dict(continuation=reads[-1]['continuation'], max_chars=len(texts[1])))])
                if stage == 6:
                    self.assertEqual(last['error'], 'table_submit_required')
                    return dict(tool_calls=[call('append_table_rows', empty)])
                if stage == 7:
                    self.assertFalse(last['ok'])
                    self.assertIn('no_entries_reason', str(last['issues']))
                    self.assertIn('续读已暂停', last['notice'])
                    return dict(tool_calls=[call('append_table_rows', dict(empty, no_entries_reason='本节仅为目录说明，无用药条目。'))])
                if stage == 9:
                    self.assertTrue(last['ok'])
                    self.assertEqual(last['results'][0]['page_no'], 4)
                    return dict(tool_calls=[call('append_table_rows', dict(empty, no_entries_reason='末节为目录说明，无用药条目。'))])
                self.assertEqual(stage, 10)
                self.assertTrue(last['read_batch_closed'])
                return dict(content='{"complete":true}')

            cfg = replace(self.settings, storage_root=Path(tmp), sandbox_staged_dir=Path(tmp))
            with patch.object(runtime, 'get_settings', return_value=cfg), \
                 patch.object(runtime, 'stage_input_files', return_value=Path(tmp)), \
                 patch.object(runtime, 'cleanup_staged_dir'), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt', return_value={'python':[], 'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools', side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir', return_value=Path(tmp)/'artifacts'):
                result = runtime.run_tool_runtime_agent(run_id=run, system_prompt=version['system_prompt'],
                    user_input='整理合成资料', bound_files=[], agent_policy={'max_steps':30}, version_meta=version,
                    run_tool_context=runtime_fixture.RunToolContext.from_run(run_id=run, user_id=self.user, is_admin=True),
                    host_conn=conn)
            self.assertEqual(result['status'], 'success', result)
            self.assertEqual(stage, 10)
            table = result['output_object']
            self.assertEqual(table['completion']['status'], 'complete')
            self.assertTrue(table['reading_progress'][0]['complete'])
            self.assertEqual([r['status'] for r in table['rows']], ['已核对依据'] * 7)
            raw = Path(result['artifacts'][0]['stored_path']).read_bytes()
            check_export(raw)
            book = load_workbook(BytesIO(raw))
            self.addCleanup(book.close)
            self.assertEqual(book['整理结果'].max_row, 8)
            self.assertEqual(book['整理状态']['B2'].value, 7)
            self.assertEqual(book['整理状态']['A2'].value, '已完成整理')
