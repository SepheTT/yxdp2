from tests.support import test_env  # noqa: F401
from dataclasses import replace
from pathlib import Path
import json
import uuid
import unittest
from unittest.mock import patch
from app.services import per_check_packet_service as packets, deep_agent_tool_runtime_service as runtime
from app.services.per_check_packet_contract import freeze_packet_version, INTERNAL_KEY
from app.services.patient_record_publish_service import version_fingerprint
from app.services.check_items_contract import COLUMNS, TABLE_MARKER
from app.services.common_result_exit_service import verify_submission
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.core.config import get_settings
from tests.unit import test_user_table_review as fixtures
from tests.unit.test_table_check_items import version


class PacketTablePG(unittest.TestCase):
    setUpClass=classmethod(fixtures.GenericTablePG.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.GenericTablePG.tearDownClass.__func__)
    connection=fixtures.GenericTablePG.connection
    setUp=fixtures.GenericTablePG.setUp

    def exercise(self,batch=False):
        from app.services import user_table_review as table, workflow_v2_iteration_store as store
        from app.core.database import dumps_json
        v=version(2)
        v.update(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',evidence_required=True,
            authoring_meta_json=dict(evidence_required=True),tool_runtime_tools_json=dict(enabled_tools=[]))
        v['skill_config']['packet_execution']=dict(mode=packets.PROFILE,packet_spec_version=1)
        v['skill_config']['shared_instructions']='合成共用口径'
        for c in v['output_schema']['result_contract']['checks']:
            c.update(source_quote='按用户写明的检查要求审核',input_scope=dict(complete_object=True),references=[])
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET runtime_mode=%s,execution_protocol=%s,skill_config_json=%s,output_schema_json=%s,authoring_meta_json=%s,tool_runtime_tools_json=%s WHERE skill_version_id=%s',
                (v['runtime_mode'],v['execution_protocol'],dumps_json(v['skill_config']),dumps_json(v['output_schema']),dumps_json(v['authoring_meta_json']),dumps_json(v['tool_runtime_tools_json']),self.sid))
            saved=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.sid,)).fetchone()
        if batch:
            table.prepare(self.ctx,self.inputs)
            with self.connection() as conn:objects=store.profile_items(conn,self.run_id,profile='user_table_review/v1',node='review_prescriptions')
            # The node id is a workflow-owned declaration; select the parent's table rows.
            if not objects:
                with self.connection() as conn:objects=[r for r in store.items(conn,self.run_id) if r['profile']=='user_table_review/v1']
        else:objects=[None]
        for entry in objects:
            rid=uuid.uuid4().hex
            frozen=freeze_packet_version(saved,run_id=rid,content_hash=version_fingerprint(saved))
            binding=dict(parent_run_id=self.run_id,item_key=entry['item_key']) if entry else None
            with self.connection() as conn:
                conn.execute('INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,parent_run_id,input_text,status,inputs_json,options_json,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                    (rid,self.sid,self.sid,self.user,self.run_id if batch else None,'合成药：10mg','running','{}',dumps_json({INTERNAL_KEY:frozen}),'2026-10-10T00:00:00+00:00'))
                if entry:store.update_table(conn,entry,status='running',retry=True,result=dict(child_run=dict(run_id=rid)))
                conn.commit()
                calls=[]
                advertised_basis = []
                def model(messages,tools,**kwargs):
                    from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
                    budget=ACTIVE_TOOL_LOOP_BUDGET.get();budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
                    body=json.loads(messages[1]['content']);calls.append(body)
                    self.assertEqual(len(tools),1);self.assertEqual(len(messages),2)
                    advertised_basis.append((
                        tools[0]['function']['parameters']['properties']['rows']['items']['properties']['basis'],
                        messages[0]['content'],
                    ))
                    original=body['originals'][0]
                    cells=dict(object_id=body['object_id'],check_id=body['check']['check_id'],conclusion_code='no_concern',conclusion='未见可疑',reason='【未见可疑】合成检查已完成',recommendation='')
                    args=dict(columns=COLUMNS,start_row=0,rows=[dict(cells=cells,basis=[dict(source_ref=original['source']['source_ref'],quote=original['text'])])])
                    return dict(tool_calls=[dict(id='one',function=dict(name='append_table_rows',arguments=json.dumps(args,ensure_ascii=False)))])
                cfg=replace(get_settings(),storage_root=Path(self.tmp.name),sandbox_staged_dir=Path(self.tmp.name))
                with patch.object(packets,'get_conn',self.connection),patch.object(runtime,'get_settings',return_value=cfg),patch.object(runtime,'stage_input_files',return_value=Path(self.tmp.name)), \
                    patch.object(runtime,'cleanup_staged_dir'),patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                    patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                    patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                    patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(self.tmp.name)/'artifacts'):
                    result=runtime.run_tool_runtime_agent(run_id=rid,system_prompt='合成任务',user_input='合成药：10mg',evidence_input={},bound_files=[],
                        agent_policy=dict(allow_code_execution=False,max_steps=4),version_meta=dict(saved),host_conn=conn,packet_snapshot=frozen,table_object_binding=binding,
                        run_tool_context=RunToolContext.from_run(run_id=rid,user_id=self.user,is_admin=False))
                self.assertEqual(len(calls),2)
                for body, (basis_schema, system_prompt) in zip(calls, advertised_basis):
                    self.assertEqual(bool(body['cell_refs']), batch)
                    if batch:
                        self.assertIn('cell_ref', basis_schema['items']['properties'])
                        self.assertIn('cell_ref', system_prompt)
                    else:
                        self.assertNotIn('cell_ref', json.dumps(basis_schema))
                        self.assertCountEqual(basis_schema['items']['required'], ['source_ref', 'quote'])
                        self.assertNotIn('cell_ref', system_prompt)
                self.assertEqual(result['output_object']['overall_verdict'],'合理')
                self.assertEqual(result['output_object']['completion']['resolved_pairs'],2)
                self.assertTrue(result['artifacts'])
                self.assertTrue(verify_submission(result,run_id=rid,version_id=self.sid,original_input={},check_input=True))
                self.assertTrue(all(c['originals']==calls[0]['originals'] for c in calls))

    def test_direct_table_uses_only_single_pair_and_seals_export(self):self.exercise()
    def test_existing_grouped_table_adapter_dispatches_only_its_object(self):self.exercise(batch=True)
