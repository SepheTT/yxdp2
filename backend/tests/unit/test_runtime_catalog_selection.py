"""C/D/E regression at real discovery/selection/write boundaries, offline only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import unittest
from unittest.mock import MagicMock, patch

from app.core.config import get_settings
from app.services import runtime_capability_catalog_service as catalog
from app.services import runtime_capability_catalog_sources as sources
from app.services import general_authoring_session_service as sessions
from app.services import skill_service as skills
from app.services.material_blocks.templates import TEMPLATES
from tests.unit.test_general_authoring_service import _default_model_draft


class CatalogSelectionRegression(unittest.TestCase):
    def setUp(self):
        self.settings = replace(get_settings(), feature_general_engine=True,
            deep_agent_tool_runtime_enabled=True, feature_general_workflow_v2=True)
        fixture = patch.object(catalog, 'get_settings', return_value=self.settings)
        fixture.start(); self.addCleanup(fixture.stop)

    def test_skill_turn_model_sees_only_session_authorized_documents(self):
        import json
        from app.services.general_authoring_agent_service import AuthoringReply

        raw = catalog.build_runtime_capability_catalog(role='admin')
        raw['resources']['documents'] = [{'id': 'chosen'}, {'id': 'unselected'}]
        for doc in ('chosen', 'unselected'):
            raw['entries'].append({'id': 'resource.document.' + doc, 'bindings': [
                {'resource_ref': {'kind': 'document', 'id': doc}}]})
        for authorized in ([], [{'file_id': 'f', 'doc_id': 'chosen', 'role': 'reference'}]):
            with self.subTest(authorized=authorized):
                def inspect(**kwargs):
                    payload = json.loads(kwargs['user_message'])
                    visible = payload['runtime_capability_catalog']
                    expected = ['chosen'] if authorized else []
                    self.assertEqual([d['id'] for d in visible['resources']['documents']], expected)
                    self.assertNotIn('resource.document.unselected', [e['id'] for e in visible['entries']])
                    self.assertEqual(visible['templates'], raw['templates'])
                    self.assertEqual(visible['operations'], raw['operations'])
                    raise AuthoringReply('ask', '请选择资料')

                with patch.object(catalog, 'build_runtime_capability_catalog', return_value=raw), \
                     patch.object(sessions, 'AuthoringToolLoop') as loop:
                    loop.return_value.run.side_effect = inspect
                    with self.assertRaises(AuthoringReply):
                        sessions._run_skill_turn(MagicMock(), session={'session_id': 'test', 'operation': 'create',
                            'resources': authorized}, message='创建资料问答', resolved=MagicMock(),
                            llm_client=MagicMock(), user_id='actor', is_admin=True)
        self.assertEqual(len(raw['resources']['documents']), 2)

    def test_member_ordinary_skill_and_workflow_have_no_template_requirement(self):
        result = catalog.build_runtime_capability_catalog(role='member')
        self.assertEqual(catalog.validate_catalog_selection(_default_model_draft(), result), [])
        workflow = {'workflow_spec': {'workflow_definition': {'format':'general_workflow_v2',
            'nodes':[{'type':kind,'node_version':1,'config':{}} for kind in ('start_input','template_transform','output')]}}}
        self.assertEqual(catalog.validate_catalog_selection(workflow, result), [])
        from app.services.general_workflow_v2_registry import NODE_SPECS
        self.assertEqual(len(result['nodes']), len(NODE_SPECS))
        self.assertEqual({node['type'] for node in result['nodes']}, set(NODE_SPECS))
        self.assertFalse(result['templates']); self.assertFalse(result['material_blocks'])

    def test_member_cannot_bypass_templated_kind_with_tools_or_free_blocks(self):
        result = catalog.build_runtime_capability_catalog(role='member')
        payload = {'input_schema':TEMPLATES[0].catalog()['input_schema']}
        self.assertIn('material_template_required:check_one_record', catalog.validate_catalog_selection(payload,result))
        payload['template']=TEMPLATES[0].reference()
        payload['material_plan']=TEMPLATES[0].default_plan()
        errors=catalog.validate_catalog_selection(payload,result)
        self.assertIn('material_template_unavailable',errors)
        self.assertTrue(any(e.startswith('material_block_unavailable:') for e in errors))
        self.assertEqual(catalog.validate_catalog_selection(payload, catalog.build_runtime_capability_catalog(role='admin')), [])

    def test_unknown_retired_and_unwired_bindings_never_selectable(self):
        result=catalog.build_runtime_capability_catalog(role='admin')
        for name in ('unknown_tool','read_case_context','query_data_table','read_reference_file','run_script'):
            errors=catalog.validate_catalog_selection({'runtime_mode':'deep_agent','execution_protocol':'tool_runtime_v1','tool_runtime_tools':[name]},result)
            self.assertEqual(errors,['runtime_tool_unavailable:'+name])
        for kind in ('unknown_node','run_skill','start'):
            errors=catalog.validate_catalog_selection({'workflow_definition':{'format':'general_workflow_v2','nodes':[{'type':kind}]}},result)
            self.assertIn('workflow_node_unavailable:'+kind,errors)
        for adapter in ('consult','research','compliance','tool_runtime'):
            self.assertIn('runtime_adapter_unavailable:'+adapter,catalog.validate_catalog_selection({'runtime_adapter':adapter},result))
        for legacy in ('workflow_v1','general_workflow_v1'):
            self.assertIn('workflow_format_unavailable:'+legacy,catalog.validate_catalog_selection({'workflow_definition':{'format':legacy,'nodes':[]}},result))

    def test_node_version_and_iteration_body_are_checked(self):
        result=catalog.build_runtime_capability_catalog(role='admin')
        payload={'workflow_definition':{'format':'general_workflow_v2','nodes':[
            {'type':'llm','node_version':99}, {'type':'iteration','config':{'body':{'nodes':[{'type':'unknown'}]}}}]}}
        self.assertEqual(catalog.validate_catalog_selection(payload,result),['workflow_node_unavailable:llm','workflow_node_unavailable:unknown'])

    def test_fixed_batch_catalog_gate_for_trial_and_published_child(self):
        from app.services.encounter_batch_workflow import fixed_batch_definition
        child = {'skill_id': 'child', 'skill_version_id': 'pin', 'input_schema': {'fields': [
            {'key': 'record', 'type': 'encounter', 'required': True}]}}
        payload = {'runtime_mode': 'workflow', 'workflow_definition': fixed_batch_definition(child)}
        # Both purposes use the same declaration gate. This proves catalog
        # eligibility, not the independent wrapper/child publication gates.
        for purpose in ('studio_eval', 'production_review'):
            for role in ('admin', 'dev', 'member'):
                resources = {'documents': [], 'collections': [], 'capabilities': [{
                    'skill_id': 'child', 'version_id': 'pin', 'display_name': '已发布的病历检查',
                    'callable': True, 'input_fields': child['input_schema']['fields']}]}
                with self.subTest(purpose=purpose, role=role), \
                     patch.object(catalog, 'fetch_one', return_value={'role': role, 'is_active': True, 'access_profile': 'standard'}), \
                     patch('app.services.general_workflow_v2_studio_projection.read_workflow_v2_resource_definitions', return_value=resources), \
                     patch('app.services.managed_external_connection_service.build_operation_catalog', return_value={'connections': []}):
                    declaration = {**payload, 'run_purpose': purpose}
                    if role == 'member':
                        with self.assertRaisesRegex(ValueError, 'workflow_input_unavailable:list<encounter>'):
                            catalog.assert_new_catalog_declarations(MagicMock(), declaration, user_id='actor')
                    else:
                        result = catalog.assert_new_catalog_declarations(MagicMock(), declaration,
                            user_id='actor', privileged=True)
                        self.assertEqual(catalog.validate_catalog_selection(declaration, result), [])
                    resources['capabilities'][0].update(callable=False, not_callable_reason='workflow_skill_not_published')
                    with self.assertRaisesRegex(ValueError, 'workflow_skill_unavailable:child'):
                        catalog.assert_new_catalog_declarations(MagicMock(), declaration,
                            user_id='actor', privileged=role != 'member')

    def test_workflow_encounter_input_uses_its_own_binding(self):
        payload = {'workflow_definition': {'format': 'general_workflow_v2', 'nodes': [
            {'type': 'start_input', 'config': {'fields': [{'type': 'encounter'}]}}]}}
        with patch.object(catalog, 'get_settings', return_value=replace(self.settings, deep_agent_tool_runtime_enabled=False)):
            result = catalog.build_runtime_capability_catalog(role='admin')
        self.assertEqual(catalog.validate_catalog_selection(payload, result), [])
        form = next(t for t in result['input_types'] if t['id'] == 'encounter')
        self.assertFalse(form['available'])
        self.assertFalse(form['selectable'])
        self.assertEqual(form['unavailable_reason'], 'tool_runtime_disabled')
        with patch.object(catalog, 'get_settings', return_value=replace(self.settings, feature_general_workflow_v2=False)):
            result = catalog.build_runtime_capability_catalog(role='admin')
        self.assertIn('workflow_input_unavailable:encounter', catalog.validate_catalog_selection(payload, result))
        form = next(t for t in result['input_types'] if t['id'] == 'encounter')
        self.assertTrue(form['available'])
        self.assertTrue(form['selectable'])
        self.assertIsNone(form['unavailable_reason'])

    def test_features_and_missing_executor_remove_new_selection_without_runtime_mutation(self):
        from app.services.general_workflow_v2_executors import NODE_EXECUTORS
        original=dict(NODE_EXECUTORS)
        with patch.dict(NODE_EXECUTORS, {'llm':None}):
            result=catalog.build_runtime_capability_catalog(role='member')
        errors=catalog.validate_catalog_selection({'workflow_definition':{'format':'general_workflow_v2','nodes':[{'type':'llm'}]}},result)
        self.assertEqual(errors,['workflow_node_unavailable:llm'])
        self.assertEqual(NODE_EXECUTORS,original)

    def test_live_resources_operations_and_slices_share_exact_identity(self):
        resources={'documents':[{'id':'doc','display_name':'参考文档','ready':True}],
            'collections':[{'id':'folder','display_name':'参考集合','ready':False,'reason_code':'workflow_knowledge_not_indexed'}],
            'capabilities':[{'skill_id':'child','version_id':'v2','display_name':'已发布能力','callable':True,'input_fields':[]}]}
        operations={'connections':[{'connection_id':'hospital','display_name':'院内系统','operations':[
            {'operation_id':'read','display_name':'查询','effect':'read','request_fields':[],'response_fields':[]}]}]}
        with patch.object(catalog,'fetch_one',return_value={'role':'member','is_active':True,'access_profile':'standard'}), \
             patch('app.services.general_workflow_v2_studio_projection.read_workflow_v2_resource_definitions',return_value=resources), \
             patch('app.services.managed_external_connection_service.build_operation_catalog',return_value=operations):
            result=catalog.build_runtime_capability_catalog(MagicMock(),user_id='actor')
        self.assertEqual(result['resources']['status'],'projected')
        self.assertEqual(result['resources']['catalog_revision'],result['catalog_revision'])
        self.assertEqual(result['operations']['catalog_revision'],result['catalog_revision'])
        by_id={e['id']:e for e in result['entries']}
        for view in ('documents','collections','capabilities'):
            for item in result['resources'][view]:
                entry=by_id[item['catalog_entry_ref']['id']]
                self.assertEqual(item['available'],entry['availability']['available'])
                self.assertEqual(item['selectable'],entry['selectable'])
                self.assertEqual(item['catalog_entry_ref']['version'],entry['version'])
        self.assertEqual(by_id['resource.skill.child']['version'],'v2')
        operation=result['operations']['connections'][0]['operations'][0]
        self.assertEqual(operation['catalog_entry_ref']['id'],catalog.operation_identity('hospital','read'))
        narrowed=catalog.catalog_for_authoring_session(result,{'resources':[],'collections':[]})
        self.assertNotIn('resource.document.doc',{e['id'] for e in narrowed['entries']})
        self.assertEqual(narrowed['resources']['documents'],[])
        graph={'workflow_definition':{'format':'general_workflow_v2','nodes':[{'type':'external_action','config':{'connection_id':'hospital','operation_id':'read'}}]}}
        self.assertEqual(catalog.validate_catalog_selection(graph,result),['workflow_node_unavailable:external_action'])
        result['entries']=[e for e in result['entries'] if e['id']!=operation['catalog_entry_ref']['id']]
        self.assertEqual(catalog.validate_catalog_selection(graph,result),['workflow_node_unavailable:external_action', 'external_operation_unavailable:read'])

    def test_candidate_apply_and_version_save_reject_retired_tool_before_write(self):
        from app.services.general_authoring_service import apply_session_candidate
        result=catalog.build_runtime_capability_catalog(role='admin')
        draft=_default_model_draft()
        draft.update(draft_id='fixture',request_id='fixture',resources=[])
        draft['skill_spec'].update(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',
            system_prompt='按用户要求整理',tool_runtime_tools=['read_case_context'],
            bundle_files=[{'path':'references/method.md','content':'整理'}])
        draft['skill_spec'].pop('prompt_template')
        session={'object_type':'skill','operation':'create','current_valid_snapshot':draft,'session_id':'fixture','resources':[]}
        with patch.object(catalog,'build_runtime_capability_catalog',return_value=result), \
             patch.object(sessions,'_assert_skill_operations_from_catalog',return_value=[]):
            blocking=sessions.validate_candidate_for_session(MagicMock(),session=session,candidate=draft,user_id='actor',is_admin=True)
            self.assertIn('runtime_tool_unavailable:read_case_context',blocking)
            with self.assertRaisesRegex(ValueError,'runtime_tool_unavailable:read_case_context'):
                apply_session_candidate(MagicMock(),session=session,user_id='actor',is_admin=True)
            def row(_conn, sql, _params=()):
                if 'FROM skills WHERE skill_id' in sql:
                    return {'skill_id':'fixture','execution_profile':'general_flexible','skill_scope':'general','owner_user_id':'actor','capability_type':'general','applicable_review_type':'general'}
                return None
            payload={**draft['skill_spec'],'bundle_root_path':'test-only-bundle'}
            with patch.object(skills,'fetch_one',side_effect=row), patch.object(skills,'execute') as write:
                with self.assertRaisesRegex(ValueError,'runtime_tool_unavailable:read_case_context'):
                    skills.create_skill_version(MagicMock(),'fixture',payload,caller_is_admin=True)
                write.assert_not_called()

    def test_catalog_api_and_node_resource_wrappers_are_slices(self):
        from app.api.v1.skills import runtime_capability_catalog
        from app.api.v1.general_authoring import get_workflow_v2_catalog_endpoint, get_external_operation_catalog_endpoint
        from app.services.general_workflow_v2_studio_projection import build_workflow_v2_resource_catalog
        result=catalog.build_runtime_capability_catalog(role='admin')
        actor=MagicMock(user_id='actor',role='admin',access_profile='standard')
        with patch.object(catalog,'build_runtime_capability_catalog',return_value=result), \
             patch('app.api.v1.general_authoring.workflow_v2_enabled',return_value=True):
            self.assertEqual(runtime_capability_catalog(conn=MagicMock(),current_user=actor)['data'],result)
            self.assertEqual(get_workflow_v2_catalog_endpoint(conn=MagicMock(),_current_user=actor)['data']['nodes'],result['nodes'])
            self.assertEqual(get_external_operation_catalog_endpoint(conn=MagicMock(),_current_user=actor)['data'],result['operations'])
            self.assertEqual(build_workflow_v2_resource_catalog(MagicMock(),user_id='actor',is_admin=True),result['resources'])

    def test_portable_materialization_preserves_clinical_package_compatibility(self):
        from pathlib import Path
        import tempfile
        from app.services import local_skill_package_service as packages
        from tests.unit.test_local_skill_package_service import _portable_bundle_files
        with tempfile.TemporaryDirectory() as directory:
            for name, content in _portable_bundle_files().items():
                path=Path(directory)/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(content)
            with patch.object(packages,'get_skill_package',return_value={
                    'package_id':'fixture', 'bundle_root_path':directory,
                    'pack_format':'clinical_method_bundle','compatibility_status':'compatible'}), \
                 patch.object(packages,'create_skill_from_markdown') as create:
                # N-10/5.2 retain old bindings. New import rejection is unresolved.
                packages.materialize_local_skill_package(MagicMock(),package_id='fixture',owner_user_id='actor',is_admin=True)
                create.assert_called_once()


class CatalogPermissionRegression(unittest.TestCase):
    setUp = CatalogSelectionRegression.setUp

    @staticmethod
    def skill_row(_conn, sql, _params=()):
        if 'FROM skills WHERE skill_id' in sql:
            return {'skill_id': 'fixture', 'execution_profile': 'general_flexible',
                'skill_scope': 'general', 'owner_user_id': 'actor',
                'capability_type': 'general', 'applicable_review_type': 'general'}
        return None

    def test_version_endpoints_separate_catalog_privilege_from_admin_permissions(self):
        from app.api.v1 import skills as api
        from app.schemas.auth import CurrentUser
        from app.schemas.skills import CreateSkillVersionRequest
        for endpoint in (api.create_skill_version_item, api.save_and_publish_version):
            for role in ('admin', 'dev', 'member'):
                actor = CurrentUser('actor', role, 'Actor', 'jwt')
                with self.subTest(endpoint=endpoint.__name__, role=role), \
                     patch.object(api, '_require_skill_authoring_access'), \
                     patch.object(api, 'create_skill_version', return_value='version') as create, \
                     patch.object(api, 'publish_version', return_value=[]):
                    endpoint('fixture', CreateSkillVersionRequest(), conn=MagicMock(), current_user=actor)
                    self.assertEqual(create.call_args.kwargs['caller_is_admin'], role == 'admin')
                    self.assertEqual(create.call_args.kwargs['catalog_privileged'], role in ('admin', 'dev'))
                    self.assertEqual(create.call_args.kwargs['caller_user_id'], 'actor')

    def test_dev_network_policy_edit_rejected_by_both_version_endpoints(self):
        from fastapi import HTTPException
        from app.api.v1 import skills as api
        from app.schemas.auth import CurrentUser
        from app.schemas.skills import CreateSkillVersionRequest
        actor = CurrentUser('actor', 'dev', 'Actor', 'jwt')
        for endpoint in (api.create_skill_version_item, api.save_and_publish_version):
            with self.subTest(endpoint=endpoint.__name__), \
                 patch.object(api, '_require_skill_authoring_access'), \
                 patch.object(skills, 'fetch_one', side_effect=self.skill_row), \
                 patch.object(skills, 'execute') as write, \
                 patch.object(api, 'publish_version') as publish:
                with self.assertRaises(HTTPException) as raised:
                    endpoint('fixture', CreateSkillVersionRequest(
                        runtime_mode='deep_agent', agent_policy={'network_enabled': True}),
                        conn=MagicMock(), current_user=actor)
                self.assertEqual(raised.exception.status_code, 403)
                self.assertEqual(raised.exception.detail, 'network_permission_admin_required')
                write.assert_not_called()
                publish.assert_not_called()

    def test_catalog_privilege_does_not_change_template_or_workflow_child_admin(self):
        from app.services import general_workflow_v2_service as workflows
        from app.services.material_blocks import templates
        payload = {'runtime_mode': 'workflow',
            'workflow_definition': {'format': 'general_workflow_v2', 'nodes': []}}
        # Omission preserves historical admin defaults; explicit catalog trial
        # access cannot grant template selection or child-resource ACL bypass.
        for admin, privilege in ((False, None), (True, None), (False, True), (True, False)):
            with self.subTest(admin=admin, catalog_privileged=privilege), \
                 patch.object(skills, 'fetch_one', side_effect=self.skill_row), \
                 patch.object(skills, 'execute'), \
                 patch.object(catalog, 'assert_new_catalog_declarations') as gate, \
                 patch.object(templates, 'assert_template_selection', wraps=templates.assert_template_selection) as template, \
                 patch.object(workflows, 'validate_general_workflow_v2_definition',
                    return_value=('pass', [], {})) as validate:
                kwargs = {} if privilege is None else {'catalog_privileged': privilege}
                self.assertTrue(skills.create_skill_version(MagicMock(), 'fixture', payload,
                    caller_is_admin=admin, **kwargs))
                self.assertEqual(gate.call_args.kwargs['privileged'], admin if privilege is None else privilege)
                self.assertEqual(template.call_args.kwargs['privileged'], admin)
                self.assertEqual(validate.call_args.kwargs['is_admin'], admin)

    def test_dev_can_declare_trial_catalog_entries(self):
        payload = {'input_schema': TEMPLATES[0].catalog()['input_schema'],
            'template': TEMPLATES[0].reference(), 'material_plan': TEMPLATES[0].default_plan()}
        with patch.object(catalog, 'fetch_one', return_value={
                'role': 'dev', 'is_active': True, 'access_profile': 'standard'}):
            result = catalog.assert_new_catalog_declarations(MagicMock(), payload,
                user_id='actor', privileged=True)
        self.assertEqual(catalog.validate_catalog_selection(payload, result), [])
        self.assertTrue(result['templates'])
        with self.assertRaisesRegex(ValueError, 'material_template_unavailable'):
            catalog.assert_new_catalog_declarations(None, payload, privileged=False)

    def test_dev_resource_catalog_keeps_non_admin_acl(self):
        for role in ('admin', 'dev', 'member'):
            with self.subTest(role=role), \
                 patch('app.services.general_workflow_v2_studio_projection.read_workflow_v2_resource_definitions',
                    return_value={'documents': [], 'collections': [], 'capabilities': []}) as read, \
                 patch('app.services.managed_external_connection_service.build_operation_catalog',
                    return_value={'connections': []}):
                sources.read_resource_definitions(MagicMock(), user_id='actor', role=role)
                self.assertEqual(read.call_args.kwargs['is_admin'], role == 'admin')
