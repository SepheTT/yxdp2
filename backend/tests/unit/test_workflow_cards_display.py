"""PR5 public snapshot allowlist and persisted preview boundary; no models."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from app.services import workflow_cards_service as cards
from app.services import general_workflow_v2_service as v2
from app.services.general_task_service import build_skill_version_snapshot
from app.schemas.auth import CurrentUser
from app.services.skill_access_policy import filter_skill_version_fields
from tests.unit.test_workflow_cards import draft, card, source
from tests.unit import test_workflow_cards as compiler_tests


class CardsDisplayTests(unittest.TestCase):
    setUp = compiler_tests.CompilerTests.setUp
    run_cards = compiler_tests.CompilerTests.run_cards
    each = compiler_tests.CompilerTests.each

    def version(self, value=None):
        result = self.run_cards(value)
        self.assertFalse(result['issues'], result)
        graph = result['projection']
        graph['frozen_dependencies'] = dict(skills={m['skill']: dict(skill_id='child_'+sid,
            skill_version_id='version_'+sid, version_label='固定旧版', skill_name='已冻结能力名')
            for sid, m in result['step_node_map'].items()})
        return dict(skill_id='parent', skill_version_id='parent-v1', version_label='流程旧版', runtime_mode='workflow',
            compiled_dsl=graph, authoring_meta=dict(workflow_cards=dict(schema_version='workflow_cards/v1',
                cards=value or self.value, step_node_map=result['step_node_map'],
                execution_definition_hash=result['execution_definition_hash']), form_source=dict(source_text='私有七栏原稿')))

    def test_allowlist_no_raw_inputs_resources_config_or_graph_and_no_mutation(self):
        version = self.version(); before = deepcopy(version)
        display = build_skill_version_snapshot(version)['workflow_cards_display_snapshot']
        self.assertEqual(set(display), {'steps'})
        self.assertEqual(set(display['steps'][0]), {'step_id','node_map','label','skill_name','version_label','skill_id','skill_version_id'})
        self.assertEqual(set(display['steps'][0]['node_map']), {'container','skill','merge','extracts'})
        self.assertNotIn('私有七栏原稿', json.dumps(display, ensure_ascii=False))
        self.assertNotIn('input_mapping', json.dumps(display))
        self.assertEqual(version, before)

    def test_position_does_not_invalidate_but_semantic_edit_does(self):
        version = self.version(); first = cards.workflow_cards_display_snapshot(version)
        version['compiled_dsl']['nodes'][1]['position']['x'] += 100
        self.assertEqual(cards.workflow_cards_display_snapshot(version), first)
        version['compiled_dsl']['nodes'][1]['config']['skill_version_id'] = 'new_a'
        self.assertIsNone(cards.workflow_cards_display_snapshot(version))

    def test_stale_or_forged_map_never_explains_another_version(self):
        for change in ('map','hash','pin'):
            version = self.version()
            if change == 'map': version['authoring_meta']['workflow_cards']['step_node_map']['a']['container']='another'
            elif change == 'hash': version['authoring_meta']['workflow_cards']['execution_definition_hash']='wrong'
            else: next(iter(version['compiled_dsl']['frozen_dependencies']['skills'].values()))['skill_version_id']='new_a'
            self.assertIsNone(cards.workflow_cards_display_snapshot(version), change)

    def test_no_sidecar_old_run_or_incomplete_sidecar_is_omitted(self):
        for meta in ({}, {'workflow_cards': {}}, {'workflow_cards': {'schema_version':'workflow_cards/v1'}}):
            version = self.version(); version['authoring_meta'] = meta
            self.assertNotIn('workflow_cards_display_snapshot', build_skill_version_snapshot(version))

    def test_extra_complex_nodes_are_not_hidden_by_map(self):
        version=self.version()
        extra=deepcopy(version['compiled_dsl']['nodes'][0]);extra['id']='extra';version['compiled_dsl']['nodes'].append(extra)
        version['authoring_meta']['workflow_cards']['execution_definition_hash']=v2.compute_execution_definition_hash(version['compiled_dsl'])
        self.assertIsNone(cards.workflow_cards_display_snapshot(version))

    def test_each_map_keeps_body_and_extract_helpers(self):
        display=cards.workflow_cards_display_snapshot(self.version(self.each()))
        mapping=display['steps'][0]['node_map']
        self.assertNotEqual(mapping['container'], mapping['skill'])
        self.assertEqual(len(mapping['extracts']),1)

    def test_auxiliary_merge_is_part_of_display_map(self):
        value=draft();last=card('c',source('collect','values'));last['inputs']['context']['encoding']='json_text'
        last['collect_sources']=[dict(key='first',source=source('step','text','a')),dict(key='second',source=source('step','text','b'))]
        value['steps'].append(last);value['output_fields'][0]['source']=source('step','text','c')
        self.assertTrue(cards.workflow_cards_display_snapshot(self.version(value))['steps'][2]['node_map']['merge'])

    def test_public_version_only_keeps_display_sidecar_not_editor_cards(self):
        version=self.version();version['workflow_cards_display_snapshot']=cards.workflow_cards_display_snapshot(version)
        user=CurrentUser('reader','viewer','reader','test')
        public=filter_skill_version_fields(version,user,dict(owner_user_id='owner'))
        self.assertNotIn('workflow_cards', public['authoring_meta'])
        self.assertEqual(public['workflow_cards_display_snapshot'],version['workflow_cards_display_snapshot'])
        owner=CurrentUser('owner','member','owner','test')
        self.assertIn('workflow_cards',filter_skill_version_fields(version,owner,dict(owner_user_id='owner'))['authoring_meta'])

    def test_preview_projects_only_safe_snapshot_fields_and_keeps_owner_acl(self):
        from fastapi import HTTPException
        from app.api.v1.skill_test import _project_saved_version_preview
        row=dict(run_id='trial', user_id='u', skill_id='parent',skill_version_id='parent-v1',run_purpose='studio_eval',
            skill_version_snapshot_json=json.dumps(dict(build_skill_version_snapshot(self.version()), _runtime_limits={'private':True}, reference_basis_hash='basis')))
        with patch('app.api.v1.skill_test.fetch_one', return_value=row), \
                patch('app.services.skill_run_router_service.check_object_read_access', return_value=None), \
                patch('app.services.saved_run_status.fetch_all', return_value=[]) as status_query, \
                patch('app.services.skill_run_router_service.read_business_progress', return_value=[]):
            result=_project_saved_version_preview(object(),'trial',user_id='u',is_admin=False)
            self.assertIn('workflow_cards_display_snapshot',result['skill_version_snapshot'])
            self.assertNotIn('_runtime_limits',result['skill_version_snapshot'])
            # Content-release validation in the UI submits this hash with "结果正确".
            self.assertEqual(result['skill_version_snapshot']['reference_basis_hash'],'basis')
            with self.assertRaises(HTTPException) as error: _project_saved_version_preview(object(),'trial',user_id='other',is_admin=False)
            self.assertEqual(error.exception.status_code,404)
            status_query.assert_called_once()
