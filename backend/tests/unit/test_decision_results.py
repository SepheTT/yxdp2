"""PR5: host projections and persistent review, isolated DB and fake model only."""
from tests.support import test_env  # noqa: F401
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch
from docx import Document
from openpyxl import load_workbook
from tests.unit import test_decision_runtime as runtime_fixture
from tests.unit.test_decision_runtime import DecisionSession, sources, b_facts
from app.services.common_result_exit_service import submit_result
from app.services import batch_check_service as batch, general_task_service as tasks
from app.services import skill_result_view_service as views
from app.services.decision_result_presentation import decision_xlsx
from app.services.decision_review_service import mark_review
from app.services.batch_report_service import generate_decision_document


class DecisionPresentationPG(TestCase):
    fixture = runtime_fixture.DecisionBatchPG.fixture
    setUpClass = classmethod(runtime_fixture.DecisionBatchPG.setUpClass.__func__)
    tearDownClass = classmethod(runtime_fixture.DecisionBatchPG.tearDownClass.__func__)
    connection = runtime_fixture.DecisionBatchPG.connection
    client = runtime_fixture.DecisionBatchPG.client
    upload = runtime_fixture.DecisionBatchPG.upload
    encounter = runtime_fixture.DecisionBatchPG.encounter
    readable = runtime_fixture.DecisionBatchPG.readable
    raw = runtime_fixture.DecisionBatchPG.raw
    freeze = runtime_fixture.DecisionBatchPG.freeze
    rows = runtime_fixture.DecisionBatchPG.rows

    def setUp(self):
        runtime_fixture.DecisionBatchPG.setUp(self)
        shape = dict(kind='row', conclusion=dict(label='结论', options=['甲级','乙级','丙级']), fields=[dict(key='score',label='暂得分',type='text')])
        with self.connection() as conn:
            schema = json.loads(self.version['output_schema_json']); schema['author_shape'] = shape
            conn.execute('UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s', (json.dumps(schema), self.svid))
        from app.services import general_workflow_v2_service as v2
        from app.services.encounter_batch_workflow import fixed_batch_definition
        self.version['output_schema_json'] = json.dumps(schema)
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn, parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version), user_id=self.owner, is_admin=False, freeze_dependencies=True)
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (json.dumps(self.definition), self.wrapper_id))
        self.freeze()
        called = []
        def runtime(run_id, version, text, *args, **kw):
            called.append(1)
            if len(called) == 3: raise RuntimeError('合成未完成')
            from app.services.patient_record_run_context import start_run_context
            context, _, _ = start_run_context(kw['conn'], run_id)
            session = DecisionSession(version, run_id=run_id, original_text='合成材料')
            facts = sources(b_facts(copies=2))
            if len(called) == 2:
                # A verified absence completes collection but needs judgement;
                # omitting the fact now correctly leaves the PR2 run unfinished.
                facts['first_note'] = dict(status='absent', sources=[dict(source_ref='run_input')])
            session.submit(dict(inputs=facts))
            return submit_result(dict(status='success', output='## 用药说明\n这是补充内容 [[source:run_input]]\n## 后续建议\n请继续随访', artifacts=[],
                output_object=dict(schema_version='decision_record/v1', encounter_ref={k:context[k] for k in ('encounter_id','version_id')})),
                version=version, run_id=run_id, original_input=text, decision_session=session)
        self.runtime = runtime
        with patch.object(tasks, '_execute_deep_agent', side_effect=runtime):
            batch.execute_iteration(self.ctx)

    def review(self, conn, parent, index, **kwargs):
        rows, _ = views.batch_rows(conn, parent, user_id=self.owner, role='member')
        digest = rows[index].get('review_hash', '')
        return mark_review(conn, parent, index, result_hash=kwargs.pop('result_hash', digest), **kwargs)

    def test_host_view_counts_filters_and_supplement_sections_keep_sources(self):
        with self.connection() as conn:
            v = views.batch_view(conn, self.parent, user_id=self.owner, role='member')
            self.assertEqual((v['decision_projection']['completed'], v['decision_projection']['manual'], v['decision_projection']['unfinished']), (2,1,1))
            self.assertEqual(views.batch_status(conn, self.parent, user_id=self.owner, role='member')['state'], 'processing')
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (self.parent,))
            facts = views.batch_status(conn, self.parent, user_id=self.owner, role='member')
            self.assertEqual(facts['has_issues'], bool(v['display_counts']['problem']))
            self.assertTrue(facts['has_issues'])
            self.assertTrue(facts['needs_manual'])
            self.assertEqual(facts['state'], 'incomplete')
            self.assertEqual(len(views.batch_view(conn,self.parent,user_id=self.owner,role='member',display='待人工判断')['rows']),1)
            self.assertEqual(len(views.batch_view(conn,self.parent,user_id=self.owner,role='member',display='未完成')['rows']),1)
            self.assertEqual(len(views.batch_view(conn,self.parent,user_id=self.owner,role='member',problem='copy_check')['rows']),2)
            self.assertTrue(all(not r.get('reviewed') for r in v['rows']))
            child = v['rows'][0]['child_run_id']
            single = views.run_view(conn,child,user_id=self.owner,role='member')
            self.assertIn('decision',single)
            self.assertEqual([s['title'] for s in single['supplementary_sections']],['用药说明','后续建议'])
            ref = single['supplementary_sections'][0]['sources'][0]
            self.assertEqual(single['refs'][ref]['quote'],'合成材料')
            self.assertEqual(single['fields'][0]['value'],str(single['decision']['calculations']['score']))

    def test_review_requires_open_and_persists_then_edits_invalidate(self):
        from app.services.author_result_edits import record_edit
        with self.connection() as conn:
            with self.assertRaisesRegex(views.ResultViewError,'review_open_required'):
                self.review(conn,self.parent,0,user_id=self.owner,role='member',stage='complete')
            with self.assertRaisesRegex(views.ResultViewError,'access_denied'):
                self.review(conn,self.parent,0,user_id=self.other,role='member',stage='opened')
            self.review(conn,self.parent,0,user_id=self.owner,role='member',stage='opened')
            self.assertFalse(views.batch_view(conn,self.parent,user_id=self.owner,role='member')['rows'][0]['reviewed'])
            self.assertTrue(self.review(conn,self.parent,0,user_id=self.owner,role='member',stage='complete')['reviewed'])
        with self.connection() as conn:
            v=views.batch_view(conn,self.parent,user_id=self.owner,role='member'); row=v['rows'][0]
            self.assertTrue(row['reviewed'])
            record_edit(conn,run_id=row['child_run_id'],user_id=self.owner,role='member',path='conclusion',value='丙级',reason='人工确认',expected_revision=0,request_id='r5-'+self.parent)
            conn.commit()
        with self.connection() as conn:
            v=views.batch_view(conn,self.parent,user_id=self.owner,role='member')
            self.assertFalse(v['rows'][0]['reviewed']); self.assertEqual(v['rows'][0]['display'],'丙级')
            self.assertEqual(v['rows'][0]['decision']['conclusion']['label'],'甲级')
            self.assertEqual(v['decision_projection']['conclusions']['c']['count'],1)
            self.assertEqual(batch.summary(conn,self.parent,user_id=self.owner)['decision_projection'],v['decision_projection'])

    def test_export_includes_scores_issues_manual_reason_and_filter(self):
        with self.connection() as conn:
            v=views.batch_view(conn,self.parent,user_id=self.owner,role='member',display='待人工判断')
            data=decision_xlsx(v['rows'])
        sheet=load_workbook(BytesIO(data)).active
        header=[c.value for c in sheet[1]]
        for label in ['结论','暂得分','复制雷同','待人工原因','核对状态','系统原结论']: self.assertIn(label,header)
        self.assertEqual(sheet.max_row,2)
        self.assertEqual(sheet.cell(2,header.index('结论')+1).value,'待人工判断')
        self.assertTrue(sheet.cell(2,header.index('待人工原因')+1).value)

    def test_word_tables_are_host_owned_even_if_explanation_has_fake_numbers(self):
        with self.connection() as conn:
            p=batch.summary(conn,self.parent,user_id=self.owner)['decision_projection']
        with patch.object(tasks,'_call_llm_with_tools',return_value=dict(content='解释文字：模型误写 999 份',model_name='fake')) as fake:
            data,name=generate_decision_document(self.parent,p,'解释原因')
        self.assertEqual(name,'fake');self.assertEqual(fake.call_args.args[1],[])
        self.assertIn('"total": 3',fake.call_args.args[0][1]['content'])
        doc=Document(BytesIO(data)); table=[[c.text for c in row.cells] for row in doc.tables[0].rows]
        self.assertEqual(table[0],['结论','份数']);self.assertIn(['待人工判断','1'],table);self.assertIn(['未完成','1'],table)
        self.assertNotIn('999',str([[c.text for c in r.cells] for t in doc.tables for r in t.rows]))
        self.assertIn('999', '\n'.join(p.text for p in doc.paragraphs))

    def test_api_filter_export_and_open_complete_permissions(self):
        from app.api.v1.skill_runs import router
        client = self.client(); client.app.include_router(router, prefix='/api/v1')
        path = f'/api/v1/skill-runs/{self.parent}'
        response = client.get(path + '/result-view/items', params={'display':'未完成'})
        self.assertEqual(response.status_code,200, response.text)
        self.assertEqual(response.json()['data']['filtered'],1)
        export = client.get(path + '/result-view/export', params={'display':'未完成'})
        self.assertEqual(export.status_code,200, export.text[:100] if export.status_code != 200 else '')
        sheet = load_workbook(BytesIO(export.content)).active
        header = [c.value for c in sheet[1]]
        self.assertIn('暂得分',header); self.assertIn('复制雷同',header); self.assertEqual(sheet.max_row,2)
        self.assertEqual(sheet.cell(2,header.index('结论')+1).value,'未完成')
        digest=client.get(path + '/result-view/items').json()['data']['rows'][0]['review_hash']
        endpoint = path + '/batch-check/items/0/review'
        self.assertEqual(client.post(endpoint,params={'stage':'complete','result_hash':digest}).status_code,409)
        self.assertEqual(client.post(endpoint,params={'stage':'opened','result_hash':digest}).status_code,200)
        self.assertTrue(client.post(endpoint,params={'stage':'complete','result_hash':digest}).json()['data']['reviewed'])
        viewer = self.client(role='viewer'); viewer.app.include_router(router,prefix='/api/v1')
        self.assertEqual(viewer.post(endpoint,params={'stage':'opened','result_hash':digest}).status_code,403)

    def test_all_unfinished_keeps_zero_grade_cards_and_export_columns(self):
        from app.services.decision_result_presentation import batch_rules
        with self.connection() as conn:
            from app.services.skill_snapshot_service import create_version_snapshot
            create_version_snapshot(conn,self.sid,self.svid)
            conn.execute("UPDATE general_runs SET status='failed',output_object_json=NULL WHERE parent_run_id=%s",(self.parent,))
            v=views.batch_view(conn,self.parent,user_id=self.owner,role='member')
            p=batch.summary(conn,self.parent,user_id=self.owner)['decision_projection']
            self.assertEqual(p,v['decision_projection']);self.assertEqual(p['unfinished'],3)
            self.assertEqual({k:x['count'] for k,x in p['conclusions'].items()},{'a':0,'b':0,'c':0})
            data=decision_xlsx(v['rows'],rules=batch_rules(conn,self.parent,v['rows']))
        self.assertIn('暂得分',[c.value for c in load_workbook(BytesIO(data)).active[1]])

    def test_retry_only_unfinished_preserves_manual_result_and_completed_result(self):
        with self.connection() as conn:
            before = [conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(r['child_run_id'],)).fetchone() for r in self.rows()[:2]]
        with patch.object(tasks,'_execute_deep_agent',side_effect=self.runtime) as runtime:
            batch.execute_iteration(self.ctx)
        self.assertEqual(runtime.call_count,1)
        with self.connection() as conn:
            after = [conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(r['child_run_id'],)).fetchone() for r in self.rows()[:2]]
        self.assertEqual(before,after)

    def test_stale_seen_result_cannot_be_marked_reviewed(self):
        with self.connection() as conn:
            with self.assertRaisesRegex(views.ResultViewError,'review_result_changed'):
                self.review(conn,self.parent,0,user_id=self.owner,role='member',stage='opened',result_hash='old-result')
            self.assertFalse(views.batch_view(conn,self.parent,user_id=self.owner,role='member')['rows'][0]['reviewed'])
