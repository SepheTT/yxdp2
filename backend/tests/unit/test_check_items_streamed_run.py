"""Saved preview and non-streamed entry regression with PG and a synthetic model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import re
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services.check_items_contract import COLUMNS, MARKER
from app.services.common_result_exit_service import verify_submission
from app.services.consistency_review_service import PROMPT as REVIEW_PROMPT
from app.services.material_blocks.supplements import public_projection
from app.services.tool_runtime.registry import ToolDispatchResult
from tests.unit import test_s3_record_trial_json as fixtures
from tests.unit.test_check_items_contract import version as item_version

ARRANGE_PROMPT = '你在把本次已经完成的检查或处理记录'


class CheckItemsEntriesPG(unittest.TestCase):
    shape = None
    setUpClass = classmethod(fixtures.SavedRecordTrialJSON.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.SavedRecordTrialJSON.tearDownClass.__func__)
    connection = fixtures.SavedRecordTrialJSON.connection
    client = fixtures.SavedRecordTrialJSON.client
    upload = fixtures.SavedRecordTrialJSON.upload
    encounter = fixtures.SavedRecordTrialJSON.encounter
    readable = fixtures.SavedRecordTrialJSON.readable
    install_original = fixtures.SavedRecordTrialJSON.install_original
    preview = fixtures.SavedRecordTrialJSON.preview

    def setUp(self):
        fixtures.SavedRecordTrialJSON.setUp(self)
        self.content['skill_config']['record_reading_contract'] = MARKER
        self.content['output_schema'] = item_version(2)['output_schema']
        # Other suites borrow this setUp on their own classes, so the shape is read defensively.
        if shape := getattr(self, 'shape', None):
            self.content['output_schema'] = {**self.content['output_schema'], 'author_shape': shape}
        response = self.http.post(f'/api/v1/skills/{self.sid}/versions', json={
            **self.content, 'version_label': 'synthetic-items',
            'logic_notes': '离线合成检查；缺项需人工。'})
        self.assertEqual(response.status_code, 200, response.text)
        self.version_id = response.json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s", (self.version_id,))
            self.version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                        (self.version_id,)).fetchone()
        self.calls = []
        self.reviews = 0
        self.raw_result = None
        self.arranged = 0
        self.real_execute = tasks._execute_deep_agent

    def exercise(self, entry, outcome):
        real_build = runtime._build_tool_runtime_tool_set
        def build(**kwargs):
            tools = real_build(**kwargs)
            context = kwargs['run_ctx'].encounter_context
            tools.executors['patient_record_medication_list'] = lambda args: ToolDispatchResult(dict(
                ok=True, **{k: context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
                items=[dict(entry_id='o0', name='合成病历', source_role='order',
                            sources=[dict(page_no=1, unit_id='1:blocks:0')])],
                total=1, next_cursor=None, status='complete'))
            return tools
        def model(messages, tools, **kwargs):
            if str(messages[0].get('content')).startswith(ARRANGE_PROMPT):  # the author-shape arrangement after the run
                self.arranged += 1
                ids = re.findall(r'\b([PBRFS]\d+)', messages[1]['content'])
                return dict(content='', tool_calls=[dict(id='arrange', type='function', function=dict(
                    name='submit_result', arguments=json.dumps({'结论': '合理', '说明': '合成检查不适用',
                                                                '_sources': {'说明': ids[:1]}}, ensure_ascii=False)))])
            if messages[0].get('content') == REVIEW_PROMPT:  # the post-save consistency review, not a loop turn
                self.reviews += 1
                return dict(content='{"items":[]}', finish_reason='stop')
            self.calls.append(deepcopy(messages))
            results = [json.loads(m['content']) for m in messages if m.get('role') == 'tool']
            if not results:
                name, args = (('patient_record_read_original', dict(page_no=1)) if outcome.endswith('original')
                              else ('read_skill_kb_section', dict(source_kind='record', page_no=1)))
            elif len(results) == 1:
                source = results[0]['items'][0]
                name, args = 'append_table_rows', dict(start_row=0, columns=COLUMNS, rows=[dict(
                    cells=dict(object_id='o0', check_id=f'c{i}', conclusion_code='not_applicable',
                               conclusion='合成检查不适用',
                               reason=f'【不适用】对象原文“{source["text"]}”，本项范围外。' if outcome == 'reason_original' else '【不适用】合成对象在范围外',
                               recommendation=''),
                    basis=[] if outcome == 'reason_original' else
                          [dict(source_ref=source['source']['source_ref'], quote=source['text'])])
                    for i in range(1 if outcome == 'missing' else 2)])
            else:
                if outcome == 'fatal':
                    # Source identity failure is fatal, even after items were accepted.
                    from app.services.check_items_contract import ItemIdentityError
                    raise ItemIdentityError('synthetic_source_identity_failure')
                return dict(content='{"complete":true}', finish_reason='stop')
            return dict(content='', tool_calls=[dict(id=f'call{len(results)}', type='function',
                function=dict(name=name, arguments=json.dumps(args, ensure_ascii=False)))])
        def execute(*args, **kwargs):
            self.raw_result = self.real_execute(*args, **kwargs)
            if outcome == 'tamper':
                self.raw_result['trace']['result_submission']['seal'] = 'invalid'
            if outcome == 'failed_result':
                self.raw_result = dict(status='failed', error='synthetic_final_gate_failure',
                    error_stage='completion', trace=self.raw_result['trace'])
            return self.raw_result
        with patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build), \
             patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
             patch.object(tasks, '_execute_deep_agent', side_effect=execute):
            if entry == 'stream':
                response = self.preview(self.version_id)
                self.assertEqual(response.status_code, 200, response.text)
                run_id = response.headers['X-Run-Id']
                self.assertIn('"finishReason":"error"' if outcome in ('fatal', 'tamper', 'failed_result') else '"finishReason":"stop"',
                              response.text.replace(' ', ''))
            else:
                with self.connection() as conn:
                    with patch.object(tasks, 'resolve_runtime_policy', return_value={
                            'can_run': True, 'skill': self.skill, 'version': self.version}):
                        run_id = tasks.create_general_task(conn, dict(skill_id=self.sid,
                            general_input={'encounter': {'encounter_id': self.eid, 'version_id': self.vid}}),
                            user_id=self.owner, is_admin=True, skill_version_id=self.version_id)['run_id']
                    conn.execute("UPDATE general_runs SET run_purpose='studio_eval' WHERE run_id=%s", (run_id,))
                    conn.commit()
                    row = conn.execute('SELECT input_text,options_json FROM general_runs WHERE run_id=%s',
                                       (run_id,)).fetchone()
                payload = dict(input_text=row['input_text'], options=json.loads(row['options_json'] or '{}'))
                if entry == 'queue':
                    tasks._run_task(run_id, payload, self.version)
                else:
                    with self.connection() as conn:
                        if outcome in ('fatal', 'tamper', 'failed_result'):
                            with self.assertRaisesRegex(Exception, {
                                    'fatal': 'synthetic_source_identity_failure',
                                    'tamper': 'check_items_host_submission_required',
                                    'failed_result': 'synthetic_final_gate_failure'}[outcome]):
                                tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version,
                                    input_text=payload['input_text'], user_id=self.owner, is_admin=True,
                                    run_id_override=run_id, options_override=payload['options'],
                                    lifecycle_enforcement='allow_non_active', run_purpose='studio_eval')
                        else:
                            tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version,
                                input_text=payload['input_text'], user_id=self.owner, is_admin=True,
                                run_id_override=run_id, options_override=payload['options'],
                                lifecycle_enforcement='allow_non_active', run_purpose='studio_eval')
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.assertEqual(len(self.calls), 3)
        # The real chain hands the skill's rules to the review once every item is saved.
        self.assertEqual(self.reviews, 0 if outcome == 'missing' else 1)
        trace = json.loads(row['agent_trace_json'])
        self.assertTrue(trace['steps'])
        unified = json.loads(row['trace_json'])
        self.assertEqual(unified['agent_trace'], public_projection(trace))
        self.assertEqual(unified['runtime_mode'], 'deep_agent')
        self.assertEqual(unified.get('error_stage'), row['error_stage'])
        response = self.http.get(f'/api/v1/skill-editor/previews/{run_id}')
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertEqual(preview['status'], row['status'])
        self.assertEqual(preview['error_text'], row['error_text'])
        self.assertEqual(preview['trace']['steps'], trace['steps'])
        self.assertEqual(preview['output_object'], json.loads(row['output_object_json']) if row['output_object_json'] else None)
        if outcome in ('fatal', 'tamper', 'failed_result'):
            self.assertTrue(preview['technical_access'])
            self.assertEqual(preview['error_stage'], row['error_stage'])
            self.assertIn(row['error_text'], preview['answer_diagnostics'])
            self.assertEqual(preview['reader_error_text'], '运行遇到系统错误，请稍后重新运行。')
            with self.connection() as conn:
                saved = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            for key in ('error_text', 'error_stage', 'trace_json', 'agent_trace_json', 'output', 'output_object_json'):
                self.assertEqual(saved[key], row[key], key)
            self.assertEqual(row['status'], 'failed')
            self.assertEqual(row['error_stage'], {'fatal': 'source_identity', 'tamper': 'execution',
                                                'failed_result': 'completion'}[outcome])
            self.assertIn({'fatal': 'synthetic_source_identity_failure', 'tamper': 'check_items_host_submission_required',
                           'failed_result': 'synthetic_final_gate_failure'}[outcome], row['error_text'])
            self.assertIsNone(row['output_object_json'])
            self.assertIsNone(row['author_result_json'])
            self.assertEqual(self.arranged, 0)
            if outcome == 'fatal':
                self.assertEqual(len(trace['check_items_audit']['accepted_items']), 2)
                self.assertEqual(trace['source_identity_failure']['code'], 'synthetic_source_identity_failure')
            else:
                self.assertIn('check_items_snapshot', trace)
            self.assertTrue(verify_submission(dict(output=row['output'], trace=trace), run_id=run_id,
                version_id=self.version_id, original_input=json.loads(row['inputs_json']), check_input=True))
        else:
            self.assertEqual(row['status'], 'success', row['error_text'])
            report = json.loads(row['output_object_json'])
            self.assertEqual(report, self.raw_result['output_object'])
            completion = report['completion']
            self.assertEqual(completion['model_submitted_pairs'], 1 if outcome == 'missing' else 2)
            self.assertEqual(completion['host_missing_pairs'], 1 if outcome == 'missing' else 0)
            self.assertEqual(completion['status'], 'partial' if outcome == 'missing' else 'complete')
            self.assertEqual(report['items'][-1]['conclusion_code'], 'not_checked' if outcome == 'missing' else 'not_applicable')
            saved = dict(output=row['output'], output_object=report, trace=trace)
            self.assertTrue(verify_submission(saved, run_id=run_id, version_id=self.version_id,
                                             original_input=json.loads(row['inputs_json']), check_input=True))
            if not self.shape:
                self.assertIsNone(row['author_result_json'])
                self.assertEqual(self.arranged, 0)
                return
            arranged = json.loads(row['author_result_json'])
            self.assertEqual(self.arranged, 1)
            self.assertEqual(arranged['shape']['fields'][0]['label'], '说明')
            self.assertEqual(arranged['values'], {'why': '合成检查不适用'})
            if outcome == 'missing':
                self.assertEqual(arranged['state'], 'manual_required')
                self.assertIn('有方面没查成，不能下没有问题的结论', arranged['reasons'])
            else:
                self.assertEqual((arranged['state'], arranged['conclusion']), ('done', '合理'), arranged['reasons'])
                self.assertTrue(arranged['sources']['why'])

    def test_preview_stream_success(self): self.exercise('stream', 'success')
    def test_preview_stream_missing(self): self.exercise('stream', 'missing')
    def test_preview_stream_fatal_keeps_error_and_steps(self): self.exercise('stream', 'fatal')
    def test_queued_success(self): self.exercise('queue', 'success')
    def test_queued_missing(self): self.exercise('queue', 'missing')
    def test_queued_fatal_keeps_error_and_steps(self): self.exercise('queue', 'fatal')
    def test_sync_success(self): self.exercise('sync', 'success')
    def test_preview_stream_original_basis(self): self.exercise('stream', 'success_original')
    def test_queued_original_basis(self): self.exercise('queue', 'success_original')
    def test_sync_original_basis(self): self.exercise('sync', 'success_original')
    def test_preview_stream_reason_original(self): self.exercise('stream', 'reason_original')
    def test_queued_reason_original(self): self.exercise('queue', 'reason_original')
    def test_sync_reason_original(self): self.exercise('sync', 'reason_original')
    def test_sync_missing(self): self.exercise('sync', 'missing')
    def test_sync_fatal_keeps_error_and_steps(self): self.exercise('sync', 'fatal')
    def test_preview_stream_rejected_seal_keeps_steps(self): self.exercise('stream', 'tamper')
    def test_queued_rejected_seal_keeps_steps(self): self.exercise('queue', 'tamper')
    def test_sync_rejected_seal_keeps_steps(self): self.exercise('sync', 'tamper')
    def test_preview_stream_failed_result_keeps_error_and_steps(self): self.exercise('stream', 'failed_result')
    def test_queued_failed_result_keeps_error_and_steps(self): self.exercise('queue', 'failed_result')
    def test_sync_failed_result_keeps_error_and_steps(self): self.exercise('sync', 'failed_result')


class ShapedCheckItemsEntriesPG(CheckItemsEntriesPG):
    """The same three write sites with a confirmed author shape: arranged once, seal untouched."""
    shape = dict(kind='row', conclusion=dict(label='结论', options=['合理', '不合理']),
                 fields=[dict(key='why', label='说明', type='cited_text')], show='all')


for _name in [n for n in dir(CheckItemsEntriesPG) if n.startswith('test_')]:
    setattr(ShapedCheckItemsEntriesPG, _name, None)
for _entry, _outcome in (('stream', 'success'), ('queue', 'success'), ('sync', 'success'),
                         ('sync', 'missing'), ('queue', 'failed_result'), ('stream', 'tamper')):
    setattr(ShapedCheckItemsEntriesPG, f'test_shaped_{_entry}_{_outcome}',
            lambda self, e=_entry, o=_outcome: self.exercise(e, o))
