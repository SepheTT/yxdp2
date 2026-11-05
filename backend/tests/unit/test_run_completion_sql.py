"""Real PG predicates: the same filter constrains both COUNT and page selection."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import uuid
import unittest
from unittest.mock import patch
from pathlib import Path
from app.services.check_result_completion import derive
from app.services.run_completion_sql import completion_state_sql
from tests.unit import test_skill_run_controls_pg as fixture


class CompletionQueryPG(unittest.TestCase):
    setUpClass=classmethod(fixture.RunControlsPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.RunControlsPG.tearDownClass.__func__)
    connection=fixture.RunControlsPG.connection
    setUp=fixture.RunControlsPG.setUp
    update=fixture.RunControlsPG.update

    def test_three_historical_fixtures_match_sql_detail_and_message(self):
        from app.services.check_result_completion import for_saved_run
        cases=json.loads((Path(__file__).parents[1]/'fixtures/runtime_limit_history.json').read_text())
        with self.connection() as conn:
            for case in cases:
                with self.subTest(run_id=case['run_id']):
                    value=conn.execute('''WITH gr AS (SELECT %s::text status,%s::text output_object_json,
                        %s::text trace_json,%s::text skill_version_snapshot_json,'{}'::text agent_trace_json)
                        SELECT '''+completion_state_sql()+' AS state FROM gr',(case['status'],
                        json.dumps(case['output_object']),json.dumps(case['trace']),json.dumps(case['skill_version_snapshot']))).fetchone()
                    c=for_saved_run(case)
                    self.assertEqual(value['state'],c['state'])
                    self.assertEqual(c['state'],'incomplete')
                    self.assertEqual(c['runtime_limits']['message'],case['expected_message'])

    def test_additional_statistics_queries_accept_existing_empty_lifecycles(self):
        from datetime import datetime,timezone
        from app.services.execution_budget_audit_service import additional_limit_rows
        with self.connection() as conn:
            self.assertEqual(additional_limit_rows(conn,since=datetime.now(timezone.utc)),[])

    def test_sql_matches_negative_evidence_and_known_denominators(self):
        question = dict(encounter_ref=dict(encounter_id='synthetic',version_id='v'),facts=[],issues=[],ledger_status='not_applicable',ledger=[],gaps=[],
            material_coverage=dict(ledger_mode='not_applicable',question_scoped=True,
                expected_count=12,delivered_count=12,pending_count=0))
        incomplete = {**question,'gaps':[dict(code='coverage_incomplete',detail_origin='model',detail='合成未查项')],
            'material_coverage':{**question['material_coverage'],'delivered_count':0,'pending_count':12,'stop_reason':'findings_complete'}}
        table = dict(schema_version='check_items/v1',table_ref='synthetic',
            items=[dict(object_id='o',check_id='c',conclusion_code='manual_required')],
            completion=dict(expected_pairs=1,host_missing_pairs=0,status='complete',stop_reason='time_cap'))
        missing={**table,'items':[dict(object_id='o',check_id='c',origin='host_missing',conclusion_code='not_checked')]}
        malformed={**table,'completion':dict(expected_pairs='unknown')}
        navigation={**question,'material_coverage':{**question['material_coverage'],
            'delivered_count':0,'pending_count':12,'required_expected_count':0,
            'required_delivered_count':0,'required_pending_count':0,'required_expected_complete':True}}
        required_missing={**navigation,'material_coverage':{**navigation['material_coverage'],
            'required_expected_count':2,'required_pending_count':2}}
        malformed_required={**navigation,'material_coverage':{**navigation['material_coverage'],
            'required_expected_count':'unknown'}}
        model_gap={**navigation,'gaps':incomplete['gaps']}
        with self.connection() as conn:
            for report,status in [(question,'success'),(incomplete,'success'),(table,'success'),
                    (missing,'success'),(malformed,'success'),(navigation,'success'),
                    (required_missing,'success'),(malformed_required,'success'),(model_gap,'success'),
                    ({},'success'),({},'failed'),({},'running')]:
                with self.subTest(report=report,status=status):
                    result=conn.execute('''WITH gr AS (SELECT %s::text status,%s::text output_object_json,
                        '{}'::text trace_json,'{}'::text skill_version_snapshot_json,'{}'::text agent_trace_json)
                        SELECT '''+completion_state_sql()+ ' AS state FROM gr',(status,json.dumps(report))).fetchone()
                    self.assertEqual(result['state'],derive(report,status=status)['state'])

    def test_second_page_and_total_apply_completion_and_acl_before_paging(self):
        complete=dict(encounter_ref=dict(encounter_id='synthetic',version_id='v'),facts=[],issues=[],ledger_status='not_applicable',ledger=[],gaps=[])
        incomplete={**complete,'gaps':[dict(code='coverage_incomplete',detail_origin='model',detail='合成未查项')]}
        incomplete_ids=[]
        with self.connection() as conn:
            for index in range(1,7):
                rid=uuid.uuid4().hex
                if index in (1,3,5):incomplete_ids.append(rid)
                conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
                    created_at,visibility_scope,run_purpose,output_object_json) VALUES(%s,%s,%s,%s,'合成输入',
                    'success',%s,'user','production_review',%s)''',
                    (rid,self.sid,self.vid,self.other if index==6 else self.owner,
                        f'2026-11-04T00:00:0{index}Z',json.dumps(incomplete if index%2 or index==6 else complete)))
        response=self.client.get('/api/v1/skill-runs',params=dict(skill_id=self.sid,
            completion='success_incomplete',page=2,page_size=2))
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()['data']
        self.assertEqual(data['total'],3)
        self.assertEqual([row['run_id'] for row in data['items']],[incomplete_ids[0]])
        self.assertEqual(data['items'][0]['result_completion']['state'],'incomplete')

    def test_repeat_stop_full_and_missing_table_ledgers_match_saved_projection(self):
        from app.services.check_result_completion import for_saved_run
        from tests.unit.test_table_check_items import TableItems
        with self.connection() as conn:
            for full in (True, False):
                with self.subTest(full=full):
                    f = TableItems(); f.setUp()
                    rows = [f.row(), f.row('c1', basis=[])]
                    if full:
                        rows.append(f.row('c2'))
                    f.append(rows)
                    report = f.finish('tool_call_repeated')['output_object']
                    value = conn.execute('''WITH gr AS (SELECT 'success'::text status,%s::text output_object_json,
                        '{}'::text trace_json,'{}'::text skill_version_snapshot_json,'{}'::text agent_trace_json)
                        SELECT ''' + completion_state_sql() + ' AS state FROM gr', (json.dumps(report),)).fetchone()
                    completion = for_saved_run(dict(status='success', output_object=report))
                    self.assertEqual(value['state'], 'complete' if full else 'incomplete')
                    self.assertEqual(value['state'], completion['state'])
                    self.assertEqual(completion['manual_count'], 1)

    def test_question_count_gap_matches_current_and_saved_views_without_hiding_real_gaps(self):
        from app.services.check_result_completion import for_saved_run
        from app.services.runtime_limit_visibility import hit
        report = dict(encounter_ref=dict(encounter_id='synthetic',version_id='v'),facts=[],issues=[],
            ledger=[],ledger_status='not_applicable',gaps=[],analysis_completion='completed',
            material_coverage=dict(ledger_mode='not_applicable',question_scoped=True,
                expected_count=12,delivered_count=0,pending_count=12,stop_reason='findings_complete'))
        cases = [(report,{},'coverage_unknown')]
        for state in ('complete','incomplete','coverage_unknown'):
            cases.append((report,dict(runtime_limits=dict(result_completion=dict(state=state),hits=[])),
                'coverage_unknown'))
        cases.append((report,dict(runtime_limits=dict(result_completion=dict(state='complete'),
            hits=[hit('time_cap',effect='incomplete')])), 'incomplete'))
        question_delivered = {**report,'material_coverage':{**report['material_coverage'],
            'delivered_count':12,'pending_count':0}}
        ledger_delivered = {**question_delivered,'ledger_status':'complete',
            'ledger':[dict(entry_id='synthetic-entry',verdict='not_applicable')],
            'material_coverage':{**question_delivered['material_coverage'],
                'ledger_mode':'medication_entries','question_scoped':False,'expected_complete':True}}
        # Actual enforced gaps outrank a cached complete in either mode, even
        # with no count gap. Shadow hits, recovered reads and organize remain
        # independent controls; neither one makes execution incomplete.
        for current, baseline in ((report,'coverage_unknown'),(question_delivered,'complete'),
                (ledger_delivered,'complete')):
            for envelope in ({},dict(visibility_version=1)):
                for entry, state in ((hit('time_cap',effect='incomplete'),'incomplete'),
                        (hit('time_cap',effect='incomplete',enforced=False),baseline),
                        (hit('time_cap',effect='continued'),baseline),
                        (hit('time_cap',effect='incomplete',phase='organize'),baseline)):
                    cases.append((current,dict(runtime_limits={**envelope,
                        'result_completion':dict(state='complete'),'hits':[entry]}),state))
        cases.append(({**report,'gaps':[dict(code='coverage_incomplete',detail_origin='model',detail='合成未查范围')]},
            {},'incomplete'))
        cases.append(({**report,'ledger_status':'partial','material_coverage':{**report['material_coverage'],
            'ledger_mode':'medication_entries','question_scoped':False}}, {},'incomplete'))
        with self.connection() as conn:
            for current,trace,state in cases:
                with self.subTest(expected=state,trace=trace):
                    before = deepcopy((current,trace))
                    row = dict(status='success',output_object=current,trace=trace)
                    projected = for_saved_run(row)
                    self.assertEqual(projected['state'],state)
                    value = conn.execute('''WITH gr AS (SELECT 'success'::text status,%s::text output_object_json,
                        %s::text trace_json,'{}'::text skill_version_snapshot_json,'{}'::text agent_trace_json)
                        SELECT '''+completion_state_sql()+' AS state FROM gr',
                        (json.dumps(current),json.dumps(trace))).fetchone()
                    self.assertEqual(value['state'],state)
                    self.assertEqual(value['state'],projected['state'])
                    self.assertEqual(current['analysis_completion'],'completed')
                    self.assertEqual((current,trace),before)

    def test_limit_code_filter_normalizes_legacy_code_before_count(self):
        self.update("UPDATE general_runs SET trace_json=%s WHERE run_id=%s",(json.dumps(dict(
            agent_trace=dict(steps=[dict(tool='tool_loop_finalize',reason='report_output_truncated')]))),self.rid))
        response=self.client.get('/api/v1/skill-runs',params=dict(skill_id=self.sid,limit_code='output_cap',page_size=1))
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['data']['total'],1)
        self.assertEqual(response.json()['data']['items'][0]['result_completion']['limit_codes'],['output_cap'])

    def test_projection_failure_keeps_list_total_detail_body_and_saved_completion(self):
        ledger = dict(schema_version='check_items/v1', table_ref='synthetic', items=[dict(object_id='o', check_id='c')],
            completion=dict(expected_pairs=1, host_missing_pairs=0, status='complete'))
        completed = derive(ledger, status='success')
        # A legacy presentation with its saved completion; do not bypass the
        # independent check_items seal gate merely to test optional telemetry.
        report = dict(schema_version='synthetic', text='合成已保存正文')
        for agent in (None, dict(steps=[dict(tool='kept')])):
            with self.subTest(agent=bool(agent)):
                self.update('UPDATE general_runs SET output_object_json=%s,trace_json=%s WHERE run_id=%s',
                    (json.dumps(report), json.dumps(dict(agent_trace=agent,
                        runtime_limits=dict(result_completion=completed))), self.rid))
                with patch('app.services.runtime_limit_visibility.build_visibility', side_effect=RuntimeError('PRIVATE_MATERIAL')):
                    listed = self.client.get('/api/v1/skill-runs', params=dict(skill_id=self.sid))
                    detail = self.client.get('/api/v1/skill-runs/'+self.rid)
                self.assertEqual(listed.status_code, 200, listed.text)
                data = listed.json()['data']
                self.assertEqual(data['total'], 1)
                self.assertEqual(data['items'][0]['status'], 'success')
                self.assertEqual(data['items'][0]['result_completion']['state'], completed['state'])
                self.assertIn('runtime_limits_error', data['items'][0])
                self.assertEqual(detail.status_code, 200, detail.text)
                value = detail.json()['data']
                self.assertEqual(value['status'], 'success')
                self.assertEqual(value['result_completion']['state'], completed['state'])
                self.assertIn('runtime_limits_error', value)
                self.assertEqual(value['analysis_result']['output_object'], report)
                self.assertEqual(value['trace'], agent)
                self.assertNotIn('PRIVATE_MATERIAL', detail.text)
