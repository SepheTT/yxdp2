import unittest
from unittest.mock import patch
from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness

class CurrentPublishReadiness(unittest.TestCase):
    def test_general_without_encounter_needs_no_old_trial(self):
        with patch('app.services.skill_normalizer.publish_readiness.fetch_one', side_effect=AssertionError('unexpected database read')):
            value = resolve_publish_readiness(None, 's', 'v', prefetched_skill={'execution_profile': 'general_flexible'},
                prefetched_version={'input_schema_json': '{}'})
        self.assertTrue(value.approved)
        self.assertEqual(value.kind, 'general_skip')

    def test_encounter_still_requires_current_trial(self):
        with patch('app.services.patient_record_publish_service.has_encounter_input', return_value=True), \
             patch('app.services.patient_record_publish_service.encounter_publish_readiness', return_value='encounter_trial_required'):
            value = resolve_publish_readiness(None, 's', 'v', prefetched_skill={'execution_profile': 'general_flexible'},
                prefetched_version={'input_schema_json': '{}'})
        self.assertFalse(value.approved)
        self.assertEqual(value.kind, 'encounter_trial_required')
