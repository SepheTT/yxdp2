"""Real main runtime -> stream/queued owners -> fresh PG and HTTP reads.

Only materials and model transport are synthetic. No final-result edits/seal
replacement are used by the end-to-end cases. Boundary cases are labelled apart.
"""
from tests.support import test_env  # noqa: F401

import copy
import json
import os
from pathlib import Path
import sys
import unittest
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.core import database
from app.schemas.auth import CurrentUser
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services import deep_agent_tool_runtime_service as runtime
from app.services.common_result_exit_service import RULE_CHANGE, submit_result, verify_submission
from app.services.general_run_cancel_service import intent_requested, request_intent
from tests.unit import test_skill_run_encounter_contract as fixture
from tests.unit.test_patient_record_material_blocks import declaration, plan
from tests.unit import test_record_skill_input as record_fixture


OBJECTS = ('用药', '收费', '检验')


def evidence(name, payload):
    """Optional local receipts; never persist seals, including API nesting."""
    target = os.environ.get('STREAM_CANCEL_EVIDENCE_DIR')
    if not target:
        return
    def public(value):
        if isinstance(value, dict):
            return {k: public(v) for k, v in value.items() if k not in ('seal', 'result_submission')}
        if isinstance(value, list):
            return [public(v) for v in value]
        return value
    root = Path(target)
    root.mkdir(parents=True, exist_ok=True)
    path = root / (name + '.json')
    path.write_text(json.dumps(public(payload), ensure_ascii=False, indent=2, default=str) + '\n')
    path.chmod(0o600)


class StreamCancelledRecordPG(unittest.TestCase):
    setUpClass = classmethod(fixture.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(fixture.EncounterInputPGContracts.tearDownClass.__func__)
    connection = fixture.EncounterInputPGContracts.connection
    client = fixture.EncounterInputPGContracts.client
    upload = fixture.EncounterInputPGContracts.upload
    encounter = fixture.EncounterInputPGContracts.encounter
    readable = fixture.EncounterInputPGContracts.readable
    raw = fixture.EncounterInputPGContracts.raw
    launch = fixture.EncounterInputPGContracts.launch

    def setUp(self):
        fixture.EncounterInputPGContracts.setUp(self)
        from app.core.config import get_settings
        self.stack.enter_context(patch.dict(os.environ, {'FEATURE_GENERAL_ENGINE': 'true'}))
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)
        self.version['skill_config_json'] = json.dumps(dict(record_reading_contract='skill_loop_v1',
            material_plan=plan([declaration('record.original_pages', {'pages': [1]})])))
        self.version['prompt_template'] = '核对合成原文；依据不足交人工。'
        self.stack.enter_context(patch.object(tasks, 'get_conn', self.connection))
        self.stack.enter_context(patch.object(streams, 'get_conn', self.connection))
        self.stack.enter_context(patch.object(database, 'get_conn', self.connection))
        self.calls = 0
        self.returned = {}
        with self.connection() as conn:
            record_fixture.RecordSkillInputPG.install_original(self, conn)

    @contextmanager
    def observe_runtime(self, run_id):
        """A Python return observer, never a replacement of the tested owner."""
        previous = sys.getprofile()
        def observe(frame, event, arg):
            if event == 'return' and frame.f_code is runtime.run_tool_runtime_agent.__code__ and isinstance(arg, dict):
                self.returned[run_id] = copy.deepcopy(arg)
                evidence('queued-runtime-' + self.label, dict(run_id=run_id,
                    skill_version_id=frame.f_locals['version_meta']['skill_version_id'],
                    original_seal_valid=verify_submission(arg, run_id=run_id,
                        version_id=frame.f_locals['version_meta']['skill_version_id']),
                    status=arg['status'], trace_cancelled=arg['trace'].get('cancelled'),
                    output=arg['output'], output_object=arg.get('output_object'),
                    transport_calls=self.calls))
            if previous is not None:
                previous(frame, event, arg)
        sys.setprofile(observe)
        try:
            yield
        finally:
            sys.setprofile(previous)

    def material(self, label):
        self.label = label
        self.quote = f'合成{label}原文：已记录一项，数值待核对。'
        with self.connection() as conn:
            conn.execute('UPDATE document_content_units SET full_text=%s WHERE parse_run_id='
                '(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)', (self.quote, self.vid))

    def http_reads(self, run_id):
        from app.api.v1.skill_runs import router
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            self.owner, 'member', 'synthetic', 'synthetic', 'standard')
        pids = []
        def fresh():
            with self.connection() as conn:
                pids.append(conn.info.backend_pid)
                yield conn
        app.dependency_overrides[get_db] = fresh
        with TestClient(app, raise_server_exceptions=False) as client:
            detail = client.get(f'/api/v1/skill-runs/{run_id}')
            view = client.get(f'/api/v1/skill-runs/{run_id}/result-view')
        self.assertEqual(detail.status_code, 200, detail.text[:500])
        self.assertEqual(view.status_code, 200, view.text[:500])
        self.assertEqual(len(set(pids)), 2, 'each request must own a new PG connection')
        return detail.json()['data'], view.json()['data'], pids

    def transport(self, run_id, *, cancel=True):
        """Read a real PG source, save a literal finding, then request durable stop."""
        state = dict(round=0)
        def call(messages, tools, **kwargs):
            self.calls += 1
            state['round'] += 1
            n = state['round']
            def tool(name, args):
                return dict(content='', tool_calls=[dict(id=f'synthetic-{n}', type='function',
                    function=dict(name=name, arguments=json.dumps(args, ensure_ascii=False)))])
            if n == 1:
                return tool('patient_record_read_original', dict(page_no=1))
            if n == 2:
                sources = [item['source'] for m in messages if m.get('role') == 'tool'
                    for item in json.loads(m['content']).get('items', []) if 'source' in item]
                self.assertTrue(sources, 'real original reader must deliver a source')
                state['source'] = sources[-1]
                if not cancel:
                    return dict(content=json.dumps(dict(encounter_ref=dict(encounter_id=self.eid, version_id=self.vid),
                        facts=[dict(fact_id='synthetic-normal', dimension='other',
                            record_refs=[dict(source_ref=state['source']['source_ref'])])],
                        issues=[], notes=[], ledger=[], gaps=[])))
                return tool('record_finding', dict(label=f'{self.label}已记录事实', status='supported',
                    source_ref=state['source']['source_ref'], quote=self.quote))
            if n == 3:
                returned = [json.loads(m['content']) for m in messages if m.get('role') == 'tool'
                    and json.loads(m['content']).get('tool') == 'record_finding']
                self.assertTrue(returned and returned[-1]['ok'], 'host must accept literal finding')
                with self.connection() as stop_conn:
                    self.assertIsNotNone(request_intent(stop_conn, run_id, reason='synthetic-stop'))
                return dict(content='')
            raise AssertionError('unexpected synthetic model transport after cancellation')
        return call

    def execute(self, conn, run_id, version):
        row = conn.execute('SELECT input_text,bound_files_snapshot_json,created_at FROM general_runs '
            'WHERE run_id=%s', (run_id,)).fetchone()
        result = tasks._execute_deep_agent(run_id, version, row['input_text'], row['bound_files_snapshot_json'],
            conn=conn, run_user_id=self.owner)
        # Observe only; pass the exact executor object to the outer owner.
        self.returned[run_id] = copy.deepcopy(result)
        self.assertEqual(result['status'], 'cancelled')
        self.assertIs(result['trace']['cancelled'], True)
        self.assertEqual(result['output_object']['material_coverage']['stop_reason'], 'cancelled')
        self.assertIs(result['output_object']['material_coverage']['interrupted'], True)
        self.assertTrue(verify_submission(result, run_id=run_id, version_id=version['skill_version_id']))
        self.assertTrue(intent_requested(conn, run_id))
        evidence('runtime-' + run_id, dict(run_id=run_id, attempt_key=row['created_at'],
            skill_version_id=version['skill_version_id'], host_pid=conn.info.backend_pid,
            original_seal_valid=True, intent=True, transport_calls=self.calls,
            status=result['status'], trace_cancelled=result['trace']['cancelled'],
            output=result['output'], output_object=result['output_object']))
        return result

    def assert_reopened(self, run_id, expected, entry):
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            events = conn.execute('SELECT event_type,status FROM general_run_events WHERE run_id=%s '
                'ORDER BY seq', (run_id,)).fetchall()
            db_pid = conn.info.backend_pid
        detail, view, api_pids = self.http_reads(run_id)
        evidence(entry + '-' + self.label, dict(run_id=run_id, row=dict(status=row['status'],
            output=row['output'], output_object=database.loads_json(row['output_object_json'], None),
            completion_state=row['completion_state'],
            completion_summary=database.loads_json(row['completion_summary_json'], None)),
            events=events, detail=detail, result_view=view, read_pids=[db_pid, *api_pids],
            transport_calls=self.calls))
        self.assertEqual(row['status'], 'cancelled')
        self.assertEqual(row['output'], expected['output'])
        saved = database.loads_json(row['output_object_json'], None)
        self.assertEqual(saved, expected['output_object'])
        self.assertTrue(saved['facts'])
        self.assertTrue(any(f.get('review_status') == 'needs_manual' for f in saved['facts']))
        self.assertTrue(all(f['record_evidence_status'] == 'verified' for f in saved['facts']))
        refs = [r for f in saved['facts'] for r in f['record_refs']]
        self.assertTrue(refs)
        self.assertTrue(all(r['page_no'] == 1 and r['excerpt'] == self.quote for r in refs))
        self.assertEqual(row['completion_state'], 'incomplete')
        summary = database.loads_json(row['completion_summary_json'], None)
        self.assertIsInstance(summary, dict)
        self.assertEqual(summary['state'], 'incomplete')
        self.assertIs(summary['can_claim_clear'], False)
        self.assertNotIn('completed', [e['event_type'] for e in events])
        self.assertNotIn('success', [e['status'] for e in events])
        self.assertEqual(detail['status'], 'cancelled')
        from app.services.author_result_edits import result_hash
        analysis = detail['analysis_result']
        self.assertIsNone(analysis['output'])
        self.assertNotIn('patient_record_report', analysis)
        self.assertEqual(detail['item_review_report_hash'], result_hash(saved))
        displayed = analysis['patient_record_report_view']
        self.assertEqual(displayed, analysis['output_object'])
        self.assertEqual([r['excerpt'] for f in displayed['facts'] for r in f['record_refs']],
                         [r['excerpt'] for r in refs])
        self.assertEqual(detail['result_completion']['state'], 'incomplete')
        self.assertIs(detail['result_completion']['can_claim_clear'], False)
        self.assertTrue(detail['result_completion']['pending'])
        self.assertEqual(set(view), {'schema', 'source', 'header', 'state', 'editable'})
        self.assertEqual(view['schema'], 'result_view/v1')
        for key, value in dict(run_id=run_id, skill_id=self.sid,
                skill_version_id=self.svid, status='cancelled').items():
            self.assertEqual(view['header'][key], value)
        self.assertIsNone(view['source'])
        self.assertIsNone(view['state'])
        self.assertIs(view['editable'], False)
        self.assertEqual(len(set([db_pid, *api_pids])), 3)
        return row

    def test_stream_preserves_real_main_cancelled_report(self):
        for label in OBJECTS:
            with self.subTest(object=label):
                self.material(label)
                with self.connection() as conn:
                    run_id = self.launch(conn, True)
                    version = database.loads_json(conn.execute('SELECT skill_version_snapshot_json '
                        'FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['skill_version_snapshot_json'], {})
                    conn.commit()
                    error = None
                    try:
                        with patch.object(tasks, '_call_llm_with_tools', side_effect=self.transport(run_id)):
                            streams._finish_streamed_execution(run_id, version, 'deep_agent',
                                lambda: self.execute(conn, run_id, version), conn=conn)
                    except Exception as exc:
                        error = dict(type=type(exc).__name__, message=str(exc))
                expected = self.returned.get(run_id)
                self.assertIsNotNone(expected, 'must reach the real runtime cancellation return')
                evidence('stream-boundary-' + label, dict(error=error, transport_calls=self.calls))
                # Red main also exercises its real independent failure writer.
                self.assert_reopened(run_id, expected, 'stream')
                self.assertIsNone(error)

    def test_queued_preserves_real_main_cancelled_report(self):
        for label in OBJECTS:
            with self.subTest(object=label):
                self.material(label)
                with self.connection() as conn:
                    run_id = self.launch(conn, False)
                    conn.commit()
                # Capture through a model-free observation after the runtime has
                # returned, without replacing runtime, submit or the queued owner.
                original_transport = self.transport(run_id)
                with self.observe_runtime(run_id), patch.object(tasks, '_call_llm_with_tools', side_effect=original_transport):
                    tasks._run_task(run_id, {'skill_id': self.sid, 'input_text': '核对合成原文'}, self.version)
                expected = self.returned[run_id]
                self.assertTrue(verify_submission(expected, run_id=run_id,
                    version_id=self.version['skill_version_id']))
                self.assert_reopened(run_id, expected, 'queued')

    def test_sync_shared_exit_with_real_cancelled_report(self):
        for label in OBJECTS:
            with self.subTest(object=label):
                self.material(label)
                # The sync entry requires a bundle/file even with encounter input.
                # Reuse a real launch binding and supply a synthetic bundle,
                # rather than bypassing either input prerequisite.
                with TemporaryDirectory(prefix='streamcancel-sync-') as bundle, self.connection() as conn:
                    run_id = self.launch(conn, False)
                    conn.commit()
                    Path(bundle, 'SKILL.md').write_text('核对合成原文；依据不足交人工。')
                    with self.observe_runtime(run_id), patch.object(
                            tasks, '_call_llm_with_tools', side_effect=self.transport(run_id)):
                        tasks.run_skill_sync(conn, skill_id=self.sid, version=dict(self.version, bundle_root_path=bundle),
                            input_text='核对合成原文', general_input=self.raw(), user_id=self.owner,
                            lifecycle_enforcement='active_published', run_purpose='production_review',
                            run_id_override=run_id)
                expected = self.returned[run_id]
                self.assertTrue(verify_submission(expected, run_id=run_id, version_id=self.svid))
                self.assert_reopened(run_id, expected, 'sync')

    def test_real_success_reports_are_not_saved_after_late_intent(self):
        """Actual runtime success, with/without a record report; no status edits."""
        from app.services.tool_runtime.run_tool_context import RunToolContext
        for label in OBJECTS:
            self.material(label)
            for record in (False, True):
                with self.subTest(object=label, record=record), self.connection() as conn:
                    run_id = self.launch(conn, True)
                    conn.commit()
                    if record:
                        with patch.object(tasks, '_call_llm_with_tools', side_effect=self.transport(run_id, cancel=False)):
                            raw = conn.execute('SELECT input_text,bound_files_snapshot_json FROM general_runs WHERE run_id=%s',
                                (run_id,)).fetchone()
                            result = tasks._execute_deep_agent(run_id, self.version, raw['input_text'],
                                raw['bound_files_snapshot_json'], conn=conn, run_user_id=self.owner)
                        self.assertIs(result['patient_record_report_active'], True)
                        self.assertTrue(verify_submission(result, run_id=run_id, version_id=self.svid))
                    else:
                        def normal(*args, **kwargs):
                            self.calls += 1
                            return dict(content='合成普通成功正文')
                        with patch.object(tasks, '_call_llm_with_tools', side_effect=normal):
                            result = runtime.run_tool_runtime_agent(run_id=run_id, system_prompt='合成文字任务',
                                user_input='整理文字', bound_files=[], agent_policy={'max_steps': 2},
                                version_meta={}, host_conn=conn,
                                run_tool_context=RunToolContext.from_run(run_id=run_id, user_id=self.owner))
                    self.assertEqual(result['status'], 'success')
                    self.assertTrue(result['output'])
                    # The stop arrives strictly after the host returned success.
                    with self.connection() as stop:
                        self.assertIsNotNone(request_intent(stop, run_id, reason='synthetic-late-stop'))
                    saved = streams._finish_streamed_execution(run_id, self.version, 'deep_agent', lambda: result, conn=conn)
                    self.assertEqual(saved['status'], 'cancelled')
                    self.assertEqual(saved['output'], '')
                    self.assertIsNone(saved['output_object'])
                    row = conn.execute('SELECT status,output,output_object_json FROM general_runs WHERE run_id=%s',
                        (run_id,)).fetchone()
                    self.assertEqual(row['status'], 'cancelled')
                    self.assertFalse(row['output'])
                    self.assertIsNone(database.loads_json(row['output_object_json'], None))
                    evidence(f'real-late-success-{label}-{record}', dict(run_id=run_id, status=row['status'],
                        output=row['output'], output_object=None, transport_calls=self.calls))

    def test_real_report_without_intent_keeps_its_original_content(self):
        for label in OBJECTS:
            with self.subTest(object=label), self.connection() as conn:
                self.material(label)
                run_id = self.launch(conn, True)
                conn.commit()
                raw = conn.execute('SELECT input_text,bound_files_snapshot_json FROM general_runs WHERE run_id=%s',
                    (run_id,)).fetchone()
                with patch.object(tasks, '_call_llm_with_tools', side_effect=self.transport(run_id, cancel=False)):
                    result = tasks._execute_deep_agent(run_id, self.version, raw['input_text'],
                        raw['bound_files_snapshot_json'], conn=conn, run_user_id=self.owner)
                self.assertFalse(intent_requested(conn, run_id))
                self.assertEqual(result['status'], 'success')
                self.assertTrue(verify_submission(result, run_id=run_id, version_id=self.svid))
                saved = streams._finish_streamed_execution(run_id, self.version, 'deep_agent', lambda: result, conn=conn)
                self.assertEqual(saved['status'], 'success')
                self.assertEqual(saved['output'], result['output'])
                self.assertEqual(saved['output_object'], result['output_object'])
                row = conn.execute('SELECT output,output_object_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(row['output'], result['output'])
                self.assertEqual(database.loads_json(row['output_object_json'], None), result['output_object'])
                evidence('real-no-intent-' + label, dict(run_id=run_id, status=saved['status'], preserved=True,
                    transport_calls=self.calls))

    def boundary_result(self, run_id, case):
        """Explicit synthetic predicate inputs, submitted once before tampering.

        This does not stand in for the main runtime or the other worktree's
        explicit-stop_reason runtime. Positive E2E cases never call this helper.
        """
        report = dict(record_reading_contract='skill_loop_v1',
            material_coverage=dict(interrupted=True, stop_reason=None), facts=[], issues=[])
        raw = dict(status='cancelled', patient_record_report_active=True,
            output=f'边界合成{self.label}安全稿', output_object=report,
            trace=dict(cancelled=True, evidence_floor=dict(schema_version='evidence_floor/v1', findings=[], needs_manual=True)))
        signing_run, signing_version = run_id, self.version
        if case == 'explicit_cancelled':
            report['material_coverage']['stop_reason'] = 'cancelled'
        elif case in ('status_only', 'missing_host_cancel'):
            raw['trace'].pop('cancelled')
            if case == 'status_only':
                raw['status'] = 'success'
        elif case == 'truthy_host_cancel':
            raw['trace']['cancelled'] = 1
        elif case in ('inactive', 'truthy_active'):
            raw['patient_record_report_active'] = False if case == 'inactive' else 1
        elif case == 'wrong_run':
            signing_run = 'synthetic-foreign-run'
        elif case == 'wrong_version':
            signing_version = dict(self.version, skill_version_id='synthetic-foreign-version')
        elif case == 'other_contract':
            report['record_reading_contract'] = 'legacy'
        elif case in ('not_interrupted', 'truthy_interrupted'):
            report['material_coverage']['interrupted'] = False if case == 'not_interrupted' else 1
        elif case == 'other_stop_reason':
            report['material_coverage']['stop_reason'] = 'time_cap'
        elif case == 'coverage_not_dict':
            report['material_coverage'] = []
        elif case == 'object_none':
            raw['output_object'], raw['output'] = None, ''
        result = submit_result(raw, version=signing_version, run_id=signing_run)
        if case == 'status_only':
            result['status'] = 'cancelled'
        elif case == 'missing_seal':
            result['trace'].pop('result_submission')
        elif case == 'bad_seal':
            result['trace']['result_submission']['seal'] = 'synthetic-invalid'
        elif case == 'tampered_output':
            result['output'] += '签后篡改'
        elif case == 'tampered_object':
            result['output_object']['facts'].append(dict(fact_id='synthetic-tamper'))
        return result

    def test_synthetic_boundary_matrix_keeps_only_qualified_cancelled_reports(self):
        cases = ('explicit_cancelled', 'status_only', 'missing_host_cancel', 'truthy_host_cancel',
            'inactive', 'truthy_active', 'missing_seal', 'bad_seal', 'wrong_run', 'wrong_version',
            'tampered_output', 'tampered_object', 'other_contract', 'not_interrupted',
            'truthy_interrupted', 'other_stop_reason', 'coverage_not_dict', 'object_none')
        for label in OBJECTS:
            self.material(label)
            outcomes = []
            for case in cases:
                with self.subTest(object=label, boundary=case), self.connection() as conn:
                    run_id = self.launch(conn, True)
                    conn.commit()
                    with self.connection() as stop:
                        self.assertIsNotNone(request_intent(stop, run_id, reason='synthetic-boundary-stop'))
                    original = self.boundary_result(run_id, case)
                    valid = verify_submission(original, run_id=run_id, version_id=self.svid)
                    saved = streams._finish_streamed_execution(run_id, self.version, 'deep_agent', lambda: original, conn=conn)
                    self.assertEqual(saved['status'], 'cancelled')
                    if case == 'explicit_cancelled':
                        self.assertTrue(valid)
                        self.assertEqual(saved['output'], original['output'])
                        self.assertEqual(saved['output_object'], original['output_object'])
                        self.assertEqual(saved['output_object']['material_coverage']['stop_reason'], 'cancelled')
                    else:
                        self.assertEqual(saved['output'], '')
                        self.assertIsNone(saved['output_object'])
                        self.assertIn(RULE_CHANGE, saved['warnings'])
                        self.assertTrue(saved['trace']['evidence_floor']['needs_manual'])
                    row = conn.execute('SELECT status,output,output_object_json FROM general_runs WHERE run_id=%s',
                        (run_id,)).fetchone()
                    self.assertEqual(row['status'], 'cancelled')
                    if case != 'explicit_cancelled':
                        self.assertFalse(row['output'])
                        self.assertIsNone(database.loads_json(row['output_object_json'], None))
                    outcomes.append(dict(case=case, original_seal_valid=valid, kept=case == 'explicit_cancelled',
                        output_chars=len(saved['output']), status=row['status']))
            evidence('synthetic-boundaries-' + label, dict(outcomes=outcomes, transport_calls=0))

    def test_terminal_rows_cannot_be_overwritten_by_late_writers(self):
        from app.services.common_result_exit_service import submit_result
        for terminal in ('success', 'failed', 'cancelled'):
            with self.subTest(terminal=terminal), self.connection() as conn:
                run_id = self.launch(conn, True)
                conn.commit()
                original = submit_result(dict(status=terminal, output='合成原终态正文',
                    trace=dict(evidence_floor=dict(findings=[], needs_manual=False))), run_id=run_id, version=self.version)
                streams._finish_streamed_execution(run_id, self.version, 'deep_agent', lambda: original, conn=conn)
                def snapshot():
                    with self.connection() as check:
                        row = check.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                        events = check.execute('SELECT * FROM general_run_events WHERE run_id=%s ORDER BY seq',
                            (run_id,)).fetchall()
                        return row, events
                before = snapshot()
                self.assertEqual(before[0]['status'], terminal)
                late = submit_result(dict(status='success', output='合成后到正文'), run_id=run_id, version=self.version)
                streams._finish_streamed_execution(run_id, self.version, 'deep_agent', lambda: late, conn=conn)
                streams._update_run_failed(run_id, error_text='synthetic-late-failure', runtime_mode='deep_agent')
                self.assertEqual(snapshot(), before)
                evidence('terminal-race-' + terminal, dict(run_id=run_id, unchanged=True, transport_calls=0))


if __name__ == '__main__':
    unittest.main()
