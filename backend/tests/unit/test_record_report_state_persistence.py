"""Legacy record completion at both real PG write entrances and API reads.

Only model execution and the unrelated author arrangement are replayed. The
terminal UPDATE, completion projection, ACL and detail/result-view routes run.
"""
from tests.support import test_env  # noqa: F401

from contextlib import nullcontext
from copy import deepcopy
import hashlib
import json
import unittest
import uuid
from unittest.mock import patch

from app.core.database import utc_now_iso
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services.check_result_completion import derive
from app.services.general_run_persistence import execute_run_write
from tests.unit import test_record_skill_input as inputs
from tests.unit import test_skill_run_controls_pg as fixture
from tests.unit.test_patient_record_material_blocks import declaration, plan


def assert_member_readback(self, body, saved):
    from app.services.author_result_edits import result_hash
    analysis = body['analysis_result']
    presented = analysis.get('output_object')
    if not isinstance(saved, dict) or not all(key in saved for key in ('encounter_ref', 'facts', 'issues')):
        test.assertEqual(presented, saved)
        return
    self.assertFalse(analysis['output'])
    self.assertNotIn('patient_record_report', analysis)
    self.assertEqual(body['item_review_report_hash'], result_hash(saved))
    self.assertEqual(presented, analysis['patient_record_report_view'])
    self.assertEqual(presented['encounter_ref'], saved['encounter_ref'])
    self.assertEqual([i.get('issue_id') for i in presented['issues']], [i.get('issue_id') for i in saved['issues']])
    self.assertEqual([g['code'] for g in presented['gaps']], [g['code'] for g in saved['gaps']])


class RecordReportStatePersistencePG(unittest.TestCase):
    setUpClass = classmethod(fixture.RunControlsPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.RunControlsPG.tearDownClass.__func__)
    connection = fixture.RunControlsPG.connection

    def setUp(self):
        fixture.RunControlsPG.setUp(self)
        self.version = dict(skill_id=self.sid, skill_version_id=self.vid,
                            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1')
        self.arranged = dict(schema='author_result/v1',
            shape=dict(version=1, kind='row', show='all',
                conclusion=dict(label='结论', options=['已完成']), fields=[], sections=[]),
            state='done', conclusion='已完成', values={}, sections={}, sources={}, refs={}, reasons=[])

    def finished(self, *, label='合成用药对象', partial=False, empty=False):
        """Use the repaired finish owner; no handwritten positive receipt."""
        helper = inputs.RecordSkillInputTests()
        helper.setUp()
        try:
            helper.add_rows('procedure', 1)
            source = helper.sources['record-procedure-0']
            from app.services.patient_record_qa_evidence import digest
            text = label + '：原文记录已提供。'
            source.update(excerpt=text, end=len(text), unit_length=len(text), content_hash=digest(text))
            helper.rows['procedure'][0]['sources'][0]['end'] = len(text)
            reader = helper.make(plan([declaration('record.procedures')]), findings_enabled=partial)
            if not empty:
                reader.input_sent([reader.message()])
            if partial:
                saved = reader.record_finding(dict(label=label, status='supported',
                    source_ref=source['source_ref'], quote=text))
                self.assertTrue(saved['ok'])
                result = reader.finish('malformed synthetic candidate', bounded=True,
                                       stop_reason='cumulative_input_cap')
                self.assertTrue(result['output_object']['facts'])
                self.assertFalse(result['output_object']['issues'])
            else:
                draft = helper.empty_report()
                if empty:
                    draft['notes'] = [dict(text='已检查完毕。', fact_ids=[])]
                else:
                    draft['facts'] = [dict(fact_id='f', dimension='other',
                        record_refs=[dict(source_ref=source['source_ref'])])]
                result = reader.finish(draft)
            result['trace'] = dict(steps=deepcopy(reader.steps), patient_record_report=deepcopy(result['audit']))
            result['artifacts'] = []
            return result
        finally:
            helper.doCleanups()

    def new_run(self, entrance, *, terminal=None, rid=None):
        rid = rid or uuid.uuid4().hex
        now = utc_now_iso()
        with self.connection() as conn:
            execute_run_write(conn, '''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                input_text,status,created_at,started_at,inputs_json,visibility_scope,run_purpose,
                skill_version_snapshot_json,output,output_object_json)
                VALUES(%s,%s,%s,%s,'合成输入',%s,%s,%s,%s,'user','production_review',%s,%s,%s)''',
                (rid,self.sid,self.vid,self.owner,terminal or ('queued' if entrance == 'queued' else 'running'),
                 now,now,json.dumps(self.inputs),json.dumps(self.version),
                 '已有终态正文' if terminal else None, json.dumps({}) if terminal else None))
        return rid

    def persist(self, entrance, result, *, cancel=False, terminal_during=None, rid=None):
        rid = rid or self.new_run(entrance)
        replay = deepcopy(result)
        author = json.dumps(self.arranged, ensure_ascii=False)
        def execute(*args, **kwargs):
            conn = kwargs['conn']
            if cancel:
                conn.execute('UPDATE general_runs SET cancel_requested_at=%s WHERE run_id=%s', (utc_now_iso(),rid))
                conn.commit()
            if terminal_during:
                execute_run_write(conn, '''UPDATE general_runs SET status=%s,output='已有终态正文',
                    output_object_json='{}' WHERE run_id=%s''', (terminal_during,rid))
                conn.commit()
            return deepcopy(replay)
        if entrance == 'queued':
            with patch.object(tasks, 'get_conn', self.connection), \
                 patch.object(tasks, 'run_heartbeat_sync', return_value=nullcontext()), \
                 patch.object(tasks, '_build_file_role_context', return_value={}), \
                 patch.object(tasks, '_author_result_json', return_value=author), \
                 patch.object(tasks, '_execute_deep_agent', side_effect=execute) as runtime:
                tasks._run_task(rid, dict(skill_id=self.sid, input_text='合成输入'), self.version)
            self.assertEqual(runtime.call_count, 1)
        else:
            with self.connection() as conn:
                if cancel:
                    conn.execute('UPDATE general_runs SET cancel_requested_at=%s WHERE run_id=%s', (utc_now_iso(),rid))
                if terminal_during:
                    execute_run_write(conn, '''UPDATE general_runs SET status=%s,output='已有终态正文',
                        output_object_json='{}' WHERE run_id=%s''', (terminal_during,rid))
                conn.commit()
            with patch.object(streams, 'get_conn', self.connection):
                streams._update_run_success(rid, replay, runtime_mode='deep_agent', author_result_json=author)
        return rid

    def readback(self, rid, *, status, completion, has_author=True):
        with self.connection() as conn:
            row = dict(conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone())
        self.assertEqual(row['status'], status)
        self.assertEqual(row['completion_state'], completion)
        self.assertEqual(json.loads(row['completion_summary_json'])['state'], completion)
        detail = self.client.get('/api/v1/skill-runs/' + rid)
        self.assertEqual(detail.status_code, 200, detail.text)
        body = detail.json()['data']
        self.assertEqual(body['status'], status)
        self.assertEqual(body['result_completion']['state'], completion)
        assert_member_readback(self, body, json.loads(row['output_object_json']))
        view = self.client.get('/api/v1/skill-runs/' + rid + '/result-view')
        self.assertEqual(view.status_code, 200, view.text)
        display = view.json()['data']
        self.assertEqual(display['header']['status'], status)
        if has_author:
            self.assertEqual(display['result_completion']['state'], completion)
            if completion == 'incomplete':
                self.assertNotEqual(display['conclusion']['display'], '已完成')
        else:
            self.assertNotEqual((display.get('conclusion') or {}).get('display'), '已完成')
        return row, body, display

    def test_both_write_entrances_preserve_success_failure_and_safe_partial_for_three_objects(self):
        for label in ('合成用药对象', '合成收费对象', '合成检验对象'):
            complete, partial = self.finished(label=label), self.finished(label=label, partial=True)
            self.assertEqual(derive(complete['output_object'], status='success')['state'], 'complete')
            self.assertTrue(partial['output_object']['material_coverage']['interrupted'])
            failure = deepcopy(partial)
            failure.update(status='failed', error='PATIENT_RECORD_REPORT_INVALID', error_stage='report')
            cancelled = deepcopy(partial)
            cancelled.update(status='cancelled', error='user_stop')
            cancelled['trace']['cancelled'] = True
            for entrance in ('queued', 'stream'):
                for name, result, state in (('complete',complete,'complete'), ('safe_partial',partial,'incomplete'),
                                           ('failed',failure,'incomplete'), ('cancelled',cancelled,'incomplete')):
                    with self.subTest(object=label, entrance=entrance, result=name):
                        rid = self.persist(entrance, result)
                        row, _, _ = self.readback(rid, status=result['status'], completion=state,
                                                  has_author=result['status'] == 'success')
                        saved = json.loads(row['output_object_json'])
                        self.assertEqual(saved['facts'], result['output_object']['facts'])
                        self.assertEqual(saved['issues'], result['output_object']['issues'])
                        self.assertEqual(saved['gaps'], result['output_object']['gaps'])

    def test_s1_analysis_only_negative_control_and_repaired_finish_reach_both_saved_views(self):
        repaired = self.finished(empty=True)
        self.assertTrue(repaired['output_object']['material_coverage']['interrupted'])
        legacy = deepcopy(repaired)
        old = legacy['output_object']
        old.update(analysis_completion='completed', gaps=[], ledger_status='not_applicable')
        old['material_coverage'] = dict(expected_count=0,delivered_count=0,pending_count=0,
            required_expected_count=0,required_delivered_count=0,required_pending_count=0,
            required_expected_complete=True,question_scoped=True,ledger_mode='not_applicable',interrupted=False)
        analysis_only = deepcopy(legacy)
        analysis_only['output_object']['analysis_completion'] = 'not_completed'
        # Keep only the original gate audit here. Coverage trace from the new
        # finish must not smuggle the repaired interruption into the control.
        legacy['trace'] = analysis_only['trace'] = dict(steps=[],patient_record_report={})
        for entrance in ('queued', 'stream'):
            for name, result, state in (('legacy',legacy,'complete'),
                    ('only_analysis_changed',analysis_only,'complete'), ('repaired',repaired,'incomplete')):
                with self.subTest(entrance=entrance, case=name):
                    rid = self.persist(entrance, result)
                    self.readback(rid, status='success', completion=state)

    def test_cancel_requested_at_boundary_wins_success_failure_and_cancelled(self):
        partial = self.finished(partial=True)
        for entrance in ('queued', 'stream'):
            for runtime_status in ('success', 'failed', 'cancelled'):
                with self.subTest(entrance=entrance, runtime_status=runtime_status):
                    result = deepcopy(partial)
                    result.update(status=runtime_status,error='原运行结果')
                    rid = self.persist(entrance,result,cancel=True)
                    row,_,_ = self.readback(rid,status='cancelled',completion='incomplete',has_author=False)
                    self.assertTrue(row['cancel_requested_at'])
                    self.assertEqual(json.loads(row['output_object_json'])['facts'],partial['output_object']['facts'])

    def test_terminal_rows_cannot_be_overwritten_by_late_valid_repair(self):
        good = self.finished()
        for entrance in ('queued', 'stream'):
            for terminal in ('failed', 'cancelled', 'success'):
                with self.subTest(entrance=entrance, terminal=terminal):
                    rid = self.persist(entrance,good,terminal_during=terminal)
                    with self.connection() as conn:
                        row = dict(conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone())
                        events = conn.execute("SELECT count(*) AS n FROM general_run_events WHERE run_id=%s AND event_type='completed'",(rid,)).fetchone()['n']
                    self.assertEqual(row['status'],terminal)
                    self.assertEqual(row['output'],'已有终态正文')
                    self.assertEqual(json.loads(row['output_object_json']),{})
                    self.assertEqual(events,0)

    def test_absence_owners_and_final_statements_survive_both_write_entrances(self):
        """An accepted absence removes only the no-task-delivery blocker.

        Keep all other gaps and derive the persisted completion from the actual
        report instead of treating any accepted empty result as full coverage.
        """
        from tests.unit.test_record_skill_input import RecordAbsenceCompletionTests
        from tests.unit.test_patient_record_result_contract import fixture as report_fixture
        from app.services.material_blocks.skill_input import RecordSkillInput
        base_version = deepcopy(self.version)
        no_task_text = '尚未形成有已交付病历原文'
        for word in RecordAbsenceCompletionTests.OBJECTS:
            for case, accepted in (('search_exact',True), ('field_exact',True),
                                   ('search_scope_expanded',False), ('field_no_submission',False)):
                for entrance in ('queued','stream'):
                    with self.subTest(object=word,case=case,entrance=entrance):
                        rid = uuid.uuid4().hex
                        helper = RecordAbsenceCompletionTests()
                        with patch.object(inputs,'fixture',side_effect=lambda:report_fixture(rid)):
                            helper.setUp()
                        try:
                            helper.context['user_id'] = self.owner
                            helper.source.update(user_id=self.owner,returned_to=self.owner)
                            def construct(**kwargs):
                                kwargs['run_id'] = rid
                                return RecordSkillInput(**kwargs)
                            with patch.object(inputs,'RecordSkillInput',side_effect=construct):
                                if case.startswith('search'):
                                    reader = helper.make()
                                    scope = (dict(kind='documents',document_types=[],record_document_ids=['doc-1'])
                                             if case == 'search_scope_expanded' else None)
                                    helper.search_receipt(reader,word,scope)
                                    self.assertEqual(len(reader.delivery.search_mentions.receipts),1)
                                    text = f'在整份病历范围内，未检索到“{word}”的记录。'
                                else:
                                    reader = helper.field_reader(word)
                                    self.assertFalse(reader.delivery.search_mentions.receipts)
                                    text = helper.field_statement(word) if case == 'field_exact' else None
                            result = helper.absence_result(reader,text)
                            report = result['output_object']
                            self.assertEqual(reader.run_id,rid)
                            self.assertEqual(reader.context['general_run_id'],rid)
                            self.assertEqual(reader.registry.run_id,rid)
                            self.assertFalse(report['facts'])
                            self.assertFalse(report['issues'])
                            blocker = any(no_task_text in gap.get('detail','') for gap in report['gaps'])
                            self.assertEqual(blocker,not accepted)
                            if not accepted:
                                self.assertTrue(report['material_coverage']['interrupted'])
                                self.assertNotEqual(report['analysis_completion'],'completed')
                            expected = derive(report,status=result['status'])['state']
                            self.version = {**base_version,**deepcopy(reader.version)}
                            self.new_run(entrance,rid=rid)
                            result['trace'] = dict(steps=deepcopy(reader.steps),
                                patient_record_report=deepcopy(result['audit']))
                            result['artifacts'] = []
                            self.persist(entrance,result,rid=rid)
                            row,_,_ = self.readback(rid,status=result['status'],completion=expected)
                            saved = json.loads(row['output_object_json'])
                            for key in ('facts','issues','summary_notes','gaps','material_coverage','analysis_completion'):
                                self.assertEqual(saved[key],report[key])
                        finally:
                            helper.doCleanups()
                            self.version = deepcopy(base_version)

    def test_stream_outer_boundary_preserves_real_runtime_cancelled_safe_content(self):
        """A real cancel intent must not erase the runtime's verified partial.

        This covers the first-review-chunk window only. The runtime and stream
        finalizer execute; only record input/tool and model responses are fake.
        """
        from tests.unit.test_record_report_repair_state import RecordReportRepairStateTests
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.consistency_review_service import PROMPT
        from app.services.general_run_cancel_service import request_intent, intent_requested
        from app.services.common_result_exit_service import verify_submission
        from tests.unit.test_patient_record_result_contract import fixture as report_fixture
        from tests.unit.test_patient_record_material_blocks import INPUT
        from dataclasses import replace
        self.version.update(runtime_adapter='deep_agent', input_schema=deepcopy(INPUT),
            skill_config_json=dict(record_reading_contract='skill_loop_v1',
                material_plan=plan([declaration('record.procedures')])),
            logic_notes='合成对象需核对，不能忽略。')
        rid = self.new_run('stream')
        helper = RecordReportRepairStateTests()
        # Build fixture-owned sources/registry for this exact execution before
        # the real runtime sees them. Never rewrite or reseal its final result.
        with patch.object(inputs, 'fixture', side_effect=lambda: report_fixture(rid)):
            helper.setUp()
        self.addCleanup(helper.doCleanups)
        helper.context['user_id'] = self.owner
        helper.source.update(user_id=self.owner, returned_to=self.owner)
        helper.add_rows('procedure', 1)
        draft = helper.valid_report()
        draft['issues'] = [dict(issue_id=f'I{i+1}', problem='合成对象需核对', trigger='合成范围',
            reasoning='按合成规则检查', recommendation='人工查看', fact_ids=['f'], basis_refs=[])
            for i in range(13)]
        calls = dict(normal=0, review=0, callback_entries_after_cancel=0)
        before = {}
        identities = dict(run_id=rid, version_id=self.vid)
        def compact_result(result):
            report = result.get('output_object') or {}
            facts = report.get('facts') or []
            refs = [r for fact in facts for r in fact.get('record_refs') or []]
            return dict(status=result.get('status'), output_chars=len(result.get('output') or ''),
                output_object_present=isinstance(result.get('output_object'), dict), facts=len(facts),
                issues=len(report.get('issues') or []), source_refs=[r.get('source_ref') for r in refs],
                facts_sha256=hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                refs_sha256=hashlib.sha256(json.dumps(refs, ensure_ascii=False, sort_keys=True).encode()).hexdigest())
        real_run = runtime.run_tool_runtime_agent
        def run(**kwargs):
            kwargs['run_id'] = rid
            kwargs['run_tool_context'] = replace(kwargs['run_tool_context'],run_id=rid,
                user_id=self.owner,encounter_context=helper.context)
            kwargs['version_meta'] = deepcopy(self.version)
            identities.update(runtime_run=kwargs['run_id'] == rid,
                tool_context_run=kwargs['run_tool_context'].run_id == rid,
                context_run=helper.context['general_run_id'] == rid,
                source_runs=all(source['general_run_id'] == rid for source in helper.sources.values()),
                registry_run=helper.registry.run_id == rid,
                registry_request=helper.registry.request_id == rid,
                runtime_version=kwargs['version_meta']['skill_version_id'] == self.vid,
                outer_version=self.version['skill_version_id'] == self.vid)
            fixture_builder = runtime._build_tool_runtime_tool_set
            def build(**tool_kwargs):
                tool_kwargs['dispatch_ctx'].knowledge_receipt_registry = helper.registry
                identities['actual_registry_run'] = tool_kwargs['dispatch_ctx'].knowledge_receipt_registry.run_id == rid
                return fixture_builder(**tool_kwargs)
            with patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build):
                return real_run(**kwargs)
        with self.connection() as conn:
            def cancelled(*args):
                self.assertEqual(args[1], rid)
                return bool(intent_requested(conn, rid))
            def model(messages, tools, **kwargs):
                if messages[0]['content'] == PROMPT:
                    calls['review'] += 1
                    calls['callback_entries_after_cancel'] += int(bool(intent_requested(conn, rid)))
                    receipt = request_intent(conn, rid, reason='user_stop')
                    self.assertIsNotNone(receipt)
                    conn.commit()
                    self.assertTrue(intent_requested(conn, rid))
                    data = json.loads(messages[-1]['content'])
                    return dict(content=json.dumps(dict(items=[dict(key=i['key'],rule_conclusion=i['conclusion'])
                        for i in data['saved_items']])))
                calls['normal'] += 1
                if calls['normal'] == 1:
                    return dict(tool_calls=[dict(id='r',type='function',function=dict(
                        name='patient_record_read_original',arguments='{"page_no":1}'))])
                return dict(content=json.dumps(draft),finish_reason='stop')
            def execute_runtime():
                result = helper.runtime(model)
                before['result'] = deepcopy(result)
                frozen = conn.execute('SELECT skill_version_id,skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                identities.update(pg_version=frozen['skill_version_id'] == self.vid,
                    frozen_version=json.loads(frozen['skill_version_snapshot_json']) == self.version,
                    original_submission_verified=verify_submission(result,run_id=rid,version_id=self.vid))
                self.stream_cancel_identities = deepcopy(identities)
                self.assertTrue(all(value is True for key,value in identities.items() if key not in ('run_id','version_id')))
                self.assertEqual(result['status'], 'cancelled')
                self.assertEqual(len(result['output_object']['facts']), 1)
                self.assertTrue(result['output_object']['facts'][0]['record_refs'])
                return result
            outer_error, after = None, None
            with patch.object(runtime, 'run_tool_runtime_agent', side_effect=run), \
                 patch.object(runtime, '_general_run_cancel_requested', side_effect=cancelled), \
                 patch.object(streams, 'get_conn', self.connection):
                try:
                    after = streams._finish_streamed_execution(rid,self.version,'deep_agent',execute_runtime,conn=conn)
                except Exception as exc:
                    # The actual outer finalizer owns rollback and the real
                    # failure writer. Do not repair its result for this probe.
                    outer_error = dict(type=type(exc).__name__, message=str(exc))
            row = dict(conn.execute('SELECT status,output,output_object_json,completion_state,completion_summary_json '
                'FROM general_runs WHERE run_id=%s',(rid,)).fetchone())
            saved = dict(status=row['status'], output=row['output'], output_object=json.loads(row['output_object_json'] or 'null'))
            intent = bool(intent_requested(conn,rid))
            events = [dict(r) for r in conn.execute('SELECT event_type,status FROM general_run_events WHERE run_id=%s', (rid,)).fetchall()]
        detail = self.client.get('/api/v1/skill-runs/' + rid)
        view = self.client.get('/api/v1/skill-runs/' + rid + '/result-view')
        detail_data, view_data = detail.json().get('data') or {}, view.json().get('data') or {}
        self.stream_cancel_probe = dict(window='first_review_chunk',model_callbacks=calls,
            http_wire_tested=False,real_cancel_intent_observed=intent,identities=deepcopy(identities),
            runtime=compact_result(before['result']),stream_return=compact_result(after) if after is not None else None,
            outer_error=outer_error,saved=compact_result(saved),
            completion_state=row['completion_state'], completion_summary=json.loads(row['completion_summary_json'] or 'null'),
            terminal_events=events,detail_http=detail.status_code,view_http=view.status_code,
            detail_status=detail_data.get('status'),detail_object_present=isinstance((detail_data.get('analysis_result') or {}).get('output_object'),dict),
            detail_completion=(detail_data.get('result_completion') or {}).get('state'),
            view_status=(view_data.get('header') or {}).get('status'),view_source=view_data.get('source'),
            view_completion=(view_data.get('result_completion') or {}).get('state'))
        self.stream_cancel_raw = dict(runtime=before['result'],stream_return=after,outer_error=outer_error,
            saved=saved,detail=detail_data,result_view=view_data)
        self.assertEqual(saved['status'], 'cancelled')
        self.assertIsNone(outer_error)
        self.assertEqual((saved['output_object'] or {}).get('facts'), before['result']['output_object']['facts'])


class RecordReportLastReviewCancellationPG(unittest.TestCase):
    """Last in-flight review -> real cancellation -> both persistence owners."""
    from tests.unit import test_stream_cancelled_record_preservation_pg as _pg
    setUpClass = classmethod(_pg.StreamCancelledRecordPG.setUpClass.__func__)
    tearDownClass = classmethod(_pg.StreamCancelledRecordPG.tearDownClass.__func__)
    connection = _pg.StreamCancelledRecordPG.connection
    client = _pg.StreamCancelledRecordPG.client
    upload = _pg.StreamCancelledRecordPG.upload
    encounter = _pg.StreamCancelledRecordPG.encounter
    readable = _pg.StreamCancelledRecordPG.readable
    launch = _pg.StreamCancelledRecordPG.launch
    setUp = _pg.StreamCancelledRecordPG.setUp
    material = _pg.StreamCancelledRecordPG.material
    http_reads = _pg.StreamCancelledRecordPG.http_reads

    def raw(self):
        value = self._pg.StreamCancelledRecordPG.raw(self)
        value['focus'] = '关注合成' + self.label + '对象'
        return value

    def _run_last_review_cancel_case(self, path, entrance, label):
        import os
        import sys
        from contextlib import ExitStack
        from dataclasses import replace
        from pathlib import Path
        from app.core import database
        from app.core.config import get_settings
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.common_result_exit_service import verify_submission
        from app.services.consistency_review_service import ReportReview
        from app.services.general_run_cancel_service import request_intent, intent_requested
        from app.services.material_blocks.skill_input import RecordSkillInput
        from app.services import patient_record_run_context as contexts
        from app.services import patient_record_qa_evidence as qa_evidence
        from app.services.patient_record_slim_tools import full_source, SHARED_SOURCE_FIELDS
        from tests.unit.test_record_report_repair_state import _review_http_wire

        self.material(label)
        version = deepcopy(self.version)
        version.update(logic_notes='合成对象需核对，不能忽略。',
                       agent_policy_json=json.dumps(dict(max_steps=1 if path == 'settle' else 7)))
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET logic_notes=%s,agent_policy_json=%s,skill_config_json=%s '
                'WHERE skill_version_id=%s',
                (version['logic_notes'],version['agent_policy_json'],version['skill_config_json'],self.svid))
            version = dict(conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                        (self.svid,)).fetchone())
            execution_version = deepcopy(version)
            rid = self.launch(conn, entrance == 'stream', version=version, raw=self.raw())
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            launch_snapshot = database.loads_json(row['skill_version_snapshot_json'], {})
            from app.services.patient_record_publish_service import version_fingerprint
            self.assertEqual(launch_snapshot['encounter_trial_content_hash'],version_fingerprint(execution_version))
            self.assertEqual(launch_snapshot['skill_version_id'],execution_version['skill_version_id'])
            binding = database.loads_json(conn.execute('SELECT context_json FROM encounter_run_bindings '
                'WHERE run_id=%s', (rid,)).fetchone()['context_json'], {})
            conn.commit()
        folder = os.environ.get('STREAM_CANCEL_EVIDENCE_DIR')
        case_folder = str(Path(folder) / path / entrance / label / rid) if folder else None
        normal = dict(source=None, envelope=None, item=None, host_view=None, draft=None)
        accepted, phases, returned, identities, stop_receipt = [], [], {}, {}, {}
        progress = dict(phase='prepared')
        config = replace(get_settings(), llm_enabled=True, llm_mock_mode=False,
            llm_api_key='offline-stub', model_registry_enabled='false',
            llm_temperature=0, llm_top_p=1, llm_max_tokens=8192,
            llm_reasoning_split=True, llm_retry_attempts=1,
            llm_retry_backoff_seconds=0, llm_timeout_seconds=120)
        previous = sys.getprofile()

        def cancelled():
            with self.connection() as check:
                return bool(intent_requested(check, rid))

        def cancel():
            progress['phase'] = 'cancel_intent'
            self.assertEqual(len(phases), 1 if path == 'challenge' else 2)
            with self.connection() as stop:
                receipt = request_intent(stop, rid, reason='synthetic-last-review-stop')
                self.assertIsNotNone(receipt)
                stop.commit()
                self.assertTrue(intent_requested(stop, rid))
                intent = stop.execute('SELECT attempt_key,requested_at FROM general_run_cancel_intents '
                    'WHERE run_id=%s', (rid,)).fetchone()
                self.assertEqual(intent['attempt_key'], row['created_at'])
                stop_receipt.update(pid=stop.info.backend_pid, attempt_key=intent['attempt_key'],
                                    requested_at=intent['requested_at'])
            self.assertTrue(cancelled())

        def normal_response(payload, index):
            progress['phase'] = 'normal_response_' + str(index)
            if index == 1:
                return dict(content='', tool_calls=[dict(index=0,id='read',type='function',function=dict(
                    name='patient_record_read_original',arguments='{"page_no":1}'))]), 'tool_calls'
            self.assertEqual(index, 2)
            items = [(response, item) for message in payload['messages'] if message.get('role') == 'tool'
                for response in [json.loads(message['content'])]
                if response.get('tool') == 'patient_record_read_original'
                for item in response.get('items', []) if 'source' in item]
            self.assertTrue(items, 'second actual HTTP must contain delivered original')
            response, item = items[-1]
            normal.update(envelope=deepcopy(response), item=deepcopy(item),
                          source=deepcopy(item['source']), host_view=deepcopy(full_source(response,item['source'])))
            source = normal['source']
            self.assertEqual(response['general_run_id'], rid)
            self.assertEqual(response['version_id'], self.vid)
            self.assertEqual(response['encounter_id'], self.eid)
            self.assertEqual(response['parse_run_id'], binding['parse_run_id'])
            for key in ('source_ref','unit_id','start','end'):
                self.assertIn(key,source)
            draft = normal['draft'] = dict(encounter_ref=dict(encounter_id=self.eid,version_id=self.vid),
                facts=[dict(fact_id='last_review_fact',dimension='other',
                    record_refs=[dict(source_ref=source['source_ref'])])],
                issues=[dict(issue_id='I1',problem='合成对象需核对',trigger='合成范围',
                    reasoning='按合成规则检查',recommendation='人工查看',
                    fact_ids=['last_review_fact'],basis_refs=[])],notes=[],ledger=[],gaps=[])
            return dict(content=json.dumps(draft)), 'stop'

        def before_review(saved, count):
            progress['phase'] = 'before_review'
            normal['review_saved_items'] = deepcopy(saved)
            self.assertEqual(count, 0, 'last block is the only review request')
            self.assertEqual(len(saved), 1)
            self.assertEqual(len(accepted), 1, 'validator must accept actual delivered report first')
            self.assertEqual(accepted[0]['report']['facts'][0]['record_evidence_status'], 'verified')
            self.assertEqual(len(accepted[0]['report']['issues']), 1)
            if path == 'challenge':
                self.assertEqual(phases, [dict(name='challenge',parent='run_tool_runtime_agent',step_none=True)])
            else:
                self.assertEqual(phases, [dict(name='settle',parent='run_tool_runtime_agent',step_none=True),
                                         dict(name='challenge',parent='settle',step_none=True)])

        def observe(frame, event, arg):
            if event == 'return' and frame.f_code is RecordSkillInput.finish.__code__ and isinstance(arg, dict):
                reader = frame.f_locals['self']
                if (reader.run_id == rid and not frame.f_locals.get('preserve_previous')
                        and frame.f_locals.get('raw') == json.dumps(normal['draft'])):
                    progress['phase'] = 'accepted_finish'
                    normal['finish_result'] = deepcopy(arg)
                    self.assertEqual(arg['status'], 'success')
                    self.assertFalse(arg.get('repair_required'))
                    report = arg['output_object']
                    self.assertEqual(len(report['facts']), 1)
                    self.assertEqual(len(report['issues']), 1)
                    sources = {}
                    item = dict(report=deepcopy(report),delivery=deepcopy(reader.delivery.ranges),
                        context=deepcopy(reader.context),source=deepcopy(normal['source']),sources=sources)
                    accepted.append(item)
                    for ref in report['facts'][0]['record_refs']:
                        self.assertTrue(reader.delivery.allows(ref['source_ref'], ref['start'], ref['end']))
                        context, _, _ = contexts.receipt_context(reader.conn,rid,ref['source_ref'])
                        receipt = qa_evidence.lookup(reader.conn,context,ref['source_ref'])
                        sources[ref['source_ref']] = dict(context=deepcopy(context),receipt=deepcopy(receipt),
                                                        normalized_ref=deepcopy(ref))
                        self.assertIsNotNone(receipt,'server owner must resolve the actual source_ref')
                        for key,value in dict(general_run_id=rid,user_id=self.owner,
                                encounter_id=self.eid,version_id=self.vid,
                                parse_run_id=binding['parse_run_id'],document_id=binding['document_id']).items():
                            self.assertEqual(context[key],value)
                        self.assertEqual(receipt['qa_run_id'],context['qa_run_id'])
                        for key in (*SHARED_SOURCE_FIELDS,'source_ref','unit_id','start','end','representation'):
                            self.assertEqual(receipt[key],normal['host_view'][key])
                            self.assertEqual(ref[key],receipt[key])
                        for key in ('excerpt','content_hash','original_page_url','returned_to','upload_document_id'):
                            self.assertIn(key,receipt)
                            self.assertNotEqual(receipt[key],None)
                            self.assertNotEqual(receipt[key],'')
                            self.assertEqual(ref[key],receipt[key])
                        self.assertTrue(receipt['returned'])
                        self.assertTrue(receipt['citation_eligible'])
                        self.assertEqual(receipt['returned_to'],self.owner)
                        self.assertEqual(receipt['upload_document_id'],context['document_id'])
                        self.assertEqual(receipt['excerpt'],self.quote)
                        self.assertEqual(receipt['content_hash'],qa_evidence.digest(self.quote))
            if event == 'call' and frame.f_code in (ReportReview.challenge.__code__,ReportReview.settle.__code__):
                progress['phase'] = frame.f_code.co_name
                phases.append(dict(name=frame.f_code.co_name,parent=frame.f_back.f_code.co_name,
                                   step_none=frame.f_locals['self'].step is None))
            if event == 'return' and frame.f_code is runtime.run_tool_runtime_agent.__code__ and isinstance(arg,dict):
                progress['phase'] = 'runtime_return'
                returned['result'] = deepcopy(arg)
                self.assertEqual(frame.f_locals['run_id'], rid)
                ctx, host = frame.f_locals['run_tool_context'], frame.f_locals['host_conn']
                registry = frame.f_locals['dispatch_ctx'].knowledge_receipt_registry
                identities.update(run=ctx.run_id, user=ctx.user_id, context=deepcopy(ctx.encounter_context),
                    version=frame.f_locals['version_meta']['skill_version_id'],host_pid=host.info.backend_pid,
                    registry_run=registry.run_id,registry_request=registry.request_id)
                self.assertEqual(arg['status'], 'cancelled')
                self.assertIs(arg['trace']['cancelled'], True)
                self.assertIs(arg['patient_record_report_active'], True)
                self.assertEqual(arg['output_object']['material_coverage']['stop_reason'], 'cancelled')
                self.assertIs(arg['output_object']['material_coverage']['interrupted'], True)
                self.assertTrue(verify_submission(arg,run_id=rid,version_id=self.svid))
                returned.update(result=deepcopy(arg),original_seal_valid=True)
            if previous is not None:
                previous(frame,event,arg)

        wire = None
        receipt = dict(path=path,entrance=entrance,object=label,run_id=rid)
        try:
            with ExitStack() as stack:
                if case_folder:
                    stack.enter_context(patch.dict(os.environ, {'STREAM_CANCEL_EVIDENCE_DIR':case_folder}))
                wire, _ = stack.enter_context(_review_http_wire(self,config,normal_response,cancelled,cancel,
                    window='last_chunk',before_review=before_review))
                sys.setprofile(observe)
                try:
                    if entrance == 'stream':
                        with self.connection() as host:
                            def execute():
                                return tasks._execute_deep_agent(rid,execution_version,row['input_text'],
                                    row['bound_files_snapshot_json'],conn=host,run_user_id=self.owner)
                            streams._finish_streamed_execution(rid,execution_version,'deep_agent',execute,conn=host)
                    else:
                        tasks._run_task(rid,dict(skill_id=self.sid,input_text=row['input_text']),execution_version)
                finally:
                    sys.setprofile(previous)

            progress['phase'] = 'wire_and_runtime_assertions'
            self.assertEqual(wire['state']['normal_wire'],2)
            self.assertEqual(wire['state']['review_wire'],1)
            self.assertEqual(len(wire['wire']),3)
            self.assertEqual(wire['state']['wire_after_cancel'],0)
            self.assertEqual(wire['state']['callbacks_after_cancel'],0)
            self.assertEqual(wire['state']['review_callbacks'],1)
            self.assertEqual(wire['budget_owner_count'],1)
            self.assertEqual(len(wire['reservations']),3)
            # admit is a check, including the check inside reserve_attempt.
            # Count final HTTP sends and match their actual reserved budget.
            for sent,reserved in zip(wire['wire'],wire['reservations']):
                self.assertIn(sent['payload_sha256'],wire['admissions'])
                for key in ('payload_sha256','attempt','budget_owner'):
                    self.assertEqual(sent[key],reserved[key])
            self.assertEqual(wire['audit_calls'],3)
            self.assertEqual(wire['audit_prompt_tokens'],3000)
            self.assertEqual(wire['audit_usage'],[dict(prompt_tokens=1000,completion_tokens=100)]*3)
            result = returned['result']
            self.assertEqual(identities['run'],rid)
            self.assertEqual(identities['user'],self.owner)
            self.assertEqual(identities['context'],binding)
            self.assertEqual(identities['version'],self.svid)
            self.assertEqual(identities['registry_run'],rid)
            self.assertEqual(identities['registry_request'],rid)
            self.assertEqual(accepted[0]['context']['general_run_id'],rid)
            self.assertEqual(accepted[0]['context']['parse_run_id'],binding['parse_run_id'])
            report = result['output_object']
            refs = [ref for fact in report['facts'] for ref in fact['record_refs']]
            self.assertTrue(refs)
            self.assertTrue(all(f['record_evidence_status']=='verified' for f in report['facts']))
            prior_refs = accepted[0]['report']['facts'][0]['record_refs']
            self.assertTrue(all(ref in refs for ref in prior_refs),'accepted literal sources must survive cancellation')
            for ref in refs:
                for key in ('source_ref','page_no','unit_id','start','end','excerpt','content_hash',
                            'original_page_url','general_run_id','returned_to','encounter_id','version_id',
                            'parse_run_id','upload_document_id'):
                    self.assertIn(key,ref)
                    self.assertNotEqual(ref[key],None)
                    self.assertNotEqual(ref[key],'')
                    self.assertEqual(ref[key],accepted[0]['sources'][ref['source_ref']]['receipt'][key])
                self.assertEqual(ref['excerpt'],self.quote)
                self.assertEqual(ref['page_no'],1)
                self.assertEqual(ref['returned_to'],self.owner)
                self.assertEqual(ref['parse_run_id'],binding['parse_run_id'])
            progress['phase'] = 'fresh_db_read'
            with self.connection() as check:
                saved_row = check.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                events = check.execute('SELECT event_type,status FROM general_run_events WHERE run_id=%s '
                    'ORDER BY seq',(rid,)).fetchall()
                db_pid = check.info.backend_pid
            progress['phase'] = 'fresh_get_reads'
            detail,view,pids = self.http_reads(rid)
            saved = database.loads_json(saved_row['output_object_json'],None)
            receipt.update(path=path,entrance=entrance,object=label,run_id=rid,phases=phases,
                accepted=accepted,identities=identities,stop_intent=stop_receipt,wire=wire['wire'],
                admissions=wire['admissions'],reservations=wire['reservations'],state=wire['state'],
                budget_owner_count=wire['budget_owner_count'],audit_calls=wire['audit_calls'],
                audit_usage=wire['audit_usage'],runtime=result,original_seal_valid=True,
                row=dict(status=saved_row['status'],output=saved_row['output'],output_object=saved,
                         completion_state=saved_row['completion_state'],
                         completion_summary=database.loads_json(saved_row['completion_summary_json'],None)),
                events=events,detail=detail,result_view=view,read_pids=[db_pid,*pids])
            progress['phase'] = 'readback_assertions'
            self.assertEqual(saved_row['status'],'cancelled')
            self.assertEqual(saved_row['output'],result['output'])
            self.assertEqual(saved,report)
            self.assertEqual(saved_row['completion_state'],'incomplete')
            self.assertEqual(database.loads_json(saved_row['completion_summary_json'],{})['state'],'incomplete')
            self.assertNotIn('completed',[e['event_type'] for e in events])
            self.assertNotIn('success',[e['status'] for e in events])
            self.assertEqual(events[-1],dict(event_type='run_progress',status='cancelled'))
            self.assertEqual(detail['status'],'cancelled')
            assert_member_readback(self, detail, report)
            self.assertEqual(detail['result_completion']['state'],'incomplete')
            self.assertIs(detail['result_completion']['can_claim_clear'],False)
            self.assertTrue(detail['result_completion']['pending'])
            self.assertEqual(set(view),{'schema','source','header','state','editable'})
            self.assertEqual(view['schema'],'result_view/v1')
            for key,value in dict(run_id=rid,skill_id=self.sid,skill_version_id=self.svid,status='cancelled').items():
                self.assertEqual(view['header'][key],value)
            self.assertIsNone(view['source'])
            self.assertIsNone(view['state'])
            self.assertIs(view['editable'],False)
            self.assertEqual(len(set([db_pid,*pids])),3)
            self.assertNotIn(identities['host_pid'],[db_pid,*pids])
            progress['phase'] = 'late_success_candidate'
            from app.services.common_result_exit_service import submit_result
            candidate = normal['finish_result']
            candidate_before = deepcopy(candidate)
            self.assertEqual(candidate['status'],'success')
            self.assertFalse(verify_submission(candidate,run_id=rid,version_id=self.svid))
            self.assertEqual(candidate['output_object'],accepted[0]['report'])
            # This is the real pre-cancel finish output's first submission.
            # Never turn the cancelled runtime result into a success candidate.
            late = submit_result(candidate,run_id=rid,version=execution_version,
                                 original_input=row['input_text'])
            self.assertEqual(candidate,candidate_before)
            self.assertEqual(late['status'],'success')
            self.assertTrue(verify_submission(late,run_id=rid,version_id=self.svid))
            late_refs = [ref for fact in late['output_object']['facts'] for ref in fact['record_refs']]
            self.assertEqual(late_refs,prior_refs)
            def snapshot():
                with self.connection() as check:
                    current = check.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                    history = check.execute('SELECT * FROM general_run_events WHERE run_id=%s ORDER BY seq',
                                            (rid,)).fetchall()
                    return current,history
            before_late = snapshot()
            progress['phase'] = 'late_success_writer'
            with self.connection() as writer:
                streams._update_run_success(rid,late,runtime_mode='deep_agent',conn=writer)
                writer.commit()
            self.assertEqual(snapshot(),before_late)
            progress['phase'] = 'late_failure_writer'
            streams._update_run_failed(rid,error_text='synthetic-late-failure',runtime_mode='deep_agent')
            self.assertEqual(snapshot(),before_late)
            after_detail,after_view,after_pids = self.http_reads(rid)
            self.assertEqual(after_detail,detail)
            self.assertEqual(after_view,view)
            receipt['late_writer'] = dict(candidate_origin='same_run_real_finish_before_cancel',
                candidate_original_status=candidate['status'],candidate_original_submission_present=False,
                first_submission_seal_valid=True,submitted_status=late['status'],sources=late_refs,
                success_owner='skill_run_service._update_run_success',
                failure_owner='skill_run_service._update_run_failed',
                full_row_unchanged=True,all_events_unchanged=True,
                detail_full_payload_unchanged=True,result_view_full_payload_unchanged=True,
                read_pids=after_pids)
            progress['phase'] = 'passed'
        except BaseException as exc:
            receipt['error'] = dict(phase=progress['phase'],type=type(exc).__name__,message=str(exc))
            raise
        finally:
            receipt.update(observation_phase=progress['phase'],source_observation=normal,
                accepted=accepted,phases=phases,identities=identities,stop_intent=stop_receipt,
                runtime=returned.get('result'),original_seal_valid=returned.get('original_seal_valid',False),
                execution_version_sha256=hashlib.sha256(json.dumps(execution_version,sort_keys=True).encode()).hexdigest(),
                launch_snapshot=launch_snapshot)
            if wire is not None:
                receipt.update({key:wire[key] for key in ('wire','admissions','reservations','state',
                    'budget_owner_count','audit_calls','audit_prompt_tokens','audit_usage',
                    'phase','cancel_observation_error') if key in wire})
                if 'error' in wire:
                    receipt['wire_error'] = wire['error']
            with patch.dict(os.environ,{'STREAM_CANCEL_EVIDENCE_DIR':case_folder} if case_folder else {}):
                self._pg.evidence('last-review-result',receipt)

    def test_first_settle_last_review_cancel_preserves_stream(self):
        self._run_last_review_cancel_case('settle','stream','用药对象甲')

    def test_first_settle_last_review_cancel_preserves_queued(self):
        self._run_last_review_cancel_case('settle','queued','用药对象甲')


if __name__ == '__main__':
    unittest.main()
