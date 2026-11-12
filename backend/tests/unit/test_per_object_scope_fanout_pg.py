from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
from app.services import record_per_object_fanout as fanout, general_task_service as tasks, deep_agent_tool_runtime_service as runtime
from app.services.common_result_exit_service import verify_submission
from app.services.table_review_export_service import check_items_workbook_bytes
from app.services.per_object_scope_service import PROFILE, NODE
from tests.unit import test_record_per_object_fanout as fixture_module


class ScopeFanoutPG(unittest.TestCase):
    setUpClass=classmethod(fixture_module.FanoutEntriesPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture_module.FanoutEntriesPG.tearDownClass.__func__)
    connection=fixture_module.FanoutEntriesPG.connection
    client=fixture_module.FanoutEntriesPG.client
    upload=fixture_module.FanoutEntriesPG.upload
    encounter=fixture_module.FanoutEntriesPG.encounter
    readable=fixture_module.FanoutEntriesPG.readable
    install_original=fixture_module.FanoutEntriesPG.install_original
    preview=fixture_module.FanoutEntriesPG.preview
    exercise=fixture_module.FanoutEntriesPG.exercise

    def setUp(self):
        fixture_module.FanoutEntriesPG.setUp(self)
        self.scope_calls=[];self.continue_ids=set();self.format_failure=False
        text='仅纳入设备对象；不属于设备的对象排除；行内不能判清时继续检查。'
        self.content['skill_config']['object_scope']=dict(mode='scope_first/v1',text=text,
            source_locator=dict(path='logic_notes',start=0,end=len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()),
            check_ids=['c0','c1','c2','c3'],input_scope='object_original_rows')
        r=self.http.post(f'/api/v1/skills/{self.sid}/versions',json={**self.content,'version_label':'scope-trial','logic_notes':text})
        self.assertEqual(r.status_code,200,r.text)
        self.version_id=r.json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s",(self.version_id,))
            self.version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.version_id,)).fetchone()

    def scope_model(self,messages,tools,kwargs):
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
        budget=ACTIVE_TOOL_LOOP_BUDGET.get()
        self.assertIsNotNone(budget)
        self.assertEqual(len(tools),1)
        payload=json.loads(messages[1]['content'])
        self.assertEqual(set(payload),{'scope_text','objects'})
        self.assertNotIn('checks',json.dumps(messages));self.assertNotIn('coverage_snapshot',json.dumps(messages))
        self.scope_calls.append(deepcopy(messages))
        budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
        if self.format_failure and len(self.scope_calls)==1:
            return dict(tool_calls=[])
        decisions=[]
        for obj in payload['objects']:
            basis=[dict(source_ref=r['source']['source_ref'],quote=r['text']) for r in obj['rows'] if not r.get('header')]
            decisions.append(dict(object_id=obj['object_id'],decision='uncertain' if obj['object_id'] in self.continue_ids else 'out_of_scope',
                scope_quote='不属于设备的对象排除',basis=basis,reason='该对象在用户声明范围外'))
        return dict(tool_calls=[dict(id='scope-call',type='function',function=dict(name='submit_object_scope',arguments=json.dumps(dict(decisions=decisions),ensure_ascii=False)))])

    def test_all_excluded_zero_children_real_matrix_export_and_seal(self):
        with patch('app.services.packet_capacity.transport_slot') as packet_slot, \
                patch.object(fanout.store,'lock_parent_for_submission') as packet_lock:
            rid,report=self.exercise()
        packet_slot.assert_not_called()
        packet_lock.assert_not_called()
        self.assertEqual(len(self.scope_calls),1)
        self.assertEqual(self.calls,{})
        self.assertEqual(report['completion']['host_scope_pairs'],12)
        self.assertEqual(report['completion']['assessed_pairs'],0)
        self.assertEqual(report['completion']['model_submitted_pairs'],0)
        self.assertEqual(report['overall_verdict'],'本技能无范围内对象')
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s',(rid,)).fetchone()['n'],0)
            rows=fanout.store.profile_items(conn,rid,profile=PROFILE,node=NODE)
            self.assertEqual(rows[0]['status'],'success')
            trace=json.loads(parent['agent_trace_json'])
            self.assertTrue(verify_submission(dict(output=parent['output'],output_object=report,trace=trace),run_id=rid,version_id=self.version_id,original_input=json.loads(parent['inputs_json']),check_input=True))
        book=load_workbook(BytesIO(check_items_workbook_bytes(report)))
        self.assertIn('范围外对象清单',book.sheetnames)
        values=[v for row in book['检查状态'].iter_rows(values_only=True) for v in row]
        self.assertIn('范围已核对',values);self.assertIn('检查已执行',values)

    def test_uncertain_routes_to_real_child_only_and_full_denominator(self):
        self.continue_ids={'o1'}
        rid,report=self.exercise()
        self.assertEqual(set(self.calls),{'o1'})
        self.assertEqual(report['completion']['expected_pairs'],12)
        self.assertEqual(report['completion']['host_scope_pairs'],8)
        self.assertEqual(report['completion']['model_submitted_pairs'],4)
        self.assertEqual(report['object_execution']['called_objects'],1)

    def test_scope_trial_requires_matching_successful_parent_http_audit(self):
        from app.services.patient_record_models import SKILL_RUN_TASK
        MODEL = 'qwen3.8-27b'
        from app.services.per_object_scope_service import usage
        from uuid import uuid4
        rid,report=self.exercise()
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            self.assertFalse(fanout.real_trial_audits(conn,parent))
            batch=fanout.store.profile_items(conn,rid,profile=PROFILE,node=NODE)[0]
            aid=str(uuid4())
            metadata=dict(stage='wrong_stage',batch_id=batch['item_key'],segment_index=batch['item_index'])
            conn.execute('''INSERT INTO llm_call_audit(audit_call_id,logical_call_id,source_kind,source_id,run_id,
                task_name,capability,provider_id,provider_name,api_base_fingerprint,model_id,model_alias,model_name,
                config_version,request_hash,generation_params_json,status_code,prompt_tokens,elapsed_ms)
                VALUES(%s,%s,'general_run',%s,%s,%s,'chat','offline','offline','offline','offline','offline',%s,
                1,'offline-request',%s,200,123,10)''',
                (aid,aid,rid,rid,SKILL_RUN_TASK,MODEL,json.dumps(dict(audit_metadata=metadata))))
            conn.commit()
            self.assertFalse(fanout.real_trial_audits(conn,parent))
            metadata['stage']='object_scope'
            conn.execute('UPDATE llm_call_audit SET generation_params_json=%s WHERE audit_call_id=%s',
                (json.dumps(dict(audit_metadata=metadata)),aid));conn.commit()
            self.assertTrue(fanout.real_trial_audits(conn,parent))
            self.assertEqual(usage(conn,rid)['prompt_tokens'],123)
            conn.execute('UPDATE llm_call_audit SET prompt_tokens=NULL,status_code=500 WHERE audit_call_id=%s',(aid,));conn.commit()
            self.assertFalse(fanout.real_trial_audits(conn,parent))
            self.assertIsNone(usage(conn,rid)['prompt_tokens'])
            self.assertEqual(usage(conn,rid)['unknown_usage_attempts'],1)

    def test_one_format_repair_no_ack_and_resume_no_duplicate_scope_call(self):
        self.format_failure=True
        rid,report=self.exercise()
        self.assertEqual(len(self.scope_calls),2)
        self.assertEqual(self.scope_calls[0][1],self.scope_calls[1][1])
        self.assertEqual(self.calls,{})
        # Existing continuation API retains ledger and persisted scope snapshot.
        with self.connection() as conn:
            frozen=[json.loads(i['frozen_input_json'])['object'] for i in fanout.store.items(conn,rid) if i['profile']==fanout.PROFILE]
            real_build=runtime._build_tool_runtime_tool_set
            def build(**kw):
                from app.services.tool_runtime.registry import ToolDispatchResult
                tools=real_build(**kw);ctx=kw['run_ctx'].encounter_context
                tools.executors['patient_record_medication_list']=lambda args:ToolDispatchResult(dict(ok=True,
                    **{k:ctx[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                    items=frozen,total=len(frozen),next_cursor=None,status='complete'))
                return tools
            with patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build),patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*args:fn(*args)),patch.object(tasks,'_call_llm_with_tools',side_effect=lambda m,t,**k:self.scope_model(m,t,k)):
                reply=fanout.continue_parent(conn,rid,user_id=self.owner)
            self.assertEqual(reply['status'],'queued')
            row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        self.assertEqual(len(self.scope_calls),2)
        self.assertEqual(row['status'],'success',row['error_text'])
