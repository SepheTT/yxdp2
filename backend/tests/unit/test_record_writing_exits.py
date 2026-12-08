"""Exercise real terminal writers over a checked synthetic writing result.

Only source execution and database I/O are replaced. Projection, submission,
SQL construction, saved GET/view and the existing Word renderer remain real.
"""
from tests.support import test_env  # noqa: F401

from contextlib import ExitStack, nullcontext
from copy import deepcopy
from html import escape
import json
import os
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services import author_result_service as author
from app.services import general_task_service as tasks
from app.services import skill_result_view_service as views
from app.services import skill_run_service as streams
from app.services.common_result_exit_service import seal_submission, submit_result
from app.services.material_blocks.record_writing import render_author
from app.services.runtime_limit_visibility import safe_for_saved_run
from tests.unit.test_record_writing_projection import claim, partial as partial_prose, proof_report, report, set_text, version


RUN_ID = 'synthetic-writing-run'
INPUT = '按已确认章节整理正文'


def writing_version():
    return dict(version(), skill_id='synthetic-skill', skill_version_id='synthetic-version',
        runtime_mode='deep_agent', runtime_status='ready')


def writing_result(state, *, object_override=None):
    obj = deepcopy(object_override) if object_override is not None else report(manual=True)
    if state != 'success':
        obj['record_writing'].update(status='partial', completed=False)
        obj['record_writing']['reading'].update(source_read_complete=False, processed_chars=80,
            pending_assessment=[dict(unit_id='synthetic-unit', start=80, end=100)])
        if object_override is None:
            partial_prose(obj, index=2)
    result = submit_result(dict(status=state, output='', output_object=obj,
        patient_record_report_active=True, record_writing_active=True, evidence_floor_active=True,
        error=None if state == 'success' else 'synthetic-incomplete', artifacts=[], warnings=[],
        trace=dict(steps=[], evidence_floor=dict(schema_version='evidence_floor/v1', findings=[], needs_manual=True))),
        run_id=RUN_ID, version=writing_version(), original_input=INPUT)
    # This is the real runtime boundary: final floor first, deterministic body
    # and notes second, seal last. Terminal wrappers must preserve this body.
    arranged = author.project_record_writing(writing_version(), result['output_object'])
    result['author_result'] = arranged
    result['output'] = render_author(arranged)
    return seal_submission(result, run_id=RUN_ID, version=writing_version(), original_input=INPUT)


class SavedRow:
    """Small SQL boundary: bind every SET placeholder to its real destination.

    Checking parameter arity catches the optional report-column mistakes that a
    mocked UPDATE return alone cannot catch. No SQL or result writer is mocked.
    """
    def __init__(self, test, *, cancel=False):
        self.test = test
        self.conn = MagicMock()
        self.updates = []
        self.row = dict(run_id=RUN_ID, skill_id='synthetic-skill', skill_version_id='synthetic-version',
            user_id='synthetic-owner', status='queued', cancel_requested_at='requested' if cancel else None,
            parent_run_id=None, run_purpose='studio_eval', runtime_mode='deep_agent', runtime_origin='internal',
            created_at='2026-11-17T00:00:00+00:00', started_at='2026-11-17T00:00:00+00:00', ended_at=None,
            options_json='{}', inputs_json=json.dumps(dict(input_text=INPUT)),
            skill_version_snapshot_json=json.dumps(tasks.build_skill_version_snapshot(writing_version())), file_role_context_snapshot='{}',
            caller_is_admin=1, skill_status='published', skill_archived_at=None)

    def write(self, sql, params=()):
        sql = ' '.join(sql.split())
        self.test.assertEqual(sql.count('%s'), len(params), (sql, params))
        self.test.assertTrue(sql.startswith('UPDATE general_runs'), sql)
        assignments = re.split(r',\s*(?=[a-z_]+\s*=)', sql.split(' SET ', 1)[1].split(' WHERE ', 1)[0])
        index = 0
        changes = {}
        for assignment in assignments:
            column, expression = assignment.split('=', 1)
            count = expression.count('%s')
            if count:
                changes[column.strip()] = params[index]
            elif match := re.fullmatch(r"\s*'([^']*)'\s*", expression):
                changes[column.strip()] = match[1]
            index += count
        self.test.assertEqual(params[-1], RUN_ID)
        self.row.update(changes)
        if 'author_result_json' in changes:
            self.updates.append((sql, tuple(params), deepcopy(changes)))
        return dict(run_id=RUN_ID)

    def fetch(self, conn, sql, params=()):
        compact = ' '.join(sql.split())
        if compact.startswith('UPDATE general_runs'):
            return self.write(sql, params)
        if 'FROM skills WHERE skill_id' in compact:
            return dict(status='published', archived_at=None)
        if 'FROM general_runs' in compact or 'FROM skill_runs_view' in compact:
            return deepcopy(self.row)
        self.test.fail('unexpected SQL: ' + compact)

    def execute(self, conn, sql, params=()):
        return self.write(sql, params)


class RecordWritingExitTests(unittest.TestCase):
    def patches(self, saved):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(tasks, 'get_conn', return_value=nullcontext(saved.conn)))
        stack.enter_context(patch.object(tasks, 'fetch_one', side_effect=saved.fetch))
        stack.enter_context(patch.object(tasks, 'execute', side_effect=saved.execute))
        stack.enter_context(patch.object(tasks, 'run_heartbeat_sync', return_value=nullcontext()))
        stack.enter_context(patch.object(tasks, 'append_general_run_event'))
        stack.enter_context(patch.object(tasks, '_enrich_version_with_skill_metadata', side_effect=lambda c, v, **kw: v))
        stack.enter_context(patch('app.services.batch_report_service.ensure_batch_report'))
        stack.enter_context(patch('app.services.record_per_object_fanout.finish_terminal_run'))
        stack.enter_context(patch('app.services.knowledge_source_projection_service._receipt_seal_secret', return_value=b'offline-writing-secret'))
        stack.enter_context(patch('app.services.general_run_cancel_service.intent_requested', return_value=bool(saved.row['cancel_requested_at'])))
        stack.enter_context(patch('app.services.packet_result_recovery_service.schedule_terminal_packet_recovery'))
        no_model = stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('organizer model called')))
        return stack, no_model

    def assert_saved(self, saved, expected_state, *, expected_first_text='活动仍处于筹备阶段，开放时间待确认。'):
        self.assertEqual(len(saved.updates), 1, saved.updates)
        self.assertEqual(saved.row['status'], expected_state)
        self.assertTrue(saved.row['author_result_json'])
        arranged = json.loads(saved.row['author_result_json'])
        obj = json.loads(saved.row['output_object_json'])
        snapshot = json.loads(saved.row['skill_version_snapshot_json'])
        self.assertEqual(snapshot['author_shape'], arranged['shape'])
        self.assertNotIn('output_schema', snapshot)
        self.assertNotIn('output_schema_json', snapshot)
        self.assertEqual(arranged['record_writing'], obj['record_writing'])
        self.assertEqual(arranged['sections'], author.project_record_writing(writing_version(), obj)['sections'])
        text = '\n\n'.join([*(s['title'] + '\n' + arranged['sections'][s['key']]
            for s in arranged['shape']['sections']), *arranged['notes']])
        self.assertEqual(saved.row['output'], text)
        self.assertIn(expected_first_text, text)
        self.assertNotIn(obj['facts'][0]['assertion'], text)
        # The ordinary detail and result-view owners consume the persisted row.
        with patch.object(tasks, 'list_general_run_events', return_value=[]):
            detail = tasks.get_general_task(saved.conn, RUN_ID, include_studio=True)
        with patch.object(views, 'fetch_one', side_effect=saved.fetch), \
                patch.object(views, 'run_edits', return_value=[]), \
                patch('app.services.object_access_policy.check_object_read_access', return_value=None):
            view = views.run_view(saved.conn, RUN_ID, user_id='synthetic-owner', role='admin')
        self.assertEqual(detail['output'], saved.row['output'])
        self.assertEqual(detail['output_object'], obj)
        self.assertEqual(view['refs'], arranged['refs'])
        self.assertEqual(view['notes'], arranged['notes'])
        self.assertEqual({s['key']: s['text'] for s in view['sections']}, arranged['sections'])
        # Live completion includes persisted cancel intent (#1450); the sealed
        # author snapshot keeps the completion known when its body was arranged.
        self.assertEqual(view['result_completion'], safe_for_saved_run(deepcopy(saved.row)))
        if not saved.row.get('cancel_requested_at'):
            self.assertEqual(view['result_completion'], arranged['result_completion'])
        self.assertFalse(view['result_completion']['can_claim_clear'])
        self.assertEqual(view['record_writing']['judgements'],
            dict(total=None, automatic=None, manual=None, automatic_rate=None))
        self.assertTrue(all(not section['unverified'] for section in view['sections']))
        self.assertEqual(view['result_completion']['state'], 'complete' if expected_state == 'success' else 'incomplete')
        return view

    def test_sync_success_failure_and_cancel_keep_the_same_checked_author_body(self):
        for state in ('success', 'failed', 'cancelled'):
            with self.subTest(state=state):
                saved = SavedRow(self)
                stack, no_model = self.patches(saved)
                stack.enter_context(patch.object(tasks, '_ensure_skill_runs_create_accept'))
                stack.enter_context(patch.object(tasks, '_validate_launch_contract_runtime_files'))
                stack.enter_context(patch.object(tasks, 'resolve_runtime_policy', return_value=dict(can_run=True)))
                stack.enter_context(patch('app.services.encounter_skill_run_launch.load_frozen_child',
                    return_value=(deepcopy(saved.row), writing_version())))
                stack.enter_context(patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='admin')))
                execute = stack.enter_context(patch.object(tasks, '_execute_deep_agent', return_value=writing_result(state)))
                call = lambda: tasks.run_skill_sync(saved.conn, skill_id='synthetic-skill', version=writing_version(),
                    input_text=INPUT, lifecycle_enforcement='allow_non_active', run_purpose='studio_eval',
                    frozen_encounter_run_id=RUN_ID)
                if state == 'failed':
                    with self.assertRaises(tasks._RecordedRunError):
                        call()
                else:
                    self.assertEqual(call()['status'], state)
                self.assert_saved(saved, state)
                execute.assert_called_once()
                no_model.assert_not_called()
                stack.close()

    def test_worker_success_failure_and_cancel_keep_author_json_in_terminal_sql(self):
        for state in ('success', 'failed', 'cancelled'):
            with self.subTest(state=state):
                saved = SavedRow(self)
                stack, no_model = self.patches(saved)
                execute = stack.enter_context(patch.object(tasks, '_execute_deep_agent', return_value=writing_result(state)))
                tasks._run_task(RUN_ID, dict(input_text=INPUT), writing_version())
                self.assert_saved(saved, state)
                execute.assert_called_once()
                no_model.assert_not_called()
                stack.close()

    def stream(self, state, *, cancel_intent=False, object_override=None,
               expected_first_text='活动仍处于筹备阶段，开放时间待确认。'):
        saved = SavedRow(self, cancel=cancel_intent)
        saved.row['status'] = 'running'
        stack, no_model = self.patches(saved)
        stack.enter_context(patch.object(streams, 'fetch_one', side_effect=saved.fetch))
        stack.enter_context(patch.object(streams, 'execute', side_effect=saved.execute))
        stack.enter_context(patch('app.services.material_blocks.transaction.bounded_lock_wait', return_value=nullcontext()))
        stack.enter_context(patch('app.services.general_run_event_service.append_general_run_event'))
        execute = MagicMock(return_value=writing_result(state, object_override=object_override))
        result = streams._finish_streamed_execution(RUN_ID, writing_version(), 'deep_agent', execute, conn=saved.conn)
        expected = 'cancelled' if cancel_intent else state
        self.assert_saved(saved, expected, expected_first_text=expected_first_text)
        self.assertEqual(result['status'], expected)
        execute.assert_called_once_with()
        no_model.assert_not_called()
        stack.close()
        return saved

    def test_stream_preview_success_failure_and_cancel_persist_author_json(self):
        for state in ('success', 'failed', 'cancelled'):
            with self.subTest(state=state):
                self.stream(state)

    def test_stream_cancel_intent_preserves_sealed_partial_writing_body(self):
        saved = self.stream('cancelled', cancel_intent=True)
        completion = safe_for_saved_run(deepcopy(saved.row))
        self.assertIn('本次检查已停止', completion['stop_reasons'])
        self.assertTrue(any(item['label'] == '本次写作' and item['reason'] == '本次检查已停止'
            for item in completion['pending']))

    def test_stream_cancel_intent_does_not_adopt_a_tampered_writing_body(self):
        saved = SavedRow(self, cancel=True)
        saved.row['status'] = 'running'
        stack, no_model = self.patches(saved)
        stack.enter_context(patch.object(streams, 'fetch_one', side_effect=saved.fetch))
        stack.enter_context(patch.object(streams, 'execute', side_effect=saved.execute))
        stack.enter_context(patch('app.services.material_blocks.transaction.bounded_lock_wait', return_value=nullcontext()))
        stack.enter_context(patch('app.services.general_run_event_service.append_general_run_event'))
        forged = writing_result('cancelled')
        forged['output'] += '伪造的未封存正文'
        result = streams._finish_streamed_execution(RUN_ID, writing_version(), 'deep_agent',
            lambda: forged, conn=saved.conn)
        self.assertEqual(result['status'], 'cancelled')
        self.assertIsNone(result['output_object'])
        self.assertEqual(saved.row['output'], '')
        self.assertIsNone(saved.row['author_result_json'])
        no_model.assert_not_called()
        stack.close()

    def saved_view(self, saved):
        with patch.object(views, 'fetch_one', side_effect=saved.fetch), \
                patch.object(views, 'run_edits', return_value=[]), \
                patch('app.services.object_access_policy.check_object_read_access', return_value=None):
            return views.run_view(saved.conn, RUN_ID, user_id='synthetic-owner', role='admin')

    def word_html(self, view, *, expected_fragments):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        self.assertTrue((deps / '.bin/tsx').exists(), 'set FRONTEND_TEST_NODE_MODULES to the existing frontend dependencies')
        source = "const fs=require('fs'); const {sectionsWordHtml}=require('./src/components/result-view/AuthorResult.tsx'); process.stdout.write(sectionsWordHtml(JSON.parse(fs.readFileSync(0,'utf8'))));"
        rendered = subprocess.run([str(deps / '.bin/tsx'), '-e', source], cwd=frontend,
            env=dict(os.environ, NODE_PATH=str(deps)), input=json.dumps(view, ensure_ascii=False),
            capture_output=True, text=True, timeout=30)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        for section in view['sections']:
            self.assertIn('<h2>' + escape(section['title']) + '</h2>', rendered.stdout)
        for fragment in expected_fragments:
            self.assertIn(escape(fragment), rendered.stdout)
        for ref in view['refs'].values():
            if ref.get('quote'):
                self.assertIn(escape(ref['quote']), rendered.stdout)
        for note in view['notes']:
            # Word uses the shared attention wording while retaining the
            # original saved note in the exact same view contract.
            self.assertIn(escape(views.attention_text(note)), rendered.stdout)
        reasons = {}
        for section in view['sections']:
            for part in section.get('reader_parts', []):
                if part.get('reason'):
                    reasons.setdefault(part['reason'], {}).setdefault(section['title'], None)
        for reason, sections in reasons.items():
            line = f'<li>{escape(reason)}（{escape("、".join(sections))}）</li>'
            self.assertEqual(rendered.stdout.count(line), 1)
        return rendered.stdout

    def test_word_export_reads_the_saved_view_without_regenerating_text_or_sources(self):
        obj = report(manual=True)
        blocked = '硬拦后只能留审计的原句。[S3]\n'
        set_text(obj, 2, blocked)
        partial_prose(obj, index=2, blocked=True)
        saved = self.stream('failed', object_override=obj)
        rendered = self.word_html(self.saved_view(saved), expected_fragments=(
            '活动仍处于筹备阶段，开放时间待确认。', '票务款项尚未结算，建议先核对订单。'))
        self.assertIn('未完成', rendered)
        self.assertRegex(rendered, '票务款项尚未结算，建议先核对订单。[^\n]*（待核）</p>')
        self.assertIn('<li>订单日期尚未核实（票务安排）</li>', rendered)
        self.assertIn('标注的出处不在本次读取的病历内容里', rendered)
        self.assertIn('此句已隐去', rendered)
        self.assertNotIn('硬拦后只能留审计', rendered)
        self.assertIn(blocked, json.loads(saved.row['author_result_json'])['record_writing']['prose'])

    def test_s_proof_role_and_partial_gaps_survive_terminal_saved_view_and_word(self):
        for state in ('success', 'failed', 'cancelled'):
            with self.subTest(state=state):
                saved = self.stream(state, object_override=proof_report())
                arranged = json.loads(saved.row['author_result_json'])
                view = self.saved_view(saved)
                rendered = self.word_html(view, expected_fragments=(
                    '活动仍处于筹备阶段，开放时间待确认。', '票务款项尚未结算，建议先核对订单。',
                    '本次范围核查未见交接日期记载。'))
                self.assertIn('[S5]', arranged['record_writing']['prose'])
                self.assertNotIn('S5', arranged['record_writing']['sources'])
                self.assertEqual(arranged['sources']['handoff'], [])
                self.assertNotIn('零命中不代表事件未发生', rendered)
                self.assertEqual({ref['source_kind'] for ref in view['refs'].values()}, {'record', 'reference'})
                issued = {ref for section in view['sections'] for part in section.get('reader_parts', [])
                          for ref in part.get('source_ids', [])}
                self.assertEqual(issued, set(view['refs']))
                if state == 'success':
                    self.assertNotIn('[S5]', rendered)
                    self.assertIn('本次范围核查未见交接日期记载。', rendered)
                    self.assertEqual(view['result_completion']['state'], 'complete')
                else:
                    # The synthetic interrupted run no longer has full reading;
                    # an earlier checked proof cannot hide that loss of scope.
                    self.assertIn('未见交接日期记载', rendered)
                    self.assertIn('[S5]', rendered)
                    self.assertIn('本次范围核查未见交接日期记载。[S5]（待核）', rendered)
                    self.assertIn('<li>这句还没有核对完（场地交接）</li>', rendered)
                    self.assertEqual(view['result_completion']['state'], 'incomplete')

    def test_unknown_mixed_marker_cannot_gain_credit_from_saved_view_or_word(self):
        obj = report()
        text = '混写未知标记的句子不得授信。[S3][X1]\n'
        set_text(obj, 2, text)
        saved = self.stream('failed', object_override=obj)
        arranged = json.loads(saved.row['author_result_json'])
        view = self.saved_view(saved)
        rendered = self.word_html(view, expected_fragments=(
            '活动仍处于筹备阶段，开放时间待确认。', '票务款项尚未结算，建议先核对订单。',
            '混写未知标记的句子不得授信。'))
        self.assertIn(text, arranged['record_writing']['prose'])
        self.assertIn('混写未知标记的句子', rendered)
        # An unrecognised marker stays in the frozen prose only; the reader sees the sentence and its mark.
        self.assertNotIn('[X1]', rendered)
        self.assertRegex(rendered, r'混写未知标记的句子不得授信。[^\n]*（待核）</p>')
        self.assertIn('<li>这句还没有核对完（场地交接）</li>', rendered)
        self.assertEqual(len(arranged['sources']['handoff']), 1)
        self.assertEqual(view['result_completion']['record_writing']['segments']['unreviewed'], 1)

    def test_uncredited_originals_and_own_refs_survive_terminal_saved_view_and_word(self):
        obj = report()
        texts = ['用药安排尚待确认。\n', '收费记录仍待核对。[Q1]\n', '检验结果尚待确认。[S999]\n']
        for index, text in enumerate(texts):
            set_text(obj, index, text)
            claim(obj, index).update(evidence_refs=['S999'] if index == 2 else [],
                missing_check_ids=[], review_receipt=None, status='unreviewed')
        before = deepcopy(obj['record_writing'])
        saved = self.stream('failed', object_override=obj, expected_first_text=texts[0].strip())
        arranged = json.loads(saved.row['author_result_json'])
        view = self.saved_view(saved)
        rendered = self.word_html(view, expected_fragments=(
            '用药安排尚待确认。', '收费记录仍待核对。', '检验结果尚待确认。'))
        self.assertEqual(arranged['record_writing']['prose'], before['prose'])
        self.assertEqual(arranged['record_writing']['prose_hash'], before['prose_hash'])
        self.assertEqual(arranged['record_writing']['segments'], before['segments'])
        for text, section in zip(texts, view['sections']):
            shown = re.sub(r"\[[^\]]*\]", "", text.strip())
            self.assertIn(shown, section['text'])
            self.assertIn(escape(shown) + '（待核）', rendered)
            self.assertIn('（待核：', section['text'])
            self.assertTrue(any(part.get('reason') for part in section['reader_parts']))
        self.assertEqual(rendered.count('（待核）'), 3)
        self.assertEqual(view['refs'], {})
        self.assertEqual(view['result_completion']['record_writing']['segments'],
            dict(verified=0, flagged=0, unreviewed=3, blocked=0))


if __name__ == '__main__':
    unittest.main()
