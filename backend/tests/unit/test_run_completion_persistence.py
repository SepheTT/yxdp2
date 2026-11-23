"""Persisted completion: one Python authority before COUNT and pagination."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import uuid
import unittest
from unittest.mock import patch
from pathlib import Path
from app.services.check_result_completion import derive
from app.services.general_run_persistence import execute_run_write, project_completion
from tests.unit import test_skill_run_controls_pg as fixture


class CompletionPersistencePG(unittest.TestCase):
    setUpClass=classmethod(fixture.RunControlsPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.RunControlsPG.tearDownClass.__func__)
    connection=fixture.RunControlsPG.connection
    setUp=fixture.RunControlsPG.setUp
    def update(self, query, args=()):
        with self.connection() as conn:
            execute_run_write(conn, query, args or (self.rid,))

    def persisted(self, conn, values, *, with_status):
        status, values = (values[0], values[1:]) if with_status else ('success', values)
        report, trace, snapshot = [*values, '{}', '{}'][:3]
        rid = uuid.uuid4().hex
        execute_run_write(conn, '''INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,
            created_at,output_object_json,trace_json,skill_version_snapshot_json)
            VALUES(%s,%s,%s,'synthetic',%s,'fixture',%s,%s,%s)''',
            (rid,self.sid,self.owner,status,report,trace,snapshot))
        return conn.execute('SELECT completion_state AS state FROM general_runs WHERE run_id=%s',(rid,)).fetchone()

    def test_three_historical_fixtures_match_persisted_detail_and_message(self):
        from app.services.check_result_completion import for_saved_run
        cases=json.loads((Path(__file__).parents[1]/'fixtures/runtime_limit_history.json').read_text())
        with self.connection() as conn:
            for case in cases:
                with self.subTest(run_id=case['run_id']):
                    value=self.persisted(conn, (case['status'], json.dumps(case['output_object']), json.dumps(case['trace']), json.dumps(case['skill_version_snapshot'])), with_status=True)
                    c=for_saved_run(case)
                    self.assertEqual(value['state'],c['state'])
                    self.assertEqual(c['state'],'incomplete')
                    self.assertEqual(c['runtime_limits']['message'],case['expected_message'])

    def test_additional_statistics_queries_accept_existing_empty_lifecycles(self):
        from datetime import datetime,timezone
        from app.services.execution_budget_audit_service import additional_limit_rows
        with self.connection() as conn:
            self.assertEqual(additional_limit_rows(conn,since=datetime.now(timezone.utc)),[])

    def test_persisted_state_matches_negative_evidence_and_known_denominators(self):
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
                    result=self.persisted(conn, (status, json.dumps(report)), with_status=True)
                    self.assertEqual(result['state'],derive(report,status=status)['state'])

    def test_second_page_and_total_apply_completion_and_acl_before_paging(self):
        complete=dict(encounter_ref=dict(encounter_id='synthetic',version_id='v'),facts=[],issues=[],ledger_status='not_applicable',ledger=[],gaps=[])
        incomplete={**complete,'gaps':[dict(code='coverage_incomplete',detail_origin='model',detail='合成未查项')]}
        incomplete_ids=[]
        with self.connection() as conn:
            for index in range(1,7):
                rid=uuid.uuid4().hex
                if index in (1,3,5):incomplete_ids.append(rid)
                execute_run_write(conn, '''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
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
                    value = self.persisted(conn, (json.dumps(report),), with_status=False)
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
                    value = self.persisted(conn, (json.dumps(current), json.dumps(trace)), with_status=False)
                    self.assertEqual(value['state'],state)
                    self.assertEqual(value['state'],projected['state'])
                    self.assertEqual(current['analysis_completion'],'completed')
                    self.assertEqual((current,trace),before)

    def test_limit_code_filter_normalizes_legacy_code_before_count(self):
        self.update("UPDATE general_runs SET trace_json=%s WHERE run_id=%s",(json.dumps(dict(
            agent_trace=dict(steps=[dict(tool='tool_loop_finalize',reason='report_output_truncated')]))),self.rid))
        response=self.client.get('/api/v1/skill-runs',params=dict(skill_id=self.sid,limit_code='output_cap',page_size=1))
        self.assertEqual(response.status_code, 403)
        fixture.RunControlsPG.set_actor(self, self.admin, 'admin')
        response = self.client.get('/api/v1/skill-runs', params=dict(skill_id=self.sid, limit_code='output_cap', page_size=1))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['data']['total'], 1)
        self.assertEqual(response.json()['data']['items'][0]['result_completion']['limit_codes'], ['output_cap'])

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
                self.assertEqual(data['items'][0]['result_completion']['state'], project_completion(dict(
                    status='success', output_object_json=json.dumps(report), trace_json=json.dumps(dict(
                        agent_trace=agent, runtime_limits=dict(result_completion=completed)))))[0])
                self.assertNotIn('runtime_limits_error', data['items'][0])
                self.assertEqual(detail.status_code, 200, detail.text)
                value = detail.json()['data']
                self.assertEqual(value['status'], 'success')
                self.assertEqual(value['result_completion']['state'], completed['state'])
                self.assertNotIn('runtime_limits_error', value)
                self.assertEqual(value['analysis_result']['output_object'], report)
                self.assertNotIn('trace', value)
                self.assertNotIn('PRIVATE_MATERIAL', detail.text)

    def test_every_status_and_source_update_refreshes_atomically(self):
        from app.services.general_run_persistence import fetch_one_run_write
        from app.services.check_result_completion import for_saved_run
        report = dict(schema_version='check_items/v1', table_ref='synthetic',
            items=[dict(object_id='o', check_id='c', conclusion_code='manual_required')],
            completion=dict(expected_pairs=1, host_missing_pairs=0, status='complete'))
        with self.connection() as conn:
            for state in ('queued','running','success','failed','cancelled','retrying','blocked'):
                result = fetch_one_run_write(conn, '''UPDATE general_runs SET status=%s,
                    output_object_json=%s WHERE run_id=%s RETURNING run_id,status''',
                    (state,json.dumps(report),self.rid))
                self.assertEqual(result['status'],state)
                row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
                self.assertEqual(row['completion_state'],for_saved_run(dict(row))['state'])
            # No winning row means no projection write; source + projection rollback together.
            self.assertIsNone(fetch_one_run_write(conn,
                "UPDATE general_runs SET status='success' WHERE run_id=%s AND status='running' RETURNING run_id",(self.rid,)))
            conn.rollback()
        with self.connection() as conn:
            row = conn.execute('SELECT status,completion_state FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
            self.assertEqual(row['status'],'success')
            self.assertIsNone(row['completion_state'])

    def test_backfill_idempotent_unknown_and_only_new_columns_change(self):
        from scripts.ops.backfill_run_completion import backfill
        with self.connection() as conn:
            before = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
            self.assertIsNone(before['completion_state'])
        response = self.client.get('/api/v1/skill-runs',params=dict(skill_id=self.sid,completion='coverage_unknown'))
        self.assertEqual(response.json()['data']['items'][0]['result_completion']['label'],'未知')
        with self.connection() as conn:
            result = backfill(conn,batch_size=1,max_batches=1)
            self.assertEqual(result['processed'],1)
            after = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
            for key in before.keys() - {'completion_state','limit_codes','completion_summary_json'}:
                self.assertEqual(before[key],after[key],key)
            backfill(conn,batch_size=1)
            self.assertEqual(backfill(conn,batch_size=1)['processed'],0)
            self.assertEqual(conn.execute('SELECT completion_state FROM general_runs WHERE run_id=%s',
                (self.rid,)).fetchone()['completion_state'],'coverage_unknown')

    def test_projection_error_clears_previous_complete_without_failing_write(self):
        self.update("UPDATE general_runs SET status='running' WHERE run_id=%s")
        with patch('app.services.check_result_completion.for_saved_run',side_effect=RuntimeError('PRIVATE_MATERIAL')):
            self.update("UPDATE general_runs SET status='success' WHERE run_id=%s")
        with self.connection() as conn:
            row=conn.execute('SELECT completion_state,completion_summary_json FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
        self.assertEqual(row['completion_state'],'coverage_unknown')
        self.assertNotIn('PRIVATE_MATERIAL',row['completion_summary_json'])

    def test_count_and_page_plans_do_not_touch_large_json(self):
        from app.services.skill_run_router_service import _run_list_where, RUN_LIST_FROM
        with self.connection() as conn:
            where,params = _run_list_where(conn,user_id=self.admin,role='admin',department='synthetic-dept',
                completion='incomplete',limit_code='time_cap')
            plan = conn.execute('EXPLAIN (FORMAT JSON, VERBOSE) SELECT count(*) '+RUN_LIST_FROM+where,params).fetchone()
            serialized=json.dumps(plan)
            for forbidden in ('::jsonb','jsonb_array_elements','output_object_json','trace_json','agent_trace_json','skill_version_snapshot_json'):
                self.assertNotIn(forbidden,serialized)
            self.assertIn('completion_state',serialized)
            self.assertIn('limit_codes',serialized)

    def test_batch_write_refreshes_every_winner(self):
        from app.services.general_run_persistence import fetch_one_run_write
        with self.connection() as conn:
            second=uuid.uuid4().hex
            execute_run_write(conn, "INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,created_at) VALUES(%s,%s,%s,'synthetic','queued','fixture')",(second,self.sid,self.owner))
            fetch_one_run_write(conn,"UPDATE general_runs SET status='cancelled' WHERE skill_id=%s RETURNING run_id",(self.sid,))
            rows=conn.execute('SELECT completion_state FROM general_runs WHERE skill_id=%s',(self.sid,)).fetchall()
            self.assertEqual(len(rows),2)
            self.assertEqual({r['completion_state'] for r in rows},{'incomplete'})

    def test_backfill_skips_locked_run_then_uses_latest_committed_source(self):
        from scripts.ops.backfill_run_completion import backfill
        with self.connection() as writer:
            writer.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(self.rid,))
            with self.connection() as worker:
                backfill(worker,batch_size=2)
                self.assertIsNone(worker.execute('SELECT completion_state FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()['completion_state'])
        with self.connection() as worker:
            backfill(worker,batch_size=2)
            self.assertEqual(worker.execute('SELECT completion_state FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()['completion_state'],'incomplete')

    def test_schema_install_is_repeatable_and_indexes_are_valid(self):
        from scripts.ops.backfill_run_completion import install_schema
        with self.connection() as conn:
            conn.autocommit=True
            conn.execute('DROP INDEX idx_general_runs_completion')
            install_schema(conn)
            install_schema(conn)
            rows=conn.execute("SELECT indisvalid FROM pg_index WHERE indexrelid IN (to_regclass('idx_general_runs_completion'),to_regclass('idx_general_runs_limit_codes'))").fetchall()
            self.assertEqual(len(rows),2)
            self.assertTrue(all(row['indisvalid'] for row in rows))


class WriteBoundaryAudit(unittest.TestCase):
    def test_all_production_source_writes_use_explicit_projection_boundary(self):
        """Guard every discovered writer, including conditional and batch updates."""
        import ast,re
        root=Path(__file__).parents[2]/'app'
        missed=[]
        for path in root.rglob('*.py'):
            if path.name=='general_run_persistence.py':continue
            tree=ast.parse(path.read_text())
            adapted = {a.asname for n in tree.body if isinstance(n,ast.ImportFrom) and
                n.module=='app.services.general_run_persistence' for a in n.names}
            for node in ast.walk(tree):
                if not isinstance(node,ast.Call):continue
                name=ast.unparse(node.func)
                if name not in ('execute','fetch_one','fetch_all','conn.execute') or name in adapted:continue
                index=0 if name=='conn.execute' else 1
                if len(node.args)<=index:continue
                sql=ast.unparse(node.args[index]).replace('\\n',' ')
                if not re.search(r'(UPDATE\s+general_runs\s+SET|INSERT\s+INTO\s+general_runs)',sql,re.I):continue
                assignments=re.split(r'\bWHERE\b',sql,flags=re.I)[0]
                if re.search(r'INSERT\s+INTO',sql,re.I) or re.search(
                    r'\b(status|output_object_json|trace_json|agent_trace_json|skill_version_snapshot_json)\s*=',assignments):
                    missed.append(f'{path.relative_to(root)}:{node.lineno}')
        self.assertEqual(missed,[])
