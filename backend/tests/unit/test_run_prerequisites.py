"""EX-012: entry availability follows the saved version's input declaration."""
import unittest
from unittest.mock import MagicMock, patch
from app.services.skill_run_service import resolve_public_run_target
from app.services.material_blocks.templates import ADMISSION_ORIGINAL
from copy import deepcopy


class RunPrerequisites(unittest.TestCase):
    def version(self, original=False):
        return dict(skill_id='s', skill_version_id='v', runtime_mode='default',
            input_schema_json={'fields':[dict(key='encounter',type='encounter',required=True)]},
            skill_config_json=dict(record_reading_contract='skill_loop_v1', material_plan=dict(
                schema_version='material_plan_v1',ledger_mode='not_applicable',blocks=[deepcopy(ADMISSION_ORIGINAL)])) if original else {})

    def target(self, version, enabled):
        decision = dict(skill=dict(skill_id='s',visibility_scope='system'), version=version,can_run=True)
        with patch('app.services.skill_run_service.resolve_runtime_policy', return_value=decision), \
             patch('app.services.patient_record_facts_storage.facts_enabled', return_value=enabled):
            return resolve_public_run_target(MagicMock(), 's', user_id='u')

    def test_paused_required_capability_blocks_before_start(self):
        result = self.target(self.version(), False)
        self.assertFalse(result['can_run'])
        self.assertEqual(result['block_reason'], 'PATIENT_RECORD_FACTS_PAUSED')
        self.assertIn('只读原文', result['block_message'])
        self.assertEqual(result['version']['skill_version_id'], 'v')

    def test_original_only_and_unrelated_versions_are_available(self):
        self.assertTrue(self.target(self.version(original=True),False)['can_run'])
        self.assertTrue(self.target(self.version(),True)['can_run'])
        self.assertTrue(self.target(dict(runtime_mode='default'),False)['can_run'])

    def test_selected_records_use_actual_snapshot_readiness_even_while_generation_is_paused(self):
        from app.services import patient_record_run_context as contexts
        actor=object(); selected={'encounter_id':'e','version_id':'record-v1'}
        with patch.object(contexts,'load_user',return_value=actor), \
             patch.object(contexts.access,'version',return_value=selected), \
             patch.object(contexts,'authorized_version',return_value=(selected,{'parse_run_id':'parse'})), \
             patch.object(contexts.facts,'facts_enabled',return_value=False), \
             patch.object(contexts.facts,'current_for_run',return_value={'generation_id':'ready'}) as facts:
            self.assertIsNone(contexts.version_prerequisite(self.version(),conn=object(),record_version_ids=['record-v1'],user_id='u'))
            facts.return_value=None
            block=contexts.version_prerequisite(self.version(),conn=object(),record_version_ids=['record-v1'],user_id='u')
            self.assertEqual(block['code'],'PATIENT_RECORD_FACTS_PAUSED')
            contexts.facts.facts_enabled.return_value=True
            self.assertEqual(contexts.version_prerequisite(self.version(),conn=object(),record_version_ids=['record-v1'],user_id='u')['code'],'PATIENT_RECORD_FACTS_NOT_READY')
