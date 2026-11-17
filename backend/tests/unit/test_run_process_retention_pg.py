"""Expiry integration in a private schema; only synthetic records, no models."""
from tests.support import test_env  # noqa: F401
from datetime import datetime, timezone
import json
import unittest
from uuid import uuid4

from app.core.database import get_conn, execute, fetch_one, dumps_json
from app.services import run_process_retention as retention
from app.services import workflow_v2_iteration_store as store
from app.services.common_result_exit_service import seal_submission, verify_submission
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

OLD = '2020-01-01T00:00:00+00:00'


class RetentionPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls): set_up_temp_pg_schema(cls, prefix='run_retention')
    @classmethod
    def tearDownClass(cls): tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.sid, self.vid = uuid4().hex, uuid4().hex
        with get_conn() as conn:
            self.existing_ids = [r['run_id'] for r in conn.execute('SELECT run_id FROM general_runs').fetchall()]
            execute(conn, '''INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at)
                VALUES(%s,'合成','retention_'||%s,'general','general','published',%s,%s)''', (self.sid, self.sid, OLD, OLD))
            execute(conn, "INSERT INTO skill_versions(skill_version_id,skill_id,version_label,created_at) VALUES(%s,%s,'test',%s)", (self.vid,self.sid,OLD))
            retention.save_settings(conn, enabled=False, days=90, exclude_run_ids=self.existing_ids, updated_by='test')

    def run_row(self, conn, *, parent=None, status='success', name='合成'):
        rid = uuid4().hex
        result = dict(output=name, output_object={'result': name, 'basis': [{'quote': '合成原文', 'source_ref': 'source'}]},
            trace=dict(steps=[{'message': '过程' * 1000}], evidence_floor={'findings': [{'basis': [{'quote': '合成原文'}]}]}))
        seal_submission(result, run_id=rid, version={'skill_version_id':self.vid}, original_input={'input_text':name})
        execute(conn, '''INSERT INTO general_runs(run_id,skill_id,skill_version_id,input_text,inputs_json,output,output_object_json,
            trace_json,status,created_at,ended_at,parent_run_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (rid,self.sid,self.vid,name,dumps_json({'input_text':name}),name,dumps_json(result['output_object']),dumps_json(result['trace']),status,OLD,OLD,parent))
        return rid

    def enable(self,conn): retention.save_settings(conn, enabled=True, days=90, exclude_run_ids=self.existing_ids, updated_by='test')

    def test_off_hot_enable_clear_and_original_result_seal(self):
        with get_conn() as conn:
            ids=[self.run_row(conn,name=n) for n in ('用药','医保/收费','检查检验')];conn.commit()
            before=[fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(r,)) for r in ids]
            self.assertEqual(retention.purge_process_data(conn)['cleared'],0)
            self.assertEqual([fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(r,)) for r in ids],before)
            self.enable(conn)
            self.assertEqual(retention.purge_process_data(conn)['cleared'],3)
            for rid, old in zip(ids,before):
                row=fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(rid,))
                self.assertTrue(row['process_cleared_at'])
                self.assertNotIn('steps',json.loads(row['trace_json']))
                for field in ('inputs_json','output','output_object_json'): self.assertEqual(row[field],old[field])
                self.assertTrue(verify_submission(dict(output=row['output'],output_object=json.loads(row['output_object_json']),trace=json.loads(row['trace_json'])),run_id=rid,version_id=self.vid))
            self.assertEqual(retention.purge_process_data(conn)['cleared'],0)

    def test_completion_stop_receipts_and_persisted_projection_survive_expiry(self):
        from app.services.general_run_persistence import persist_completion, project_completion
        with get_conn() as conn:
            rid = self.run_row(conn)
            result = dict(output='合成', output_object={'schema_version':'check_items/v1', 'items':[],
                'completion':dict(status='complete', expected_pairs=0, model_pairs=0, host_missing_pairs=0, host_excluded_pairs=0)},
                trace={'steps':[dict(step='tool_loop_stop', reason='time_cap'), dict(tool='model_call', messages='过程' * 1000)]})
            seal_submission(result, run_id=rid, version={'skill_version_id':self.vid}, original_input={'input_text':'合成'})
            execute(conn, 'UPDATE general_runs SET output=%s,output_object_json=%s,trace_json=%s WHERE run_id=%s',
                (result['output'], dumps_json(result['output_object']), dumps_json(result['trace']), rid))
            row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (rid,))
            persist_completion(conn, row); conn.commit()
            before = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (rid,))
            self.assertEqual(before['completion_state'], 'incomplete')
            self.enable(conn)
            summary = retention.purge_process_data(conn)
            self.assertEqual(summary['cleared'], 1, summary)
            after = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (rid,))
            self.assertEqual(project_completion(before), project_completion(after))
            for key in ('completion_state','limit_codes','completion_summary_json','output','output_object_json'):
                self.assertEqual(before[key], after[key], key)
            trace = json.loads(after['trace_json'])
            self.assertEqual(trace['steps'], [dict(step='tool_loop_stop', reason='time_cap')])
            self.assertTrue(verify_submission(dict(output=after['output'], output_object=json.loads(after['output_object_json']), trace=trace),
                run_id=rid, version_id=self.vid))

    def test_owner_projection_mismatch_rolls_back_run_and_page_changes(self):
        with get_conn() as conn:
            rid = self.run_row(conn)
            workflow = dict(format='general_workflow_v2', nodes=[dict(node_id='synthetic', type='skill', status='failed')])
            execute(conn, 'UPDATE general_runs SET workflow_trace_json=%s WHERE run_id=%s', (dumps_json(workflow), rid))
            store.insert_table(conn, rid, 0, dict(item_key='synthetic', request={'messages':['process']}, object={}),
                profile='user_table_review/v1', iteration_node_id='review_objects')
            execute(conn, "UPDATE workflow_v2_iteration_items SET status='success',attempts_json=%s WHERE parent_run_id=%s",
                (dumps_json([{'trace':'synthetic process'}]), rid))
            conn.commit(); self.enable(conn)
            before = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (rid,))
            page = fetch_one(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (rid,))
            summary = retention.purge_process_data(conn)
            self.assertEqual(summary['cleared'], 0, summary)
            self.assertEqual(summary['errors'], {'ValueError':1})
            self.assertEqual(fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (rid,)), before)
            self.assertEqual(fetch_one(conn, 'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (rid,)), page)

    def test_all_external_references_and_parent_child_exclusions_untouched(self):
        # Populate every protected relation using a transaction-local trigger-free
        # projection. Real relation schemas are exercised by the query, not mocked.
        with get_conn() as conn:
            parent=self.run_row(conn);child=self.run_row(conn,parent=parent)
            execute(conn, 'UPDATE skill_versions SET last_dryrun_run_id=%s WHERE skill_version_id=%s',(child,self.vid))
            excluded=self.run_row(conn);active=self.run_row(conn,status='running');active_child=self.run_row(conn,parent=active)
            conn.commit();self.enable(conn)
            before={r:fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(r,)) for r in (parent,child,excluded,active,active_child)}
            self.assertEqual(retention.purge_process_data(conn,exclude_run_ids=[excluded])['cleared'],0)
            for rid,row in before.items(): self.assertEqual(fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(rid,)),row)

    def test_existing_executor_lock_and_non_fk_pin_lock_prevent_cleanup(self):
        with get_conn() as conn:
            rid=self.run_row(conn);conn.commit();self.enable(conn)
            with get_conn() as other, store.executor_lock(other,rid) as free:
                self.assertTrue(free)
                self.assertEqual(retention.purge_process_data(conn)['cleared'],0)
            with get_conn() as other:
                retention.lock_reference_run(other,rid)
                self.assertEqual(retention.purge_process_data(conn)['cleared'],0)
                execute(other,'UPDATE skill_versions SET last_dryrun_run_id=%s WHERE skill_version_id=%s',(rid,self.vid));other.commit()
            self.assertEqual(retention.purge_process_data(conn)['cleared'],0)
            execute(conn,'UPDATE skill_versions SET last_dryrun_run_id=NULL WHERE skill_version_id=%s',(self.vid,));conn.commit()
            self.assertEqual(retention.purge_process_data(conn)['cleared'],1)
            with get_conn() as other:
                with self.assertRaisesRegex(ValueError,'过程明细'): retention.lock_reference_run(other,rid)

    def test_page_history_removed_but_display_and_results_keep_sources(self):
        with get_conn() as conn:
            rid=self.run_row(conn)
            resource=dict(item_key='page',object={'group_key':'合成','row_indices':[2],'rows':[{'name':'合成原文'}]},
                request={'messages':['过程' * 1000]},preparation={'large':'上下文' * 1000},gaps=[])
            store.insert_table(conn,rid,0,resource,profile='user_table_review/v1',iteration_node_id='review_objects')
            execute(conn,"UPDATE workflow_v2_iteration_items SET status='success',attempts_json=%s,result_json=%s WHERE parent_run_id=%s",
                (dumps_json([{'trace':'过程'}]),dumps_json({'result':{'basis':[{'quote':'合成原文'}]}}),rid));conn.commit();self.enable(conn)
            self.assertEqual(retention.purge_process_data(conn)['cleared'],1)
            item=fetch_one(conn,'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(rid,))
            self.assertEqual(item['attempts_json'],'[]')
            frozen=json.loads(item['frozen_input_json']);self.assertNotIn('request',frozen);self.assertEqual(frozen['object'],resource['object'])
            self.assertEqual(json.loads(item['result_json'])['result']['basis'][0]['quote'],'合成原文')

    def test_json_only_historical_child_edge_survives_cleanup_and_later_pin(self):
        with get_conn() as conn:
            parent=self.run_row(conn);child=self.run_row(conn)
            store.insert_table(conn,parent,0,dict(item_key='old',object={}),profile='document_sections/v1',iteration_node_id='sections')
            execute(conn,"UPDATE workflow_v2_iteration_items SET status='success',attempts_json=%s WHERE parent_run_id=%s",
                (dumps_json([{'attempt':1,'previous_child_run_id':child,'trace':'large'}]),parent))
            conn.commit();self.enable(conn)
            self.assertEqual(set(retention.related_runs(conn,parent)),{parent,child})
            self.assertEqual(retention.purge_process_data(conn)['cleared'],2)
            self.assertEqual(set(retention.related_runs(conn,parent)),{parent,child})
            self.assertTrue(retention.protected(conn,[parent,child],[child]))

    def test_draft_batch_narrative_and_author_example_pins_are_untouched(self):
        with get_conn() as conn:
            draft,batch,narrative,example=[self.run_row(conn) for _ in range(4)]
            execute(conn,"INSERT INTO patient_record_report_drafts VALUES(%s,1,'合成报告',%s,'done','{}')",(draft,OLD))
            execute(conn,"INSERT INTO batch_reports(parent_run_id,status,trigger,started_at,requested_by) VALUES(%s,'done','auto',%s,'test')",(batch,OLD))
            execute(conn,"INSERT INTO record_narrative_preparations(preparation_key,owner_run_id,plan_json,created_at,updated_at) VALUES(%s,%s,'{}',%s,%s)",
                (uuid4().hex,narrative,OLD,OLD))
            execute(conn,"INSERT INTO authoring_examples(example_id,skill_id,owner_user_id,label,input_json,expected_json,source_run_id) VALUES(%s,%s,'test','合成','{}','{}',%s)",
                (str(uuid4()),self.sid,example))
            conn.commit();self.enable(conn)
            before=[fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(rid,)) for rid in (draft,batch,narrative,example)]
            self.assertEqual(retention.purge_process_data(conn)['cleared'],0)
            after=[fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(rid,)) for rid in (draft,batch,narrative,example)]
            self.assertEqual(before,after)
            self.assertEqual(fetch_one(conn,'SELECT model_content FROM patient_record_report_drafts WHERE run_id=%s',(draft,))['model_content'],'合成报告')
