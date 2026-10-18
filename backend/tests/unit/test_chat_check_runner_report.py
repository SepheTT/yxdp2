"""A check_runner/v1 report from a pinned run never becomes raw-JSON chat text.

Synthetic report only; no model transport, database or browser.
"""
from tests.support import test_env  # noqa: F401
import asyncio
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from app.api.v1 import chat
from app.services.check_runner.report import chat_text


def _report(*, cells=None, technical_incomplete=False, verdict='合理'):
    cells = cells if cells is not None else [
        dict(check_id='c1', target_id='u1', code='no_concern', code_label='未见可疑', gap_label='',
             target_label='合成条目甲', explanation='合成理由一', unit_ids=['u1'], basis_ids=['b1'], pair_ids=[]),
        dict(check_id='c2', target_id='u1', code='not_applicable', code_label='不适用', gap_label='',
             target_label='合成条目甲', explanation='合成理由二', unit_ids=['u1'], basis_ids=[], pair_ids=[]),
    ]
    return dict(
        schema_version='check_runner/v1', kind='object',
        binding=dict(run_id='synthetic-run', skill_version_id='v1',
                     table_ref=dict(item_key='h', file_id='input:h', file_hash='h', sheet='输入文字', row_indices=[1]),
                     input_hash='x'),
        group=dict(group_id='g1', label='组1'),
        units=[dict(unit_id='u1', text='合成条目甲', source=dict(file_id='input:h', file_hash='h', sheet='输入文字', row=1),
                    scope_ids=['s1'], reason_label='纳入', reason='在范围内', status='decided')],
        checks=[dict(check_id='c1', label='检查一', scope_id='s1'), dict(check_id='c2', label='检查二', scope_id='s1')],
        cells=cells, pairs=[], basis=[], basis_gap_details=[],
        completion=dict(total=len(cells), technical_incomplete=technical_incomplete), verdict=verdict,
    )


class ChatTextTests(unittest.TestCase):
    def test_reads_verdict_counts_and_each_conclusion_with_reason(self):
        # Default display policy: normal and not-applicable cells are counted, not listed.
        text = chat_text(_report())
        self.assertEqual(text.splitlines(), ['检查结论：合理', '其余 2 项未见问题'])
        # Opting in to list normal items reads each one with its reason; not-applicable stays counted.
        value = _report()
        value['display'] = {'shown': ['issue', 'manual_required', 'not_checked', 'no_concern'],
                            'counts': ['not_applicable', 'out_of_scope']}
        text = chat_text(value)
        self.assertEqual(text.splitlines()[0], '检查结论：合理（共 1 项：未见可疑 1 项）')
        self.assertIn('其余 1 项未见问题', text)
        self.assertIn('- 检查一：未见可疑。合成理由一', text)
        self.assertNotIn('合成理由二', text)
        for shown in (text, chat_text(_report())):
            self.assertNotIn('schema_version', shown)
            self.assertNotIn('{', shown)

    def test_names_targets_only_when_a_report_has_several(self):
        cells = [
            dict(check_id='c1', target_id='u1', code='issue', code_label='问题提示', gap_label='',
                 target_label='合成条目甲', explanation='理由甲', unit_ids=['u1'], basis_ids=[], pair_ids=[]),
            dict(check_id='c1', target_id='u2', code='not_checked', code_label='未检查', gap_label='调用失败',
                 target_label='合成条目乙' * 10, explanation='', unit_ids=[], basis_ids=[], pair_ids=[]),
        ]
        text = chat_text(_report(cells=cells, technical_incomplete=True, verdict='不合理'))
        self.assertIn('部分检查未完成，请核对核查清单。', text)
        self.assertIn('- 检查一（合成条目甲）：问题提示。理由甲', text)
        self.assertIn('…）：未检查（调用失败）。', text)

    def test_long_reports_stay_within_the_message_limit(self):
        cells = [dict(check_id='c1', target_id='u1', code='issue', code_label='问题提示', gap_label='',
                      target_label='甲', explanation='长' * 500, unit_ids=[], basis_ids=[], pair_ids=[])] * 10
        text = chat_text(_report(cells=cells))
        self.assertEqual(len(text), 2000)
        self.assertTrue(text.endswith('…'))


class PinnedSummaryTests(unittest.TestCase):
    def test_check_report_uses_reading_text_and_other_outputs_are_unchanged(self):
        report = _report()
        self.assertEqual(chat._pinned_skill_summary_text({'output': json.dumps(report), 'output_object': report}),
                         chat_text(report))
        self.assertEqual(chat._pinned_skill_summary_text({'output': '合成纯文字', 'output_object': {'schema_version': 'other/v1'}}),
                         '合成纯文字')
        self.assertEqual(chat._pinned_skill_summary_text({'output': 'x' * 3000}), 'x' * 2000)
        self.assertEqual(chat._pinned_skill_summary_text({}), '技能执行完成。')

    def test_pinned_turn_persists_and_streams_the_reading_text_not_json(self):
        report = _report()
        version = {'skill_version_id': 'published-v1', 'runtime_mode': 'default', 'is_published': True,
                   'launch_contract_json': json.dumps({'mode': 'chat', 'result_surface': 'chat_session', 'requires_upload': False})}
        target = {'skill': {'skill_id': 'ordinary', 'skill_name': '合成检查能力'}, 'version': version, 'can_run': True}
        run_result = {'run_id': 'synthetic-run', 'output': json.dumps(report, ensure_ascii=False), 'output_object': report,
                      'artifacts': [{'name': '检查结果.xlsx', 'path': '检查结果.xlsx', 'size_bytes': 10}]}

        async def consume():
            return [event async for event in chat._handle_pinned_skill_turn(
                session_id='s', session={'pinned_skill_id': 'ordinary'}, user_message='合成请求',
                execution_request='合成请求', pinned_inputs=None, user_id='u', is_admin=True,
                requested_skill_id='ordinary', requested_skill_version_id='published-v1')]

        with patch.object(chat, 'get_conn', side_effect=lambda: nullcontext(MagicMock())), \
                patch.object(chat, 'fetch_all', return_value=[]), \
                patch.object(chat, 'fetch_one', return_value={'max_seq': 1}), \
                patch.object(chat, 'append_message') as append, \
                patch.object(chat, 'append_tool_result_if_absent') as tool_result, \
                patch.object(chat, 'update_session'), \
                patch.object(chat, 'list_general_run_events', return_value=[]), \
                patch('app.services.skill_run_service.resolve_public_run_target', return_value=target), \
                patch('app.services.chat_content_work_context_service.build_content_work_context',
                      return_value={'original_request': '合成请求'}), \
                patch('app.services.general_run_lifecycle_service.run_heartbeat_sync', side_effect=lambda _: nullcontext()), \
                patch('app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session', return_value=[]), \
                patch('app.services.general_task_service.run_skill_sync', return_value=run_result):
            events = asyncio.run(consume())

        texts = [call.args[3] for call in append.call_args_list if call.args[2] == 'assistant' and call.args[3]]
        self.assertEqual(texts, [chat_text(report)])
        stream_text = ''.join(json.loads(line[2:]) for e in events for line in e.splitlines() if line.startswith('0:'))
        self.assertEqual(stream_text, chat_text(report))
        # The structured report and the workbook still travel in the tool result.
        persisted = json.loads(tool_result.call_args.kwargs['tool_result_json'])
        self.assertEqual(persisted['output_object'], report)
        self.assertEqual(persisted['artifacts'][0]['name'], '检查结果.xlsx')


class RecoveredResultTests(unittest.TestCase):
    def test_recovered_pinned_result_keeps_the_saved_report_object(self):
        report = _report()
        payload = json.loads(chat._build_recovered_pinned_skill_tool_result('合成检查能力', {
            'run_id': 'synthetic-run', 'status': 'success', 'output': json.dumps(report),
            'output_object_json': json.dumps(report), 'output_artifacts_json': None, 'warnings_json': None,
        }))
        self.assertEqual(payload['output_object'], report)
        broken = json.loads(chat._build_recovered_pinned_skill_tool_result('合成检查能力', {
            'run_id': 'r', 'status': 'success', 'output': '合成', 'output_object_json': '{broken'}))
        self.assertNotIn('output_object', broken)


class ChatDomTests(unittest.TestCase):
    def test_chat_renders_the_report_instead_of_raw_json(self):
        root = Path(__file__).resolve().parents[3]
        node = shutil.which('node')
        self.assertTrue(node, 'Node is required; this acceptance cannot skip')
        result = subprocess.run(
            [node, 'node_modules/tsx/dist/cli.mjs', 'src/components/chat/ChatView.check-runner.dom.test.tsx'],
            cwd=root / 'frontend', env={**os.environ, 'NODE_OPTIONS': ''},
            capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
