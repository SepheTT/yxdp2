"""S5 creation contracts; all transports are fake and resources are synthetic."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch
from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.general_authoring import GeneralAuthoringModelDraft, SkillDraftSpec
from app.services import general_authoring_session_service as sessions, general_authoring_service as service, skill_service as skills
from app.services import runtime_capability_catalog_service as catalog
from app.services.general_authoring_agent_service import SkillCandidateTools, _SKILL_TOOL_SCHEMAS
from tests.unit.test_general_authoring_service import _default_model_draft


def draft():
    result = _default_model_draft()
    result['skill_spec'] = {
        'runtime_mode': 'deep_agent', 'execution_protocol': 'tool_runtime_v1', 'evidence_required': True,
        'input_schema': {'source': 'prompt_editor', 'fields': [
            {'key': 'record', 'label': '一次就诊', 'type': 'encounter', 'required': True}]},
        'output_schema': {'source': 'prompt_editor', 'fields': [], 'model_config': {},
            'result_contract': {'kind': 'json', 'description': '病历报告', 'required_keys': ['facts','issues','gaps']}},
        'system_prompt': '按用户范围阅读病历，输出宿主报告，待药师审核。',
        'tool_runtime_tools': ['patient_record_medication_list', 'patient_record_read_original', 'search_skill_kb'],
        'bundle_files': [{'path': 'references/method.md', 'content': '用户定义的检查范围；无专科规则。'}],
    }
    return result


class CreationContracts(unittest.TestCase):
    def test_catalog_and_both_prompts_declare_host_report_format(self):
        from app.services import patient_record_result_contract as reports
        statement = reports.authoring_format_statement()
        self.assertIn('encounter_ref/facts/issues/notes/ledger/gaps', statement)
        self.assertIn('skill 不自定义顶层输出字段', statement)
        projection = catalog.build_runtime_capability_catalog(role='admin')
        encounter = next(t for t in projection['input_types'] if t['id'] == 'encounter')
        self.assertIn(statement, encounter['description'])
        self.assertIn(statement, sessions._SKILL_SYSTEM_PROMPT)
        prompt = Path(__file__).resolve().parents[2] / 'app/llm/prompts/tasks/general_capability_authoring_v1.md'
        self.assertIn(statement, prompt.read_text())

    def test_custom_report_fields_are_normalized_with_advisory(self):
        value = draft()
        value['skill_spec']['output_schema']['result_contract'] = {
            'kind': 'json', 'description': '自定义报告',
            'required_keys': ['report_title', 'encounter_summary', 'medication_ledger', 'issues', 'evidence_gaps', 'disclaimer'],
        }
        self.assertEqual(sessions.validate_skill_candidate(value), [])
        contract = value['skill_spec']['output_schema']['result_contract']
        self.assertEqual(contract['kind'], 'patient_record_report')
        self.assertFalse(contract.get('required_keys'))
        warnings = sessions.candidate_validation_warnings(value, session={})
        self.assertIn('已改用系统规定的病历报告格式', [w['message'] for w in warnings])
        self.assertIn('evidence_source_missing', [w['code'] for w in warnings])
        parsed = GeneralAuthoringModelDraft.model_validate(draft())
        self.assertEqual(parsed.skill_spec.output_schema.result_contract.kind, 'patient_record_report')

    def test_non_encounter_contract_is_unchanged(self):
        value = _default_model_draft()
        value['skill_spec']['output_schema']['result_contract'] = {
            'kind': 'json', 'description': '普通结果', 'required_keys': ['answer'],
        }
        before = deepcopy(value)
        self.assertEqual(sessions.validate_skill_candidate(value), [])
        self.assertEqual(value, before)
        self.assertEqual(sessions.candidate_validation_warnings(value, session={}), [])

    def test_encounter_input_only_and_tool_context_rejection(self):
        self.assertEqual(GeneralAuthoringModelDraft.model_validate(draft()).skill_spec.tool_runtime_tools,
                         draft()['skill_spec']['tool_runtime_tools'])
        for mutation in ('output', 'unknown', 'no_context', 'optional', 'no_evidence', 'wrong_runtime'):
            value = draft(); spec = value['skill_spec']
            if mutation == 'output': spec['output_schema']['fields'] = spec['input_schema']['fields']
            if mutation == 'unknown': spec['tool_runtime_tools'] = ['invented_tool']
            if mutation == 'no_context': spec['input_schema']['fields'][0]['type'] = 'text'
            if mutation == 'optional': spec['input_schema']['fields'][0]['required'] = False
            if mutation == 'no_evidence': spec['evidence_required'] = False
            if mutation == 'wrong_runtime': spec['execution_protocol'] = 'code_block_v1'
            with self.subTest(mutation=mutation), self.assertRaises(ValidationError):
                GeneralAuthoringModelDraft.model_validate(value)
            self.assertTrue(sessions.validate_skill_candidate(value))

    def test_setter_and_one_shot_share_normalization(self):
        value = draft(); spec = deepcopy(value['skill_spec']); files = spec.pop('bundle_files')
        spec['input_schema'].pop('source'); spec['output_schema'].pop('source'); spec['output_schema'].pop('model_config')
        tools = SkillCandidateTools(candidate={'object_type':'skill','display_name':'测试','description':'测试','skill_spec':{}},
            operation='create', allowed_resources={}, validate=sessions.validate_skill_candidate)
        tools.execute('set_skill_spec', spec)
        for file in files: tools.execute('put_bundle_file', file)
        self.assertEqual(tools.execute('validate_skill_candidate', {})['valid'], True)
        generated = SkillDraftSpec.model_validate(tools.candidate['skill_spec']).model_dump(by_alias=True)
        expected = SkillDraftSpec.model_validate(value['skill_spec']).model_dump(by_alias=True)
        self.assertEqual(generated, expected)
        schema = _SKILL_TOOL_SCHEMAS['set_skill_spec']['properties']
        self.assertIn('encounter', schema['input_schema']['properties']['fields']['items']['properties']['type']['enum'])
        self.assertNotIn('encounter', schema['output_schema']['properties']['fields']['items']['properties']['type']['enum'])

    def test_catalog_is_refreshed_every_turn_and_no_resource_or_secret_fields(self):
        settings = replace(get_settings(), feature_general_engine=True)
        with patch.object(catalog, 'get_settings', return_value=settings):
            projection = catalog.build_runtime_capability_catalog(role='admin')
        self.assertEqual(len(projection['tools']), 10)
        self.assertTrue(all(t['available'] for t in projection['tools']))
        self.assertEqual({t['effect'] for t in projection['tools']}, {'read'})
        for forbidden in ('endpoint', 'api_key', 'credential', 'patient_id'):
            self.assertNotIn(forbidden, json.dumps(projection))
        with patch.object(catalog, 'get_settings', return_value=replace(settings, feature_general_engine=False)):
            self.assertTrue(all(t['unavailable_reason']=='general_engine_disabled' for t in catalog.build_runtime_capability_catalog(role='admin')['tools']))
        with patch.object(catalog, 'get_settings', return_value=replace(settings, deep_agent_tool_runtime_enabled=False)):
            self.assertTrue(all(t['unavailable_reason']=='tool_runtime_disabled' for t in catalog.build_runtime_capability_catalog(role='admin')['tools']))
        with patch.object(catalog,'get_settings',return_value=settings):
            self.assertTrue(all(not t['available'] for t in catalog.build_runtime_capability_catalog(role='viewer')['tools']))
            builders = catalog.patient_tools.tool_catalog()
            builders.pop('patient_record_read_original')
            with patch.object(catalog.patient_tools, 'tool_catalog', return_value=builders):
                missing = catalog.build_runtime_capability_catalog(role='admin')['tools']
            self.assertFalse(next(t for t in missing if t['id']=='patient_record_read_original')['available'])
            self.assertTrue(next(t for t in missing if t['id']=='patient_record_overview')['available'])
        seen = []
        class Loop:
            def __init__(self, **kw): pass
            def run(self, **kw):
                seen.append(json.loads(kw['user_message'])['runtime_capability_catalog'])
                return {'summary':'fixture','trace':[]}
        with patch('app.services.managed_external_connection_service.build_operation_catalog',return_value={}), \
             patch.object(sessions,'AuthoringToolLoop',Loop), \
             patch.object(catalog,'build_runtime_capability_catalog',side_effect=[projection,{**projection,'schema_version':'fresh'}]) as read:
            for _ in range(2):
                sessions._run_skill_turn(MagicMock(),session={'current_valid_snapshot':draft(),'session_id':'s'},
                    message='修改',resolved=MagicMock(),llm_client=MagicMock(),user_id='u')
        self.assertEqual(read.call_count,2)
        self.assertEqual([s['schema_version'] for s in seen], ['runtime_capability_catalog_v2','fresh'])

    def test_tool_only_change_is_reviewable(self):
        before = draft(); after = deepcopy(before); after['skill_spec']['tool_runtime_tools'] = ['patient_record_overview']
        self.assertIn('skill_spec.tool_runtime_tools', [entry['path'] for entry in sessions.build_diff(before,after)['entries']])

    def test_model_cannot_submit_approval(self):
        value = draft(); value['skill_spec']['encounter_trial_approval'] = {'approved_by':'model'}
        with self.assertRaises(ValidationError): GeneralAuthoringModelDraft.model_validate(value)

from tests.unit import test_skill_run_encounter_contract as s2


class CreationApplyPG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    client = s2.EncounterInputPGContracts.client

    def setUp(self):
        s2.EncounterInputPGContracts.setUp(self)
        fixture = patch.object(catalog, 'get_settings', return_value=replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True))
        fixture.start(); self.addCleanup(fixture.stop)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))

    def test_apply_host_record_candidate_without_sandbox_uses_real_preflight(self):
        import uuid
        value = draft()
        value.update(draft_id=uuid.uuid4().hex, request_id='fixture', resources=[])
        value['skill_spec']['tool_runtime_tools'] = [*catalog.patient_tools.CATALOG, 'search_skill_kb']
        value['skill_spec']['input_schema']['fields'].append(
            {'key': 'focus_note', 'type': 'textarea', 'required': False})
        value['skill_spec']['bundle_files'] = [
            {'path': 'execution_protocol.md', 'content': 'Read host record tools and return the host report.'}]
        with self.connection() as conn, patch('subprocess.run', return_value=MagicMock(returncode=1)):
            result = service._apply_deep_agent_skill(conn, draft=value, user_id=self.owner, is_admin=True)
            row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                               (result['version_id'],)).fetchone()
            self.assertEqual(row['runtime_status'], 'ready')
            self.assertEqual(row['is_published'], 0)
            self.assertEqual(json.loads(row['tool_runtime_tools_json'])['enabled_tools'],
                             value['skill_spec']['tool_runtime_tools'])

    def test_apply_script_record_candidate_still_requires_sandbox(self):
        import uuid
        value = draft()
        value.update(draft_id=uuid.uuid4().hex, request_id='fixture', resources=[])
        value['skill_spec']['system_prompt'] += ' Run /skill/scripts/check.py.'
        value['skill_spec']['bundle_files'].append({'path': 'scripts/check.py', 'content': 'print(1)'})
        with self.connection() as conn, patch('subprocess.run', return_value=MagicMock(returncode=1)):
            with self.assertRaisesRegex(ValueError, 'deep_agent_preflight_failed:.*sandbox'):
                service._apply_deep_agent_skill(conn, draft=value, user_id=self.owner, is_admin=True)

    def assert_version(self, conn, result):
        from app.core.database import fetch_one
        row = fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(result['version_id'],))
        self.assertEqual(json.loads(row['tool_runtime_tools_json'])['enabled_tools'], draft()['skill_spec']['tool_runtime_tools'])
        self.assertEqual(json.loads(row['input_schema_json'])['fields'][0]['type'],'encounter')
        contract = json.loads(row['output_schema_json'])['result_contract']
        self.assertEqual(contract['kind'],'patient_record_report')
        self.assertFalse(contract.get('required_keys'))
        self.assertTrue(json.loads(row['authoring_meta_json'])['evidence_required'])
        self.assertEqual(row['runtime_adapter'],'deep_agent')
        self.assertEqual(row['is_published'],0)
        self.assertNotIn('encounter_trial_approval',json.loads(row['authoring_meta_json']))
        return row

    def test_apply_and_development_package_persist_same_contract(self):
        from app.services import local_skill_package_service as packages
        import uuid
        value = draft(); value.update(draft_id=uuid.uuid4().hex,request_id='fixture',resources=[])
        value['skill_spec']['output_schema']['result_contract']['required_keys'] = ['report_title', 'medication_ledger']
        with self.connection() as conn, patch.object(skills,
                '_run_deep_agent_preflight',return_value=('ready',None)):
            result = service._apply_deep_agent_skill(conn,draft=value,user_id=self.owner,is_admin=True)
            studio = self.assert_version(conn,result)
            spec = value['skill_spec']
            manifest = {k:spec[k] for k in ('input_schema','output_schema','tool_runtime_tools','runtime_mode','execution_protocol','evidence_required')}
            manifest = deepcopy(manifest)
            manifest['output_schema']['result_contract'] = {
                'kind': 'json', 'description': '开发包旧声明',
                'required_keys': ['encounter_ref', 'facts', 'issues', 'ledger', 'gaps'],
            }
            uploads = [packages.LocalPackageUpload('SKILL.md',b'---\nname: Record fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\nexecution_protocol: tool_runtime_v1\n---\nRead record facts.') ,
                packages.LocalPackageUpload('skill.pkg.json',json.dumps(manifest).encode()),
                packages.LocalPackageUpload('method.md',b'User scope.',relative_path='references/method.md')]
            imported=packages.import_local_skill_package(conn,owner_user_id=self.owner,files=uploads)
            materialized=packages.materialize_local_skill_package(conn,package_id=imported['package_id'],owner_user_id=self.owner,is_admin=True)
            development=self.assert_version(conn,materialized)
            self.assertIn('已改用系统规定的病历报告格式',
                          [w['message'] for w in json.loads(development['validation_messages_json'])])
            for field in ('input_schema_json','tool_runtime_tools_json','runtime_mode','execution_protocol'):
                self.assertEqual(studio[field],development[field])
            # Unknown/contextless declarations rejected during import, before staging.
            for bad in ('unknown','contextless','output_encounter'):
                payload=deepcopy(manifest)
                if bad=='unknown':payload['tool_runtime_tools']=['fake']
                if bad=='contextless':payload['input_schema']['fields'][0]['type']='text'
                if bad=='output_encounter':payload['output_schema']['fields']=payload['input_schema']['fields']
                files=[uploads[0],packages.LocalPackageUpload('skill.pkg.json',json.dumps(payload).encode())]
                with self.subTest(bad=bad),self.assertRaises(ValueError):
                    packages.import_local_skill_package(conn,owner_user_id=self.owner,files=files)

    def test_version_creation_normalizes_custom_contract(self):
        value = draft()['skill_spec']
        value['output_schema']['result_contract']['required_keys'] = ['report_title']
        value['authoring_meta'] = {'evidence_required': True}
        value['bundle_root_path'] = str(get_settings().uploads_dir / 'fixture-bundle')
        with self.connection() as conn:
            version_id = skills.create_skill_version(conn, self.sid, value, caller_is_admin=True)
            row = self.assert_version(conn, {'version_id': version_id})
            self.assertIn('已改用系统规定的病历报告格式',
                          [m.get('message') for m in json.loads(row['validation_messages_json']) if isinstance(m, dict)])

    def test_step6a_development_package_import_normalizes_legacy_json(self):
        from app.services import local_skill_package_service as packages
        from app.core.database import fetch_one
        root = Path(__file__).resolve().parents[3] / 'tasks/patient-record-platform/skills/inpatient-medication-review'
        uploads = [packages.LocalPackageUpload(path.name, path.read_bytes(), relative_path=str(path.relative_to(root)))
                   for path in sorted(root.rglob('*')) if path.is_file()]
        with self.connection() as conn, patch.object(skills, '_run_deep_agent_preflight', return_value=('ready', None)):
            imported = packages.import_local_skill_package(conn, owner_user_id=self.owner, files=uploads)
            result = packages.materialize_local_skill_package(conn, package_id=imported['package_id'], owner_user_id=self.owner, is_admin=True)
            row = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],))
            contract = json.loads(row['output_schema_json'])['result_contract']
            self.assertEqual(contract['kind'], 'patient_record_report')
            self.assertFalse(contract.get('required_keys'))
            self.assertEqual(row['is_published'], 0)

    def test_one_shot_receives_projection_and_matches_conversational_spec(self):
        from app.schemas.general_authoring import GenerateAuthoringDraftRequest
        from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore
        from tests.unit.test_general_authoring_service import _FakeRedis
        client=MagicMock();client.call_structured_exact.return_value=(draft(),{})
        with self.connection() as conn, patch.object(catalog,'get_settings',return_value=replace(get_settings(),feature_general_engine=True)), \
             patch.object(service,'resolve_provider_for_exact_task_route'), patch.object(service,'route_is_qualified',return_value=True), \
             patch.object(service,'_runtime_model_ready',return_value=True):
            # Trial capabilities now require a real admin/dev actor projection.
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            result=service.generate_authoring_draft(conn,payload=GenerateAuthoringDraftRequest(
                request_id='fixture-one-shot',object_type='skill',description='用户定义病历分析'),
                user_id=self.owner,is_admin=True,store=GeneralAuthoringDraftStore(_FakeRedis()),llm_client=client)
        context=client.call_structured_exact.call_args.kwargs['context']
        self.assertEqual(len(context['runtime_capability_catalog']['tools']),10)
        self.assertEqual(SkillDraftSpec.model_validate(result['skill_spec']).model_dump(),
                         SkillDraftSpec.model_validate(draft()['skill_spec']).model_dump())
