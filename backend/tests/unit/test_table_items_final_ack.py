"""No-tool item submissions use the ordinary validator and one bounded reminder."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from app.core.config import get_settings
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.check_items_contract import COLUMNS
from app.services.tool_runtime.run_tool_context import RunToolContext
from tests.unit.test_table_check_items import version, obj
from tests.unit import test_user_table_review as fixtures


class ItemsFinalAck(unittest.TestCase):
    setUpClass = classmethod(fixtures.GenericTablePG.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.GenericTablePG.tearDownClass.__func__)
    connection = fixtures.GenericTablePG.connection
    setUp = fixtures.GenericTablePG.setUp

    DOMAINS = ({'药品': '合成药甲', '用法': '口服'},
               {'收费项目': '合成服务甲', '数量': '1'},
               {'检验项目': '合成检验甲', '标本': '合成样本'})

    def exercise(self, fields, mode):
        frozen = obj('synthetic-object')
        frozen.update(row_indices=[2], rows=[dict(row=2, fields=fields)])
        child = uuid.uuid4().hex
        v = version(2)
        v.update(skill_id=self.sid, skill_version_id=self.sid)
        calls = []

        def model(messages, tools, **kwargs):
            from app.services.consistency_review_service import PROMPT
            if messages[0].get('content') == PROMPT:
                return dict(content='{"items":[]}')
            calls.append(deepcopy(messages))
            packet = next(json.loads(m['content']) for m in messages if 'table_originals' in m.get('content', ''))
            original = packet['table_originals'][0]
            rows = [dict(cells=dict(object_id=frozen['item_key'], check_id=f'c{i}',
                conclusion_code='no_concern', conclusion='未见可疑', reason='【未见可疑】按检查要求核对原文', recommendation=''),
                basis=[dict(source_ref=original['source']['source_ref'], quote=original['text'])]) for i in range(2)]
            if mode == 'invalid_basis':
                rows[0]['basis'][0]['quote'] = '未交付的伪造内容'
            if mode == 'ack':
                return dict(content='{"complete":true}')
            if mode == 'repeated_text' or (mode == 'reminder' and len(calls) == 1):
                return dict(content='检查已经完成。')
            if mode == 'partial' and len(calls) == 1:
                return dict(content=json.dumps(dict(rows=rows[:1]), ensure_ascii=False))
            if mode in ('direct', 'invalid_basis'):
                return dict(content=json.dumps(dict(rows=rows), ensure_ascii=False)) if len(calls) == 1 else dict(content='{"complete":true}')
            if mode == 'malformed':
                return dict(content='{"rows":"not an array"}')
            selected = rows[1:] if mode == 'partial' else rows
            return dict(tool_calls=[dict(id=f'append-{len(calls)}', type='function', function=dict(
                name='append_table_rows', arguments=json.dumps(dict(start_row=1 if mode == 'partial' else 0,
                    columns=COLUMNS, rows=selected), ensure_ascii=False)))])

        with self.connection() as conn, TemporaryDirectory() as tmp:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,inputs_json,created_at)
                VALUES(%s,%s,%s,%s,'synthetic','running','{}','test')""", (child,self.sid,self.sid,self.user))
            conn.commit()
            cfg = replace(get_settings(), storage_root=Path(tmp), sandbox_staged_dir=Path(tmp))
            with patch.object(runtime, 'get_settings', return_value=cfg), \
                 patch.object(runtime, 'stage_input_files', return_value=Path(tmp)), \
                 patch.object(runtime, 'cleanup_staged_dir'), \
                 patch('app.services.check_items_contract.table_host_input', return_value=frozen), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session', side_effect=AssertionError('no sandbox')), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt', return_value={'python': [], 'npm': []}), \
                 patch('app.services.general_task_service._call_llm_with_tools', side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir', return_value=Path(tmp)/'artifacts'):
                result = runtime.run_tool_runtime_agent(run_id=child,system_prompt='逐项核对合成输入',user_input=json.dumps(fields,ensure_ascii=False),
                    bound_files=[],agent_policy=dict(allow_code_execution=False,max_steps=4),version_meta=v,host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=child,user_id=self.user,is_admin=False))
        self.assertEqual(result['status'], 'success')
        self.assertNotIn('table_execution_interrupted', [s.get('tool') for s in result['trace']['steps']])
        return result['output_object'], calls, result['trace']['steps']

    def test_direct_rows_are_saved_through_existing_validation(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                report, calls, steps = self.exercise(fields, 'direct')
                self.assertEqual(report['completion']['resolved_pairs'], 2)
                self.assertEqual(report['completion']['host_missing_pairs'], 0)
                self.assertIsNone(report['completion']['stop_reason'])
                self.assertEqual(len(calls), 1)
                self.assertTrue(any(s.get('tool')=='table_items_direct_submission' for s in steps))

    def test_text_reminder_then_tool_submission(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                report, calls, steps = self.exercise(fields, 'reminder')
                self.assertEqual(report['completion']['resolved_pairs'], 2)
                self.assertEqual(len(calls), 2)
                reminder = next(m['content'] for m in calls[1] if '[宿主逐项提交提醒]' in m.get('content',''))
                for value in ('synthetic-object', 'c0', 'c1', 'append_table_rows', '{"complete":true}'):
                    self.assertIn(value, reminder)
                self.assertEqual(sum(s.get('tool')=='table_items_final_reminder' for s in steps), 1)

    def test_exact_ack_keeps_existing_missing_item_behavior(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                report, calls, steps = self.exercise(fields, 'ack')
                self.assertEqual(len(calls), 1)
                self.assertEqual(report['completion']['host_missing_pairs'], 2)
                self.assertIsNone(report['completion']['stop_reason'])
                self.assertFalse(any(s.get('tool')=='table_items_final_reminder' for s in steps))

    def test_reminder_is_given_only_once(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                report, calls, steps = self.exercise(fields, 'repeated_text')
                self.assertEqual(len(calls), 2)
                self.assertEqual(report['completion']['stop_reason'], 'invalid_final_ack')
                self.assertEqual(report['completion']['host_missing_pairs'], 2)
                self.assertEqual(sum(s.get('tool')=='table_items_final_reminder' for s in steps), 1)

    def test_partial_direct_rows_remind_only_unsaved_pair(self):
        report, calls, steps = self.exercise(self.DOMAINS[1], 'partial')
        self.assertEqual(report['completion']['resolved_pairs'], 2)
        reminder = next(m['content'] for m in calls[1] if '[宿主逐项提交提醒]' in m.get('content',''))
        self.assertIn('c1', reminder)
        missing = next(s['missing_pairs'] for s in steps if s.get('tool')=='table_items_final_reminder')
        self.assertEqual(missing, [dict(object_id='synthetic-object', check_id='c1')])

    def test_invalid_original_basis_stays_unverified(self):
        report, _, _ = self.exercise(self.DOMAINS[2], 'invalid_basis')
        self.assertEqual(report['items'][0]['conclusion_code'], 'manual_required')
        self.assertIn('citation_rejected', report['items'][0]['gap_reasons'])
        self.assertEqual(report['items'][1]['conclusion_code'], 'no_concern')

    def test_invalid_rows_do_not_bypass_append_schema(self):
        report, calls, steps = self.exercise(self.DOMAINS[0], 'malformed')
        self.assertEqual(report['completion']['model_submitted_pairs'], 0)
        self.assertEqual(report['completion']['host_missing_pairs'], 2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sum(s.get('tool')=='table_items_final_reminder' for s in steps), 1)
