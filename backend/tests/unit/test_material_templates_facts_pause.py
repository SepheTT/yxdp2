"""Record skill skeletons follow the classification switch; on keeps main's exact plans."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from app.services import patient_record_facts_storage as store
from app.services.material_blocks import templates, skill_input
from app.services.material_blocks.contracts import validate_plan
from app.services.material_blocks.registry import plan_needs_facts

ADMISSION = dict(key='admission', block='record.original_pages', version=1,
                 params={'document_types': ['入院记录'], 'max_packages': 1})


def switch(value):
    return patch.object(store, 'facts_enabled', return_value=value)


class TemplatePauseTests(unittest.TestCase):
    def template(self, variant):
        return templates.resolve_template(dict(id='check_one_record', version=1, variant=variant))

    def test_switch_on_keeps_classification_skeletons(self):
        with switch(True):
            med, general = self.template('medication_review'), self.template('general_record_check')
            plan = validate_plan(med.default_plan(), templates.INPUT)
            self.assertEqual(plan['ledger_mode'], 'medication_entries')
            self.assertTrue(plan['medication_kb_lookup'])
            self.assertEqual([b['block'] for b in plan['blocks']], [b['block'] for b in med.full_blocks])
            self.assertTrue(med.catalog(privileged=True)['description'].startswith('系统先备好一次就诊的用药'))
            self.assertEqual(general.default_plan()['blocks'], list(general.full_blocks))
            self.assertEqual(general.ledger_mode, 'not_applicable')
            fallback = validate_plan(skill_input.default_plan(), templates.INPUT)
            self.assertEqual(fallback['ledger_mode'], 'medication_entries')
            self.assertTrue(plan_needs_facts(fallback))
            config = templates.normalize_material_config({'template': med.reference()}, templates.INPUT,
                                                         authoring=True, new_version=True)
            self.assertTrue(config['material_plan']['medication_kb_lookup'])

    def test_switch_off_defaults_read_originals_only(self):
        with switch(False):
            for variant in ('medication_review', 'general_record_check'):
                with self.subTest(variant=variant):
                    template = self.template(variant)
                    plan = validate_plan(template.default_plan(), templates.INPUT)
                    self.assertEqual(plan['ledger_mode'], 'not_applicable')
                    self.assertNotIn('medication_kb_lookup', plan)
                    self.assertEqual(plan['blocks'][0], ADMISSION)
                    self.assertFalse(plan_needs_facts(plan))
                    catalog = template.catalog(privileged=True)
                    self.assertEqual(catalog['ledger_mode'], 'not_applicable')
                    self.assertEqual(catalog['default_material_plan'], template.default_plan())
                    self.assertTrue(catalog['description'].startswith('系统先给出入院记录原文，其余原文由模型按需读取'))
                    self.assertNotIn('用药', catalog['description'].split('，')[0])
                    config = templates.normalize_material_config({'template': template.reference()}, templates.INPUT,
                                                                 authoring=True, new_version=True)
                    self.assertFalse(plan_needs_facts(config['material_plan']))
            self.assertEqual([b['block'] for b in self.template('medication_review').default_plan()['blocks']],
                             ['record.original_pages', 'knowledge.topic_search'])
            self.assertEqual(len(self.template('general_record_check').default_plan()['blocks']), 1)
            # Versions saved with the classification skeleton still validate and run.
            med = self.template('medication_review')
            with switch(True):
                old_plan = med.default_plan()
            stored = templates.normalize_material_config({'template': med.reference(), 'material_plan': old_plan}, templates.INPUT)
            self.assertEqual(stored['material_plan']['ledger_mode'], 'medication_entries')
            # The general skeleton never had a ledger; a medication ledger stays rejected.
            general = self.template('general_record_check')
            with self.assertRaisesRegex(ValueError, 'material_template_invalid:ledger_mode_fixed'):
                templates.normalize_material_config({'template': general.reference(),
                    'material_plan': {k: v for k, v in old_plan.items() if k != 'medication_kb_lookup'}}, templates.INPUT)
            fallback = validate_plan(skill_input.default_plan(), templates.INPUT)
            self.assertEqual(fallback, validate_plan(dict(schema_version='material_plan_v1', ledger_mode='not_applicable',
                                                          blocks=[ADMISSION]), templates.INPUT))
            self.assertFalse(plan_needs_facts(fallback))


if __name__ == '__main__':
    unittest.main()
