"""Both authoring transports converge with manifest import and exact PG snapshots."""
from tests.support import test_env  # noqa: F401
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import unittest
import uuid
from unittest.mock import MagicMock, patch
from app.core.config import get_settings
from app.schemas.general_authoring import GeneralAuthoringModelDraft, GenerateAuthoringDraftRequest
from app.services import general_authoring_service as service, general_authoring_session_service as sessions
from app.services import skill_service as skills, local_skill_package_service as packages
from app.services import runtime_capability_catalog_service as catalog, general_task_service as tasks
from app.services.material_blocks.templates import INPUT, REPORT, TEMPLATES
from app.services.patient_record_publish_service import version_fingerprint, trial_proof
from tests.unit.test_general_authoring_patient_record import draft
from tests.unit.test_general_authoring_service import _FakeRedis
from tests.unit import test_skill_run_encounter_contract as pg
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore


def template_draft():
    value=draft();spec=value['skill_spec']
    spec.update(template=TEMPLATES[0].reference(),material_plan=TEMPLATES[0].default_plan(),
        input_schema={'source':'prompt_editor',**deepcopy(INPUT)},
        output_schema={'source':'prompt_editor',**deepcopy(REPORT)},tool_runtime_tools=[])
    value.update(draft_id=uuid.uuid4().hex,request_id='fixture',resources=[])
    return value


def declaration_bytes(config):
    # Canonical declaration serialization, excluding unrelated Skill config.
    return json.dumps({k:config[k] for k in ('template','material_plan')},ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()


class CreationPG(unittest.TestCase):
    setUpClass=classmethod(pg.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass=classmethod(pg.EncounterInputPGContracts.tearDownClass.__func__)
    def setUp(self):
        pg.EncounterInputPGContracts.setUp(self)
        fixture = patch.object(catalog, 'get_settings', return_value=replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True))
        fixture.start(); self.addCleanup(fixture.stop)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
    connection=pg.EncounterInputPGContracts.connection
    upload=pg.EncounterInputPGContracts.upload
    encounter=pg.EncounterInputPGContracts.encounter
    readable=pg.EncounterInputPGContracts.readable
    client=pg.EncounterInputPGContracts.client

    def test_package_import_apply_snapshot_fingerprint_byte_identical(self):
        value=template_draft()
        # Both schema/setter paths pass the same normalizer; Apply is real.
        parsed=GeneralAuthoringModelDraft.model_validate({k:v for k,v in value.items() if k not in ("draft_id","request_id","resources")}).model_dump(by_alias=True)
        value['skill_spec']=parsed['skill_spec']
        manifest={k:value['skill_spec'][k] for k in ('template','material_plan','input_schema','output_schema',
            'runtime_mode','execution_protocol','tool_runtime_tools','evidence_required')}
        manifest.update(pack_format='deep_agent_bundle',schema_version='1.0')
        with self.connection() as conn,patch.object(skills,'_run_deep_agent_preflight',return_value=('ready',None)):
            studio=service._apply_deep_agent_skill(conn,draft=value,user_id=self.owner,is_admin=True)
            files=[packages.LocalPackageUpload('SKILL.md',b'---\nname: Package fixture\nexecution_profile: general_flexible\n---\nCheck record.'),
                   packages.LocalPackageUpload('skill.pkg.json',json.dumps(manifest,ensure_ascii=False).encode()),
                   packages.LocalPackageUpload('method.md',b'User scope',relative_path='references/method.md')]
            imported=packages.import_local_skill_package(conn,owner_user_id=self.owner,files=files)
            # Import retained original manifest bytes, not only a summary.
            from pathlib import Path
            package=conn.execute('SELECT bundle_root_path FROM skill_packages WHERE package_id=%s',(imported['package_id'],)).fetchone()
            retained=json.loads((Path(package['bundle_root_path'])/'skill.pkg.json').read_text())
            self.assertEqual(retained['template'],manifest['template']);self.assertEqual(retained['material_plan'],manifest['material_plan'])
            dev=packages.materialize_local_skill_package(conn,package_id=imported['package_id'],owner_user_id=self.owner,is_admin=True)
            rows=[conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(r['version_id'],)).fetchone() for r in (studio,dev)]
            configs=[json.loads(r['skill_config_json']) for r in rows]
            self.assertEqual(declaration_bytes(configs[0]),declaration_bytes(configs[1]))
            baseline=sessions.project_baseline_snapshot(conn,skill_id=studio['skill_id'],version_id=studio['version_id'],user_id=self.owner,is_admin=True)['snapshot']
            self.assertEqual(declaration_bytes(baseline['skill_spec']),declaration_bytes(configs[0]))
            revised=deepcopy(baseline);revised['skill_spec']['material_plan']['limits']['max_prompt_tokens']=20000
            self.assertIn('skill_spec.material_plan',[e['path'] for e in sessions.build_diff(baseline,revised)['entries']])
            self.assertNotEqual(sessions.snapshot_hash(baseline),sessions.snapshot_hash(revised))
            # Actually launch admin Studio previews (do not consume model streams).
            from app.services import skill_run_service as streams
            snapshots=[]
            for row in rows:
                skill=conn.execute('SELECT * FROM skills WHERE skill_id=%s',(row['skill_id'],)).fetchone()
                run_id,_=asyncio.run(streams.stream_skill_run(conn,skill,row,user_id=self.owner,is_admin=True,
                    inputs={'encounter':{'encounter_id':self.eid,'version_id':self.vid}},run_purpose='studio_eval',lifecycle_enforcement='allow_non_active'))
                frozen=conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                snapshots.append(json.loads(frozen['skill_version_snapshot_json']))
            for row,cfg,snapshot in zip(rows,configs,snapshots):
                frozen=snapshot['_material_plan_snapshot']
                self.assertEqual(declaration_bytes(cfg),declaration_bytes({'template':frozen['template'],'material_plan':frozen['plan']}))
                self.assertEqual(snapshot['encounter_trial_content_hash'],version_fingerprint(row))
                self.assertFalse(row['is_published'])
            # With all other fingerprint inputs fixed, both declaration paths hash identically.
            self.assertEqual(version_fingerprint({**rows[0],'skill_config_json':rows[1]['skill_config_json']}),version_fingerprint(rows[0]))
            before=snapshots[0]['encounter_trial_content_hash']
            run={'run_purpose':'studio_eval','skill_id':rows[0]['skill_id'],'skill_version_id':rows[0]['skill_version_id'],
                 'skill_version_snapshot_json':json.dumps(snapshots[0])}
            for key in ('material_plan','template'):
                mutated=deepcopy(configs[0])
                if key=='material_plan':mutated[key]['limits']['max_prompt_tokens']=20000
                else:mutated[key]['version']=2
                changed={**rows[0],'skill_config_json':json.dumps(mutated)}
                self.assertNotEqual(version_fingerprint(changed),before)
                with patch('app.services.patient_record_publish_service.fetch_one',side_effect=[changed,run]),self.assertRaisesRegex(ValueError,'encounter_trial_version_changed'):
                    trial_proof(conn,changed['skill_id'],changed['skill_version_id'],'run')
            # Inline re-save preserves both declarations when config was omitted.
            spec=value['skill_spec'];payload={k:spec[k] for k in ('input_schema','output_schema','runtime_mode','execution_protocol','tool_runtime_tools')}
            payload.update(runtime_adapter='deep_agent',authoring_meta={'evidence_required':True},bundle_root_path=rows[0]['bundle_root_path'])
            saved=skills.create_skill_version(conn,rows[0]['skill_id'],payload,caller_is_admin=True)
            cfg=json.loads(conn.execute('SELECT skill_config_json FROM skill_versions WHERE skill_version_id=%s',(saved,)).fetchone()['skill_config_json'])
            self.assertEqual(declaration_bytes(configs[0]),declaration_bytes(cfg))

    def test_trial_member_cannot_save_or_preview_before_any_run(self):
        value=template_draft()
        with self.connection() as conn,patch.object(skills,'_run_deep_agent_preflight',return_value=('ready',None)):
            before=conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n']
            with self.assertRaisesRegex(ValueError,'trial_admin_required'):
                service._apply_deep_agent_skill(conn,draft=value,user_id=self.owner,is_admin=False)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skills').fetchone()['n'],before)
            result=service._apply_deep_agent_skill(conn,draft=value,user_id=self.owner,is_admin=True)
            row=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],)).fetchone()
            from app.services import skill_run_service as streams
            skill=conn.execute('SELECT * FROM skills WHERE skill_id=%s',(result['skill_id'],)).fetchone()
            before=conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            with self.assertRaisesRegex(ValueError,'trial_admin_required'):
                asyncio.run(streams.stream_skill_run(conn,skill,row,user_id=self.owner,is_admin=False,
                    inputs={'encounter':{'encounter_id':self.eid,'version_id':self.vid}},run_purpose='studio_eval',lifecycle_enforcement='allow_non_active'))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'],before)

    def test_stale_approved_member_saves_previews_and_publishes(self):
        from app.services import skill_run_service as streams
        from app.services import patient_record_skill_input as inputs
        value = template_draft()
        template = TEMPLATES[1]  # The historically approved general record template.
        value['skill_spec'].update(template=template.reference(), material_plan=template.default_plan(),
            input_schema={'source': 'prompt_editor', **template.catalog()['input_schema']},
            output_schema={'source': 'prompt_editor', **template.catalog()['output_schema']})
        policy, index = catalog._load_catalog_metadata()
        records = [r.model_copy(update={'implementation_hash': 'previous-code-hash'}) if r.status == 'passed' else r
                   for r in index.records]
        with self.connection() as conn, \
             patch.object(catalog, '_load_catalog_metadata', return_value=(policy, index.model_copy(update={'records': records}))), \
             patch.object(skills, '_run_deep_agent_preflight', return_value=('ready', None)):
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            result = service._apply_deep_agent_skill(conn, draft=value, user_id=self.owner, is_admin=False)
            row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()
            skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (result['skill_id'],)).fetchone()
            public = catalog.build_runtime_capability_catalog(conn, user_id=self.owner, include_resources=False)
            marked = next(t for t in public['templates'] if t['variant'] == template.variant)
            self.assertEqual(marked['catalog_status'], 'accepted')
            self.assertTrue(marked['acceptance_stale'])
            # Reach the input owner after the real studio_eval gate; no model run is needed.
            with patch.object(inputs, 'parse_input', side_effect=RuntimeError('preview-gate-passed')) as parse:
                with self.assertRaisesRegex(RuntimeError, 'preview-gate-passed'):
                    asyncio.run(streams.stream_skill_run(conn, skill, row, user_id=self.owner, is_admin=False,
                        inputs={}, run_purpose='studio_eval', lifecycle_enforcement='allow_non_active'))
                parse.assert_called_once()
            # Per-skill result approval is a separate prerequisite, unchanged by catalog drift.
            with self.assertRaisesRegex(ValueError, 'encounter_trial_run_required'):
                skills.publish_version(conn, result['skill_id'], result['version_id'], 'fixture',
                    user_id=self.owner, is_admin=False)
            with patch('app.services.patient_record_publish_service.encounter_publish_readiness', return_value=None):
                skills.publish_version(conn, result['skill_id'], result['version_id'], 'fixture',
                    user_id=self.owner, is_admin=False)
            saved = conn.execute('SELECT is_published FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()
            self.assertTrue(saved['is_published'])

    def test_one_shot_fake_reads_generated_catalog_and_unknown_block_rejected(self):
        settings=replace(get_settings(),feature_general_engine=True,deep_agent_tool_runtime_enabled=True)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.owner,))
            observed=[]
            class Fake:
                def call_structured_exact(fake,**kw):
                    cat=kw['context']['runtime_capability_catalog'];observed.append(cat)
                    chosen=cat['templates'][0]
                    value=template_draft();value['skill_spec'].update(template={k:chosen[k] for k in ('id','version','variant')},
                        material_plan=chosen['default_material_plan'])
                    if len(observed)>1:value['skill_spec']['material_plan']['blocks'][0]['block']='invented'
                    return {k:v for k,v in value.items() if k not in ("draft_id","request_id","resources")},{}
            with patch.object(catalog,'get_settings',return_value=settings),patch.object(service,'resolve_provider_for_exact_task_route'),patch.object(service,'route_is_available',return_value=True),patch.object(service,'_runtime_model_ready',return_value=True):
                result=service.generate_authoring_draft(conn,payload=GenerateAuthoringDraftRequest(request_id='l5-known',object_type='skill',description='检查一份病历'),
                    user_id=self.owner,is_admin=True,store=GeneralAuthoringDraftStore(_FakeRedis()),llm_client=Fake())
                self.assertEqual(result['skill_spec']['template'],TEMPLATES[0].reference())
                self.assertTrue(result['skill_spec']['material_plan']['medication_kb_lookup'])
                refused=service.generate_authoring_draft(conn,payload=GenerateAuthoringDraftRequest(request_id='l5-unknown',object_type='skill',description='未知材料需求'),
                    user_id=self.owner,is_admin=True,store=GeneralAuthoringDraftStore(_FakeRedis()),llm_client=Fake())
                self.assertEqual(refused['turn_type'],'refuse')
                self.assertIn('不支持',refused['assistant_text'])
                self.assertNotIn('draft_id',refused)
            self.assertEqual(observed[0]['templates'][0]['default_material_plan'],TEMPLATES[0].default_plan())


class ConversationalFake(unittest.TestCase):
    def test_fake_tool_model_selects_only_catalog_and_reports_gap(self):
        settings=replace(get_settings(),feature_general_engine=True,deep_agent_tool_runtime_enabled=True)
        calls=[]
        class Fake:
            def chat_tools_exact(fake,**kw):
                calls.append(kw)
                cat=json.loads(kw['messages'][1]['content'])['runtime_capability_catalog']
                t=cat['templates'][0]
                def call(name,args):return {'id':str(len(calls))+name,'name':name,'arguments':json.dumps(args)}
                if len(calls)==1:
                    spec=template_draft()['skill_spec'];spec.pop('bundle_files')
                    spec.update(template={k:t[k] for k in ('id','version','variant')},material_plan=t['default_material_plan'])
                    spec['input_schema'].pop('source');spec['output_schema'].pop('source')
                    actions=[call('set_skill_identity',{'display_name':'检查病历','description':'有限检查'}),call('set_skill_spec',spec),
                             call('put_bundle_file',{'path':'references/method.md','content':'专业检查要点'})]
                elif len(calls)==2:actions=[call('validate_skill_candidate',{})]
                else:actions=[call('finalize_skill_candidate',{'summary':'已按目录选材料；视频观察不在材料目录中，是缺口，未加入检查。'})]
                return {'content':'','tool_calls':actions,'raw_tool_calls':[]}
        with patch.object(catalog,'get_settings',return_value=settings),patch.object(catalog,'fetch_one',return_value={'role':'admin','access_profile':'standard','is_active':True}),patch('app.services.managed_external_connection_service.build_operation_catalog',return_value={}):
            value,summary,trace=sessions._run_skill_turn(MagicMock(),session={'session_id':'fixture','operation':'create','resources':[]},message='检查一份病历，还想看视频',resolved=MagicMock(),llm_client=Fake(),user_id='admin')
        self.assertEqual(value['skill_spec']['template'],TEMPLATES[0].reference())
        self.assertTrue(value['skill_spec']['material_plan']['medication_kb_lookup'])
        self.assertTrue(all(d['block'] in {b['id'] for b in json.loads(calls[0]['messages'][1]['content'])['runtime_capability_catalog']['material_blocks']} for d in value['skill_spec']['material_plan']['blocks']))
        self.assertIn('缺口',summary);self.assertNotIn('video',json.dumps(value))
        self.assertNotIn('record.key_labs',sessions._SKILL_SYSTEM_PROMPT)
