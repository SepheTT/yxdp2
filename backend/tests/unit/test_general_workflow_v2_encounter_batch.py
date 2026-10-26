"""S1 contracts: typed resources and exact pins, with fake host boundaries."""
import copy
import json
import unittest
from unittest.mock import MagicMock, patch

from app.services import general_workflow_v2_service as service
from app.services import general_workflow_v2_executors as executors
from app.services.encounter_batch_workflow import fixed_batch_definition
from app.schemas.skill_runs import BATCH_OBJECT_MAX
from app.services.workflow_v2_encounter_input import encounter_value, encounter_list


def child():
    return {'skill_id': 'skill', 'skill_version_id': 'old-version', 'input_schema': {'fields': [
        {'key': 'record', 'type': 'encounter', 'required': True}, {'key': 'focus', 'type': 'text'}]}}


class TypedEncounterContracts(unittest.TestCase):
    def test_strict_resource_values_and_bounds(self):
        record = {'encounter_id': 'e', 'version_id': 'v'}
        self.assertEqual(encounter_value(record), record)
        invalid = [json.dumps(record), {}, {'encounter_id': 'e'}, {**record, 'user_id': 'admin'},
                   {**record, 'is_admin': True}, {**record, 'context': {}},
                   {**record, 'version_id': 123}, {**record, 'encounter_id': ' e'}]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError): encounter_value(value)
        hundred = [{'encounter_id': str(i), 'version_id': 'v'} for i in range(BATCH_OBJECT_MAX)]
        self.assertEqual(encounter_list(hundred), hundred)
        for value in ([], hundred + [record], [record, record], json.dumps(hundred)):
            with self.assertRaises(ValueError): encounter_list(value)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            encounter_list([record, {'encounter_id': 'alias', 'version_id': 'v'}], resolve_id=lambda _: 'e')

    def test_start_and_sample_values_keep_objects(self):
        value = {'encounter_id': 'e', 'version_id': 'v'}
        for declared, raw in (('encounter', value), ('list<encounter>', [value])):
            self.assertEqual(executors._coerce_start_value({}, declared, raw, set()), raw)
            self.assertTrue(service._value_matches_type(raw, declared))
            self.assertFalse(service._value_matches_type(json.dumps(raw), declared))
            definition = fixed_batch_definition(child())
            self.assertEqual(service.coerce_workflow_v2_start_inputs(definition, {'encounters': raw})['encounters'], raw)
        self.assertEqual(executors._coerce_start_value({}, 'number', 7, set()), 7)
        self.assertEqual(executors._coerce_start_value({}, 'list<file>', ['f'], {'f'}), ['f'])

    def test_fixed_composition_and_exact_pin_validation(self):
        definition = fixed_batch_definition(child())
        resolver = MagicMock()
        resolver.resolve_skill.return_value = {**child(), 'content_hash': 'frozen', 'runtime_mode': 'deep_agent'}
        status, issues, frozen = service.validate_general_workflow_v2_definition(
            workflow_definition=definition, dependency_resolver=resolver, freeze_dependencies=True)
        self.assertEqual((status, issues), ('pass', []))
        self.assertEqual(definition['nodes'][1]['config']['max_concurrency'], 1)
        self.assertEqual(frozen['frozen_dependencies']['skills']['check_record']['skill_version_id'], 'old-version')
        resolver.resolve_skill.assert_called_once_with(node_id='check_record', skill_id='skill', skill_version_id='old-version')
        for mutation in ('wrong-pin', 'string-record', 'parallel'):
            wrong = copy.deepcopy(definition)
            if mutation == 'wrong-pin': wrong['nodes'][1]['config']['body']['nodes'][0]['config']['skill_version_id'] = 'new-version'
            elif mutation == 'string-record': wrong['nodes'][0]['config']['fields'][0]['type'] = 'list<text>'
            else: wrong['nodes'][1]['config']['max_concurrency'] = 2
            status, issues, _ = service.validate_general_workflow_v2_definition(
                workflow_definition=wrong, dependency_resolver=resolver, freeze_dependencies=True)
            self.assertEqual(status, 'error')
        structural = copy.deepcopy(definition)
        structural['nodes'][1]['config']['body']['nodes'][0]['config']['skill_version_id'] = 123
        self.assertEqual(service.validate_general_workflow_v2_definition(workflow_definition=structural)[0], 'error')

    def test_pin_mismatch_at_execution_is_rejected_before_launch(self):
        node = fixed_batch_definition(child())['nodes'][1]['config']['body']['nodes'][0]
        ctx = MagicMock(manifest={'skills': {'check_record': {'skill_id': 'skill', 'skill_version_id': 'new-version'}}})
        with patch('app.services.encounter_skill_run_launch.create_child') as launch:
            with self.assertRaises(executors.NodeFailure) as error: executors.exec_skill(ctx, node, MagicMock())
        self.assertEqual(error.exception.code, 'workflow_skill_version_drift')
        launch.assert_not_called()

    def test_draft_wrapper_is_rejected_before_dependencies_or_models(self):
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
        for purpose, published in (('production_review', False), ('chat', False)):
            with patch.object(service, 'require_workflow_v2_enabled'), patch.object(service, 'prepare_workflow_v2_run') as prepare:
                with self.assertRaisesRegex(service.WorkflowV2Error, 'published wrapper'):
                    execute_general_workflow_v2(None, parent_skill_id='wrapper', parent_run_id='parent',
                        workflow_definition=fixed_batch_definition(child()), input_text='', user_id='actor',
                        is_admin=False, safe_mode=False, runtime_file_ids=[], version_is_published=published, run_purpose=purpose)
                prepare.assert_not_called()

