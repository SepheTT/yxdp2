"""S4 isolated *_test PG ledger with synthetic files and fake V2 body callbacks."""
from tests.support import test_env  # noqa: F401
import json
import os
import time
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from psycopg import OperationalError
from fastapi import HTTPException
from app.core.database import loads_json
from app.core.config import get_settings
from app.services import table_review_service as table, workflow_v2_iteration_store as store
from app.services import general_task_service as tasks
from app.services.ppi_review_workflow import fixed_definition
from app.services.general_workflow_v2_executors import NodeFailure, RunCancelled, WorkflowReceiptRegistry
from tests.unit import test_patient_record_api as fixture
from tests.unit.test_ppi_review_s1s2 import workbook, MAPPING
from app.services.table_prescription_material import prepare_table_prescriptions


ORIGINAL_READ_MATERIAL = table.read_material


class TableLedgerPG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection

    def setUp(self):
        # Other suites can populate the process-wide settings cache while
        # temporarily clearing environ. This ledger fixture freezes a mock
        # route, so both initial resolution and later revalidation must use it.
        self.enterContext(patch.dict(os.environ, {'LLM_MOCK_MODE': 'true'}))
        get_settings.cache_clear()
        self.addCleanup(get_settings.cache_clear)
        self.owner='owner-'+uuid.uuid4().hex; self.other='other-'+uuid.uuid4().hex
        self.sid=uuid.uuid4().hex; self.svid=uuid.uuid4().hex; self.parent=uuid.uuid4().hex
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'synthetic.xlsx'
        workbook(self.path, (1,1,1))
        self.material=prepare_table_prescriptions(self.path, file_id='synthetic',sheet='synthetic',header_rows=[1],data_start_row=2,column_mapping=MAPPING)
        self.inputs={'file':'synthetic','mapping':json.dumps(dict(sheet='synthetic',header_rows=[1],data_start_row=2,column_mapping=MAPPING))}
        self.definition=fixed_definition(['synthetic-guideline'])
        with self.connection() as conn:
            for user in [self.owner,self.other]:
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                    VALUES(%s,%s,'test-only','member','fixture','fixture')""",(user,user))
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,
                execution_profile,skill_scope,status,owner_user_id,visibility_scope,created_at,updated_at)
                VALUES(%s,'synthetic',%s,'general','general','general_flexible','general','published',%s,'user','fixture','fixture')""",(self.sid,self.sid,self.owner))
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,execution_protocol,
                runtime_status,is_published,compiled_dsl_json,created_at) VALUES(%s,%s,'v1','workflow','tool_runtime_v1','ready',1,%s,'fixture')""",(self.svid,self.sid,json.dumps(self.definition)))
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,
                started_at,inputs_json) VALUES(%s,%s,%s,%s,'','running','fixture',%s,'{}')""",(self.parent,self.sid,self.svid,self.owner,datetime.now(timezone.utc).isoformat()))
        self.ctx=SimpleNamespace(parent_run_id=self.parent,user_id=self.owner,workflow_inputs=self.inputs,
            table_definition=self.definition,table_model_snapshot={'mode':'mock','task_name':'ppi_table_review_v1'},conn_factory=self.connection,check_budget=lambda:None,
            table_store_failed=False,table_cost={},deadline=time.monotonic()+10000,table_item=None,table_deliveries=(),
            registry=WorkflowReceiptRegistry(run_id=self.parent,request_id='synthetic'))
        self.sources=self.enterContext(patch.object(table,'source_snapshot',return_value=[{'doc_id':'synthetic-guideline','active_parse_run_id':'synthetic-parse'}]))
        self.read=self.enterContext(patch.object(table,'read_material',side_effect=lambda *args:self.material))
        # This ledger-only fixture has fake sources, not a compiled workflow.
        # The preview API regression separately exercises the real preparer.
        from app.services import general_workflow_v2_service as v2
        self.enterContext(patch.object(v2, 'prepare_workflow_v2_run',
            side_effect=lambda conn, **kw: (kw['workflow_definition'], {},
                v2.workflow_v2_hashes(kw['workflow_definition']))))
        table.freeze(self.ctx,self.material)

    def test_quota_stops_dispatch_retains_success_and_refunds_attempt_then_continues(self):
        from app.llm.provider_quota import ProviderQuotaExhausted, CODE
        calls=[]
        def model(index):
            calls.append(index)
            if index==1:raise ProviderQuotaExhausted('Arrearage',400)
            return self.callback(index)
        with self.assertRaises(ProviderQuotaExhausted):table.execute_items(self.ctx,model)
        self.assertEqual(calls,[0,1])
        rows=self.rows()
        self.assertEqual([r['status'] for r in rows],['success','pending','pending'])
        self.assertEqual(rows[1]['attempt'],0)
        self.assertEqual(rows[1]['error_code'],CODE)
        with self.connection() as conn:
            row,marker=table.marker_for(conn,self.parent)
            marker['quota_paused_at']=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat()
            marker['started_at']=(datetime.now(timezone.utc)-timedelta(hours=2,seconds=5)).isoformat()
            conn.execute("UPDATE general_runs SET status='failed',inputs_json=%s WHERE run_id=%s",(json.dumps({'_table_review':marker}),self.parent))
            with patch.object(tasks._EXECUTOR,'submit'):
                resumed=table.continue_table(conn,self.parent,user_id=self.owner)
            self.assertEqual(resumed['status'],'queued')
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s",(self.parent,))
        calls=[]
        def recovered(index):calls.append(index);return self.callback(index)
        table.execute_items(self.ctx,recovered)
        self.assertEqual(calls,[1,2]);self.assertTrue(all(r['status']=='success' for r in self.rows()))

    def test_terminology_marker_and_frozen_prescriptions_pin_seed(self):
        from app.services.terminology_vocabulary import load_seed
        with self.connection() as conn:
            row, marker = table.marker_for(conn, self.parent)
            self.assertEqual(marker['terminology_ref'], load_seed().ref)
            table.revalidate(conn, row, marker)
        for saved in self.rows():
            prescription = loads_json(saved['frozen_input_json'], {})
            self.assertEqual(prescription['terminology_ref'], marker['terminology_ref'])
            self.assertEqual(prescription['medications'][0]['supply_days']['terminology_ref'], marker['terminology_ref'])

    def test_hospital_release_freeze_publish_rebuild_and_resume(self):
        from app.services import terminology_store as terminology
        from openpyxl import load_workbook
        self.ctx.parent_run_id = self.parent = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            scope = terminology.create_hospital_scope(conn, hospital_name='合成账本医院-' + self.parent,
                approval_basis='合成管理员名称审批', user_id=self.owner)
            draft = dict(scope['draft_json'], aliases=[dict(text='院频', dimension='frequency',
                concept_id='bid', reason='合成审批')])
            scope = terminology.save_draft(conn, scope['scope_id'], expected_revision=1, draft=draft, user_id=self.owner)
            old = terminology.publish(conn, scope['scope_id'], expected_revision=2, user_id=self.owner)
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
                created_at,started_at,inputs_json) VALUES(%s,%s,%s,%s,'','running','fixture',%s,'{}')""",
                (self.parent,self.sid,self.svid,self.owner,datetime.now(timezone.utc).isoformat()))
        wb = load_workbook(self.path)
        for row in range(2, 5): wb.active[f'I{row}'] = '院频'
        wb.save(self.path); wb.close()
        self.material = prepare_table_prescriptions(self.path, file_id='synthetic', sheet='synthetic',
            header_rows=[1], data_start_row=2, column_mapping=MAPPING, terminology_snapshot=old)
        table.freeze(self.ctx, self.material)
        with self.connection() as conn:
            scope = terminology.get_scope(conn, scope['scope_id'])
            draft['aliases'][0]['concept_id'] = 'qd'
            scope = terminology.save_draft(conn, scope['scope_id'], expected_revision=scope['revision'], draft=draft, user_id=self.owner)
            new = terminology.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner)
            self.assertNotEqual(old.ref, new.ref)
        self.read.side_effect = ORIGINAL_READ_MATERIAL
        with patch('app.services.general_task_service._resolve_runtime_files', return_value=[{'stored_path': str(self.path)}]):
            with self.connection() as conn:
                row, marker = table.marker_for(conn, self.parent)
                self.assertEqual(marker['terminology_ref'], old.ref)
                rebuilt = ORIGINAL_READ_MATERIAL(conn, marker['inputs'], self.owner, marker)
                self.assertEqual(rebuilt, self.material)
                table.revalidate(conn, row, marker)
                for saved in store.items(conn, self.parent):
                    frozen = loads_json(saved['frozen_input_json'], {})
                    self.assertEqual(frozen['terminology_ref'], old.ref)
                    self.assertEqual(frozen['medications'][0]['supply_days']['days'], '7')
            self.assertEqual([r['status'] for r in table.execute_items(self.ctx, self.callback)], ['success'] * 3)

    def test_terminology_revalidate_rebuild_uses_marker_not_new_default(self):
        from app.services.terminology_vocabulary import load_seed
        from app.services import table_prescription_material as material_owner
        def pinned_only(ref=None):
            self.assertIsNotNone(ref, 'rebuild must not choose a new default')
            return load_seed(ref)
        self.read.side_effect = ORIGINAL_READ_MATERIAL
        with patch('app.services.general_task_service._resolve_runtime_files',
                   return_value=[{'stored_path': str(self.path)}]), \
             patch.object(material_owner, 'load_seed', side_effect=pinned_only), self.connection() as conn:
            row, marker = table.marker_for(conn, self.parent)
            table.revalidate(conn, row, marker)
        self.assertEqual(self.read.call_args.args[3], marker)

    def test_terminology_unknown_hash_and_legacy_version_fail_closed(self):
        from copy import deepcopy
        from app.services.terminology_vocabulary import LEGACY_REF
        with self.connection() as conn:
            row, marker = table.marker_for(conn, self.parent)
            for ref in [dict(marker['terminology_ref'], content_hash='wrong'),
                        dict(LEGACY_REF, version='supply-days/unavailable')]:
                changed = deepcopy(marker)
                changed['terminology_ref'] = ref
                with self.assertRaises(NodeFailure):
                    table.revalidate(conn, row, changed)
        self.assertTrue(all(r['attempt'] == 0 for r in self.rows()))

    def test_terminology_old_marker_rebuild_and_resume_v1_without_drift(self):
        from app.services.terminology_vocabulary import LEGACY_REF
        legacy = prepare_table_prescriptions(self.path, file_id='synthetic', sheet='synthetic',
            header_rows=[1], data_start_row=2, column_mapping=MAPPING, terminology_ref=LEGACY_REF)
        # Install a synthetic historical ledger with its original v1 JSON/hash.
        with self.connection() as conn:
            row, marker = table.marker_for(conn, self.parent)
            marker.pop('terminology_ref')
            marker['material_hash'] = table.digest(legacy)
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                         (json.dumps({'_table_review': marker}), self.parent))
            for saved, prescription in zip(store.items(conn, self.parent), legacy['prescriptions']):
                conn.execute('UPDATE workflow_v2_iteration_items SET frozen_input_json=%s WHERE parent_run_id=%s AND item_index=%s AND iteration_node_id=%s',
                             (json.dumps(prescription), self.parent, saved['item_index'], saved['iteration_node_id']))
        self.read.side_effect = ORIGINAL_READ_MATERIAL
        with patch('app.services.general_task_service._resolve_runtime_files',
                   return_value=[{'stored_path': str(self.path)}]):
            with self.connection() as conn:
                row, marker = table.marker_for(conn, self.parent)
                table.revalidate(conn, row, marker)
            result = table.execute_items(self.ctx, self.callback)
            self.assertEqual([r['status'] for r in result], ['success'] * 3)
        self.assertTrue(all('terminology_ref' not in loads_json(r['frozen_input_json'], {}) for r in self.rows()))

    def rows(self):
        with self.connection() as conn: return store.items(conn,self.parent)

    def callback(self,index):
        self.ctx.table_cost.update(logical_calls=1,http_attempts=1,prompt_tokens=10,completion_tokens=2)
        return index, {'item_key':self.material['prescriptions'][index]['item_key'],'run_id':self.parent,'verdict':'需人工'},frozenset(),{}

    def test_old_frozen_batch_budget_requires_new_run(self):
        with self.connection() as conn:
            row, marker = table.marker_for(conn, self.parent)
            marker['budget_seconds'] = marker['item_count'] * 300 + 600
            with self.assertRaises(NodeFailure) as exc:
                table.revalidate(conn, row, marker)
        self.assertEqual(exc.exception.code, 'workflow_table_freeze_drift')

    def test_items_can_take_470_seconds_and_batch_survives_600_seconds(self):
        clock = [100.0]
        self.ctx.deadline = clock[0] + table.budget(3)
        with self.connection() as conn:
            _, marker = table.marker_for(conn, self.parent)
        self.assertEqual(marker['budget_seconds'], 2040)
        def run(index):
            self.assertEqual(self.ctx.table_item_deadline, clock[0] + 480)
            clock[0] += 470
            return self.callback(index)
        with patch.object(table.time, 'monotonic', side_effect=lambda: clock[0]):
            result = table.execute_items(self.ctx, run)
        self.assertEqual([r['status'] for r in result], ['success'] * 3)
        self.assertEqual(clock[0] - 100, 1410)
        self.assertEqual([r['attempt'] for r in self.rows()], [1] * 3)

    def test_item_deadline_still_fails_after_480_seconds_and_caps_to_parent(self):
        clock = [100.0]
        self.ctx.deadline = 10000
        def overrun(index):
            self.assertEqual(self.ctx.table_item_deadline, clock[0] + 480)
            clock[0] += 481
            return self.callback(index)
        with patch.object(table.time, 'monotonic', side_effect=lambda: clock[0]):
            result = table.execute_items(self.ctx, overrun)
        self.assertEqual([r['error_code'] for r in result], ['workflow_table_item_budget_exceeded'] * 3)
        self.ctx.deadline = clock[0] + 200
        def parent_cap(index):
            self.assertEqual(self.ctx.table_item_deadline, self.ctx.deadline)
            return self.callback(index)
        with patch.object(table.time, 'monotonic', side_effect=lambda: clock[0]):
            result = table.execute_items(self.ctx, parent_cap)
        self.assertEqual([r['status'] for r in result], ['success'] * 3)

    def test_fail_second_complete_third_immediate_save_success_not_rerun(self):
        calls=[]
        def run(index):
            calls.append(index)
            if index==1:
                self.assertIsNotNone(self.rows()[0]['result_json'])
                return index,None,frozenset(),{'error_code':'synthetic_model_failure'}
            return self.callback(index)
        result=table.execute_items(self.ctx,run)
        self.assertEqual([r['status'] for r in result],['success','failed','success'])
        self.assertEqual(calls,[0,1,2])
        calls.clear()
        table.execute_items(self.ctx,lambda index:(calls.append(index) or self.callback(index)))
        self.assertEqual(calls,[1])
        self.assertEqual([r['attempt'] for r in self.rows()],[1,2,1])
        self.assertEqual(result[0]['cost']['prompt_tokens'],10)

    def test_contract_diagnostics_durable_for_failed_attempt_and_cleared_on_retry(self):
        diagnostics = [{'code': 'type', 'path': '/checks/0/gap_reason'}]
        def run(index):
            self.ctx.table_cost.update(logical_calls=1, http_attempts=1)
            return index, None, frozenset(), {'error_code': 'workflow_table_result_invalid',
                                            'rejection_diagnostics': diagnostics}
        result = table.execute_items(self.ctx, run)
        self.assertEqual(result[0]['attempts'][-1]['rejection_diagnostics'], diagnostics)
        self.assertEqual(loads_json(self.rows()[0]['attempts_json'], [])[-1]['rejection_diagnostics'], diagnostics)
        result = table.execute_items(self.ctx, self.callback)
        self.assertEqual(result[0]['status'], 'success')
        self.assertEqual(result[0]['attempts'][0]['rejection_diagnostics'], diagnostics)
        self.assertNotIn('rejection_diagnostics', result[0]['attempts'][-1])

    def test_contract_exception_diagnostics_durable_without_retry_call(self):
        diagnostics = [{'code': 'checks_json_invalid', 'path': '/checks_json'}]
        calls = []
        def run(index):
            calls.append(index)
            failure = NodeFailure('workflow_table_result_invalid', '处方初评协议不可用')
            failure.rejection_diagnostics = diagnostics
            raise failure
        result = table.execute_items(self.ctx, run)
        self.assertEqual(calls, [0, 1, 2])
        self.assertEqual(result[0]['attempts'][-1]['rejection_diagnostics'], diagnostics)
        self.assertEqual([r['attempt'] for r in result], [1, 1, 1])

    def test_model_response_durable_before_rejection_and_excluded_from_projection(self):
        raw = 'synthetic-private-invalid-json'
        def run(index):
            table.invoke_model(self.ctx, lambda: {'choices': [{'message': {'content': raw}}],
                                               'usage': {'prompt_tokens': 2, 'completion_tokens': 1}})
            raise NodeFailure('workflow_llm_output_invalid', '模型没有返回结构化结果')
        projection = table.execute_items(self.ctx, run)
        for row in self.rows():
            self.assertIsNone(row['result_json'])
            self.assertEqual(loads_json(row['attempts_json'], [])[-1]['model_response']['content'], raw)
        self.assertNotIn(raw, json.dumps(projection))
        self.assertNotIn('model_response', json.dumps(projection))

    def test_format_reask_accumulates_cost_and_preserves_both_private_responses(self):
        def run(index):
            for raw, prompt, completion in [('synthetic-original-invalid', 2, 1),
                                             ('synthetic-format-repaired', 3, 4)]:
                table.invoke_model(self.ctx, lambda: {'choices': [{'message': {'content': raw}}],
                    'usage': {'prompt_tokens': prompt, 'completion_tokens': completion}})
            return index, {'item_key': self.material['prescriptions'][index]['item_key'],
                           'run_id': self.parent, 'verdict': '需人工'}, frozenset(), {}
        projection = table.execute_items(self.ctx, run)
        for row in self.rows():
            history = loads_json(row['attempts_json'], [])[-1]
            self.assertEqual(history['model_response']['content'], 'synthetic-original-invalid')
            self.assertEqual(history['format_repair_response']['content'], 'synthetic-format-repaired')
            self.assertEqual(row['attempt'], 1)
            cost = loads_json(row['cost_json'], {})
            for field in ('logical_calls', 'http_attempts', 'prompt_tokens', 'completion_tokens'):
                self.assertEqual(cost[field], {'logical_calls': 2, 'http_attempts': 2,
                                              'prompt_tokens': 5, 'completion_tokens': 5}[field])
        serialized = json.dumps(projection)
        self.assertNotIn('synthetic-original-invalid', serialized)
        self.assertNotIn('synthetic-format-repaired', serialized)
        self.assertNotIn('format_repair_response', serialized)

    def test_response_trim_stale_scheduler_success_and_new_attempt_cas(self):
        with self.connection() as conn:
            saved = store.update_table(conn, store.items(conn, self.parent)[0], status='running', retry=True)
            raw = '字' * (store.MAX_TABLE_MODEL_RESPONSE_CHARS + 10)
            self.assertTrue(store.save_table_model_response(conn, saved, raw))
            # saved is intentionally the pre-response row held by the scheduler.
            completed = store.update_table(conn, saved, status='success', result={
                'result': {'item_key': saved['item_key'], 'run_id': self.parent}})
            response = loads_json(completed['result_json'], {})['model_response']
            self.assertEqual(len(response['content']), store.MAX_TABLE_MODEL_RESPONSE_CHARS)
            self.assertEqual(response['original_chars'], len(raw))
            self.assertTrue(response['truncated'])
            projection = store.table_projection(conn, self.parent)
            self.assertNotIn('model_response', json.dumps(projection))
            self.assertFalse(store.save_table_model_response(conn, {**saved, 'attempt': 0}, 'late response'))

    def test_failed_response_retained_across_retry_without_inheriting_it(self):
        with self.connection() as conn:
            saved = store.update_table(conn, store.items(conn, self.parent)[0], status='running', retry=True)
            store.save_table_model_response(conn, saved, 'synthetic-old-response')
            failed = store.update_table(conn, saved, status='failed', error_code='workflow_llm_output_invalid')
            current = store.update_table(conn, failed, status='running', retry=True)
            self.assertFalse(store.save_table_model_response(conn, saved, 'late-old-response'))
            history = loads_json(current['attempts_json'], [])
            self.assertEqual(history[0]['model_response']['content'], 'synthetic-old-response')
            self.assertNotIn('model_response', history[-1])

    def test_response_store_failure_stops_dispatch_and_has_no_response_in_error(self):
        calls = []
        def run(index):
            calls.append(index)
            return table.invoke_model(self.ctx, lambda: {'choices': [{'message': {'content': 'synthetic-private'}}]})
        with patch.object(store, 'save_table_model_response', side_effect=RuntimeError('synthetic-private')):
            with self.assertRaises(NodeFailure) as caught:
                table.execute_items(self.ctx, run)
        self.assertEqual(caught.exception.code, 'workflow_table_store_failed')
        self.assertNotIn('synthetic-private', str(caught.exception))
        self.assertEqual(calls, [0])

    def test_lost_parent_checkpoint_saved_result_repairs_without_callback(self):
        table.execute_items(self.ctx,self.callback)
        with self.connection() as conn:
            conn.execute("UPDATE workflow_v2_iteration_items SET status='running' WHERE parent_run_id=%s",(self.parent,))
        result=table.execute_items(self.ctx,lambda index:self.fail('success rerun'))
        self.assertEqual({r['status'] for r in result},{'success'})

    def test_atomic_commit_fault_stops_before_next_item_and_unknown_retry(self):
        calls=[]; original=store.update_table
        def fail(conn,item,**kwargs):
            if kwargs['status']=='success': raise OperationalError('synthetic save failure')
            return original(conn,item,**kwargs)
        with patch.object(store,'update_table',side_effect=fail),self.assertRaises(OperationalError):
            table.execute_items(self.ctx,lambda i:(calls.append(i) or self.callback(i)))
        self.assertEqual(calls,[0]); self.assertIsNone(self.rows()[0]['result_json'])
        table.execute_items(self.ctx,self.callback)
        self.assertEqual(self.rows()[0]['attempt'],2)

    def test_real_update_commit_fault_rolls_back_result_and_stops(self):
        calls=[]; original=store.update_table
        class CommitFault:
            def __init__(self,conn): self.conn=conn
            def __getattr__(self,name): return getattr(self.conn,name)
            def commit(self): raise OperationalError('synthetic commit failure')
        def fail(conn,item,**kwargs):
            return original(CommitFault(conn) if kwargs['status']=='success' else conn,item,**kwargs)
        with patch.object(store,'update_table',side_effect=fail),self.assertRaises(OperationalError):
            table.execute_items(self.ctx,lambda i:(calls.append(i) or self.callback(i)))
        self.assertEqual(calls,[0]); self.assertIsNone(self.rows()[0]['result_json'])

    def test_attempt_cas_rejects_late_saved_result(self):
        old=self.rows()[0]
        with self.connection() as conn:
            running=store.update_table(conn,old,status='running',retry=True)
            newer=store.update_table(conn,running,status='running',retry=True)
            with self.assertRaises(RuntimeError): store.update_table(conn,running,status='success',result={'wrong':'late'})
        self.assertEqual(self.rows()[0]['attempt'],newer['attempt'])
        self.assertIsNone(self.rows()[0]['result_json'])

    def test_sixty_items_no_fake_encounters_sixty_one_rejected(self):
        # Use a different parent; never mutate a frozen source/ledger.
        with self.connection() as conn:
            conn.execute("DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s",(self.parent,))
            conn.execute("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s",(self.parent,))
        workbook(self.path,tuple([1]*60))
        self.material=prepare_table_prescriptions(self.path,file_id='synthetic',sheet='synthetic',header_rows=[1],data_start_row=2,column_mapping=MAPPING)
        table.freeze(self.ctx,self.material)
        self.assertEqual(len(self.rows()),60)
        self.assertTrue(all(r['encounter_id'] is None and r['version_id'] is None for r in self.rows()))
        with self.connection() as conn,self.assertRaises(Exception): store.insert_table(conn,self.parent,60,dict(item_key='overflow'))

    def test_freeze_transaction_failure_has_no_partial_rows(self):
        with self.connection() as conn:
            conn.execute("DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s",(self.parent,))
            conn.execute("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s",(self.parent,))
        original=store.insert_table
        def fail(conn,parent,index,prescription):
            if index==1: raise OperationalError('synthetic freeze failure')
            return original(conn,parent,index,prescription)
        with patch.object(store,'insert_table',side_effect=fail),self.assertRaises(OperationalError): table.freeze(self.ctx,self.material)
        self.assertEqual(self.rows(),[])

    def test_owner_only_acl_source_file_mapping_and_version_drift(self):
        with self.connection() as conn:
            with self.assertRaises(HTTPException): table.summary(conn,self.parent,user_id=self.other)
            row,marker=table.authorize(conn,self.parent,self.owner)
            with patch.object(table,'source_snapshot',return_value=[{'different':'source'}]),self.assertRaises(NodeFailure): table.revalidate(conn,row,marker)
            changed=dict(self.material,file_hash='changed')
            with self.assertRaises(NodeFailure): table.revalidate(conn,row,marker,material=changed)
            marker={**marker,'inputs':{**marker['inputs'],'mapping':'changed'}}
            self.read.side_effect=lambda *args:dict(self.material,mapping_version='changed')
            with self.assertRaises(NodeFailure): table.revalidate(conn,row,marker)
            self.read.side_effect=lambda *args:self.material
            conn.execute("UPDATE skill_versions SET compiled_dsl_json='{}' WHERE skill_version_id=%s",(self.svid,))
            with self.assertRaises(NodeFailure): table.revalidate(conn,row,marker)

    def test_cancel_before_second_preserves_first_and_pending(self):
        def run(index):
            if index==0:
                with self.connection() as conn: table.cancel_table(conn,self.parent,user_id=self.owner)
            return self.callback(index)
        def cancelled():
            with self.connection() as conn:
                row,_=table.marker_for(conn,self.parent)
            if row['cancel_requested_at']: raise RunCancelled()
        self.ctx.check_budget=cancelled
        with self.assertRaises(RunCancelled): table.execute_items(self.ctx,run)
        # Cancellation arriving during an item drops its uncommitted result.
        self.assertIsNone(self.rows()[0]['result_json'])
        self.assertEqual([r['attempt'] for r in self.rows()],[1,0,0])

    def test_double_continue_has_single_submit_and_busy_items_lock(self):
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(self.parent,))
        with patch.object(tasks,'_ensure_skill_runs_create_accept'),patch.object(tasks,'_EXECUTOR') as executor:
            with self.connection() as conn: result=table.continue_table(conn,self.parent,user_id=self.owner)
            self.assertEqual(result['status'],'queued')
            with self.connection() as conn: result=table.continue_table(conn,self.parent,user_id=self.owner)
            self.assertTrue(result['executor_active']); self.assertEqual(executor.submit.call_count,1)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(self.parent,));conn.commit()
            with store.executor_lock(conn,self.parent+':table-items'):
                with self.connection() as other,patch.object(tasks,'_ensure_skill_runs_create_accept'),patch.object(tasks,'_EXECUTOR') as executor:
                    self.assertTrue(table.continue_table(other,self.parent,user_id=self.owner)['executor_active'])
                    executor.submit.assert_not_called()

    def test_active_model_thread_prevents_continue_late_cost_cannot_overwrite_attempt(self):
        with self.connection() as conn:
            saved=store.update_table(conn,self.rows()[0],status='running',retry=True)
            cost={'inflight':True,'host_id':table.HOST_ID}
            table.persist_cost(self.ctx,saved,cost)
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(self.parent,));conn.commit()
        with table._ACTIVE_LOCK: table._ACTIVE.add(table.call_key(saved))
        try:
            with self.connection() as conn,patch.object(tasks,'_ensure_skill_runs_create_accept'),patch.object(tasks,'_EXECUTOR') as executor:
                self.assertTrue(table.continue_table(conn,self.parent,user_id=self.owner)['executor_active'])
                executor.submit.assert_not_called()
        finally:
            with table._ACTIVE_LOCK: table._ACTIVE.discard(table.call_key(saved))
        with self.connection() as conn: store.update_table(conn,self.rows()[0],status='running',retry=True)
        table.persist_cost(self.ctx,saved,{'late':'cost'})
        self.assertNotIn('late',loads_json(self.rows()[0]['cost_json'],{}))

    def test_budget_and_attempt_limit_reject_continue_no_sleep(self):
        with self.connection() as conn:
            row,marker=table.marker_for(conn,self.parent)
            marker['started_at']=(datetime.now(timezone.utc)-timedelta(seconds=10000)).isoformat()
            conn.execute("UPDATE general_runs SET status='failed',inputs_json=%s WHERE run_id=%s",(json.dumps({'_table_review':marker}),self.parent))
        with self.connection() as conn,patch.object(tasks,'_ensure_skill_runs_create_accept'),self.assertRaises(HTTPException): table.continue_table(conn,self.parent,user_id=self.owner)

    def test_full_v2_composition_fake_guidelines_one_call_each_and_resume(self):
        from app.services import general_workflow_v2_service as v2, general_workflow_v2_runtime as runtime
        from app.services import general_workflow_v2_executors as ex
        from app.services.table_review_result_contract import build_judgement_material
        from app.services.ppi_review_content import load_content
        manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':['synthetic-guideline']}}}
        calls=[]
        def retrieval(ctx,node,resolver):
            receipt=ctx.registry.mint(document_id='synthetic-guideline',document_name='合成指南',
                usage='formal_evidence',runtime_owner='workflow',chunk_id='synthetic-chunk',page_no=1,
                parse_run_id='synthetic-parse',projection_id='synthetic-projection',excerpt='合成指南依据。',origin_run_id=ctx.parent_run_id)
            ctx.table_guideline_refs=frozenset({receipt.source_ref})
            return ex.NodeResult(outputs={'text':ex.RuntimeValue('合成指南依据。',refs=frozenset({receipt.source_ref}))})
        def judge(*args,**kwargs):
            # The existing no-tools LLM executor makes this one fake transport call.
            prompt=args[1]
            self.assertNotIn('synthetic-person',prompt)
            text=prompt.split('处方：',1)[1].split('\n指南：',1)[0]
            material=json.loads(text)
            self.assertEqual(len(material['medications']),1)
            refs=[{'ref_id':r['ref_id'],'quote':r['value']} for r in material['cell_refs'].values() if r['value']]
            # Deliberately omit basis: every 不合理 issue must downgrade.
            checks=[dict(check_key=c['check_key'],issue_type=c['issue_type'],assessability='checked',verdict='不合理',
                         reason='合成理由',recommendation='合成建议',medication_ids=material['ppi_medication_ids'],
                         fact_refs=refs,basis=[]) for c in load_content()['checks']]
            calls.append(material['item_key'])
            return json.dumps({'item_key':material['item_key'],'checks_json':json.dumps(checks,ensure_ascii=False)},ensure_ascii=False)
        def execute():
            with self.connection() as conn,patch.object(v2,'require_workflow_v2_enabled'),patch.object(v2,'prepare_workflow_v2_run',
                return_value=(self.definition,manifest,v2.workflow_v2_hashes(self.definition))),patch.dict(runtime.NODE_EXECUTORS,{'knowledge_retrieval':retrieval}),patch.object(tasks,'_call_llm_raw',side_effect=judge):
                return runtime.execute_general_workflow_v2(conn,parent_skill_id=self.sid,workflow_definition=self.definition,
                    input_text='',user_id=self.owner,is_admin=False,parent_run_id=self.parent,safe_mode=False,
                    runtime_file_ids=['synthetic'],runtime_files=[{'file_id':'synthetic'}],skill_version_id=self.svid,
                    version_is_published=True,workflow_inputs=self.inputs,conn_factory=self.connection)
        result=execute()
        self.assertNotIn('model_response', json.dumps(result))
        for row in self.rows():
            self.assertIn('model_response', loads_json(row['result_json'], {}))
        self.assertEqual(len(calls),3)
        self.assertTrue(result['table_review_active'])
        self.assertEqual([i['result']['result']['verdict'] for i in result['output_object']['reports']],['需人工']*3)
        self.assertEqual([i['cost']['logical_calls'] for i in result['output_object']['reports']],[1]*3)
        execute()
        self.assertEqual(len(calls),3,'saved results are never judged again')

    def test_saved_items_repair_parent_after_lost_output_no_submit_or_calls(self):
        table.execute_items(self.ctx,self.callback)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed',output_object_json=NULL WHERE run_id=%s",(self.parent,))
        with self.connection() as conn,patch.object(tasks,'_ensure_skill_runs_create_accept'),patch.object(tasks,'_EXECUTOR') as executor:
            result=table.continue_table(conn,self.parent,user_id=self.owner)
            self.assertEqual(result['status'],'success')
            executor.submit.assert_not_called()
            row=conn.execute('SELECT status,output_object_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()
            self.assertEqual(len(json.loads(row['output_object_json'])['reports']),3)

    def test_no_ppi_saved_skipped_and_zero_calls(self):
        # Re-freeze a synthetic non-PPI source in a fresh unexecuted parent.
        with self.connection() as conn:
            conn.execute('DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.parent,))
            conn.execute("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s",(self.parent,))
        for p in self.material['prescriptions']: p['ppi_medication_ids']=[]
        table.freeze(self.ctx,self.material)
        result=table.execute_items(self.ctx,lambda i:self.fail('non-PPI callback'))
        self.assertEqual([r['result']['result']['execution_status'] for r in result],['skipped_no_ppi']*3)
        self.assertEqual([r['cost']['logical_calls'] for r in result],[0]*3)

    def test_original_file_access_owner_revocation_checks_existing_file_resolver(self):
        from app.services.general_task_service import _resolve_runtime_files
        with self.connection() as conn,self.assertRaises(ValueError):
            _resolve_runtime_files(conn,['synthetic'],self.owner)
        # No PHI, no real file access; a missing synthetic file fails closed.

    def test_timed_out_live_model_stops_next_dispatch_preserving_seriality(self):
        held=[]
        def timeout(index):
            key=table.call_key(self.ctx.table_item); held.append(key)
            with table._ACTIVE_LOCK: table._ACTIVE.add(key)
            self.ctx.table_cost.update(logical_calls=1,inflight=True,host_id=table.HOST_ID)
            return index,None,frozenset(),{'error_code':'workflow_node_timeout'}
        try:
            with self.assertRaises(NodeFailure): table.execute_items(self.ctx,timeout)
            self.assertEqual([r['attempt'] for r in self.rows()],[1,0,0])
        finally:
            with table._ACTIVE_LOCK:
                for key in held: table._ACTIVE.discard(key)
