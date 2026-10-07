"""Exact material declarations and host reports survive both existing PG paths."""
from tests.support import test_env  # noqa: F401
import asyncio
from dataclasses import replace
from app.core.config import get_settings
from app.services import runtime_capability_catalog_service as catalog
import copy
import json
import unittest
import tempfile
from unittest.mock import patch
from app.services import skill_service as skills, general_task_service as tasks, skill_run_service as streams
from app.services.material_blocks.runtime import run_record_agent
from app.services.material_blocks.assembly import DeliverySet
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_runtime.patient_record_tool_catalog import deep_agent_schema, CATALOG
from tests.unit import test_skill_run_patient_record_result as saving
from tests.unit.test_general_authoring_patient_record import draft as authoring_draft
from tests.unit.test_patient_record_material_blocks import plan, declaration
from tests.unit import test_publish_patient_record_trial as publishing


class MaterialPG(unittest.TestCase):
    setUpClass=classmethod(saving.PatientReportSavingPG.setUpClass.__func__)
    tearDownClass=classmethod(saving.PatientReportSavingPG.tearDownClass.__func__)
    client=saving.s2.EncounterInputPGContracts.client
    connection=saving.PatientReportSavingPG.connection
    upload=saving.PatientReportSavingPG.upload
    encounter=saving.PatientReportSavingPG.encounter
    readable=saving.PatientReportSavingPG.readable
    setUp=saving.PatientReportSavingPG.setUp
    raw=saving.PatientReportSavingPG.raw
    launch=saving.PatientReportSavingPG.launch
    draft=saving.PatientReportSavingPG.draft
    reopen=saving.PatientReportSavingPG.reopen

    def test_exact_version_requirements_reach_material_runtime_on_real_launch_path(self):
        from app.services import deep_agent_tool_runtime_service as agent
        requirement='【用户已确认的专业要求】抗菌药物；切皮前 0.5–1 小时【用户要求结束】'
        self.version['logic_notes']=requirement
        with self.connection() as conn:
            run_id=self.launch(conn,False)
            with patch.object(agent,'run_tool_runtime_agent',return_value={'status':'success'}) as runtime, \
                    patch('app.services.patient_record_models.resolve_skill_run_model'):
                tasks._execute_deep_agent(run_id,self.version,'分析',None,conn=conn,run_user_id=self.owner)
            self.assertEqual(runtime.call_args.kwargs['version_meta']['record_check_requirements'],requirement)

    def test_save_rejects_bad_declarations_before_insert_and_preserves_exact_plan(self):
        payload=authoring_draft()['skill_spec']
        bundle=tempfile.TemporaryDirectory();self.addCleanup(bundle.cleanup)
        payload['bundle_root_path']=bundle.name
        payload['runtime_mode']='deep_agent';payload['runtime_adapter']='deep_agent';payload['execution_protocol']='tool_runtime_v1'
        payload['input_schema']=json.loads(self.version['input_schema_json'])
        payload['authoring_meta']={'evidence_required':True}
        payload['skill_config']={'material_plan':plan([declaration('record.original_pages',{'pages':[1]})])}
        with self.connection() as conn,patch.object(skills,'_run_deep_agent_preflight',return_value=('ready',None)), patch.object(catalog,'get_settings',return_value=replace(get_settings(),feature_general_engine=True,deep_agent_tool_runtime_enabled=True)):
            before=conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.sid,)).fetchone()['n']
            for mutation in ('unknown','type','budget'):
                bad=copy.deepcopy(payload)
                if mutation=='unknown':bad['skill_config']['material_plan']['blocks'][0]['block']='unknown'
                elif mutation=='type':bad['input_schema']['fields'][0]['type']='text'
                else:bad['skill_config']['material_plan']['limits']={'max_prompt_tokens':30001}
                with self.subTest(mutation=mutation),self.assertRaises(ValueError):skills.create_skill_version(conn,self.sid,bad)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.sid,)).fetchone()['n'],before)
            vid=skills.create_skill_version(conn,self.sid,payload,caller_is_admin=True)
            saved=conn.execute('SELECT skill_config_json FROM skill_versions WHERE skill_version_id=%s',(vid,)).fetchone()
            self.assertEqual(json.loads(saved['skill_config_json'])['record_reading_contract'], 'skill_loop_v1')
            from app.services.material_blocks.contracts import validate_plan
            self.assertEqual(json.loads(saved['skill_config_json'])['material_plan'],validate_plan(payload['skill_config']['material_plan'],payload['input_schema']))
            from app.services.patient_record_publish_service import version_fingerprint
            changed={**self.version,'skill_config_json':json.dumps(payload['skill_config'])}
            self.assertNotEqual(version_fingerprint(self.version),version_fingerprint(changed))

    def test_prefetch_not_completed_persists_and_reopens_both_startup_paths(self):
        material_plan=plan([declaration('record.original_pages',{'pages':[1]})])
        self.version['skill_config_json']=json.dumps({'material_plan':material_plan})
        for stream in (True,False):
            with self.connection() as conn:
                run_id=self.launch(conn,stream)
                frozen=conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                self.assertEqual(json.loads(frozen['skill_version_snapshot_json'])['_material_plan_snapshot']['plan'],material_plan)
                context,registry,draft=self.draft(conn,run_id)
                source=draft['facts'][0]['record_refs'][0]['source_ref']
                from app.services import patient_record_qa_evidence as evidence
                record=evidence.lookup(conn,context,source)
                conn.commit()
                material_plan=plan([declaration('record.original_pages',{'pages':[1]})])
                self.version['skill_config_json']=json.dumps({'material_plan':material_plan})
                tool_set=RuntimeToolSet(schemas=[deep_agent_schema(CATALOG['patient_record_read_original'])],executors={
                    'patient_record_read_original':lambda args:ToolDispatchResult({'ok':True,'items':[dict(text=record['excerpt'],source=record)]})})
                result,steps=run_record_agent(conn=conn,run_id=run_id,context=context,version_meta={
                    **self.version},prompt='仅核对来源',user_input='分析',tool_set=tool_set,registry=registry,
                    call_model=lambda *a,**kw:{'content':json.dumps({'encounter_ref':{'encounter_id':self.eid,'version_id':self.vid},
                        'facts':[{'fact_id':'f1','dimension':'other','record_refs':[{'source_ref':source}]}],
                        'issues':[],'ledger':[],'gaps':[]})},llm_kwargs={},source_context={})
                self.assertEqual(result['status'],'success');self.assertEqual(result['output_object']['analysis_completion'],'not_completed')
                result.update(artifacts=[],trace={'steps':steps,'patient_record_report':result['audit']})
                conn.commit()
            if stream:
                with patch.object(streams,'get_conn',self.connection):streams._update_run_success(run_id,result,runtime_mode='deep_agent')
            else:
                with patch.object(tasks,'get_conn',self.connection),patch.object(tasks,'_execute_deep_agent',return_value=result):
                    tasks._run_task(run_id,{'input_text':'分析'},self.version)
            self.reopen(run_id,result)
            with self.connection() as conn:
                detail=tasks.get_general_task(conn,run_id)
                self.assertNotIn('_material_plan_snapshot',detail['skill_version_snapshot'])


class NotCompletedTrialPG(unittest.TestCase):
    setUpClass=classmethod(publishing.TrialGatePG.setUpClass.__func__)
    tearDownClass=classmethod(publishing.TrialGatePG.tearDownClass.__func__)
    client=publishing.TrialGatePG.client
    connection=publishing.TrialGatePG.connection
    upload=publishing.TrialGatePG.upload
    encounter=publishing.TrialGatePG.encounter
    readable=publishing.TrialGatePG.readable
    raw=publishing.TrialGatePG.raw
    launch=publishing.TrialGatePG.launch
    setUp=publishing.TrialGatePG.setUp
    valid_report=publishing.TrialGatePG.valid_report
    remote_fixture=publishing.TrialGatePG.remote_fixture
    ready=publishing.TrialGatePG.ready

    def test_not_completed_report_never_qualifies_as_trial_proof(self):
        from app.services.patient_record_publish_service import trial_proof
        with self.connection() as conn:
            report=self.valid_report(conn)['output_object'];self.remote_fixture(conn)
            report['analysis_completion']='not_completed'
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',(json.dumps(report),self.run_id))
            conn.execute('UPDATE skill_versions SET last_dryrun_run_id=%s WHERE skill_version_id=%s',(self.run_id,self.svid))
            with self.assertRaisesRegex(ValueError,'encounter_trial_analysis_not_completed'):
                trial_proof(conn,self.sid,self.svid,self.run_id)
            self.assertEqual(self.ready(conn).reason,'encounter_trial_analysis_not_completed')
