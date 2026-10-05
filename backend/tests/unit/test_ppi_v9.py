"""Real export forms in otherwise synthetic prescriptions; no PHI."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from app.services.ppi_review_content import apply_content_matcher, load_content, host_not_applicable_checks
from app.services.ppi_review_workflow import fixed_definition, definition_content_version, clinical_item
from app.services.table_supply_days import compute_supply_days
from app.services.terminology_vocabulary import load_seed, MATCHER_V2
from tests.unit import test_ppi_v8 as v8


class PPIv9Tests(unittest.TestCase):
    def setUp(self):
        self.f = v8.PPIv8Tests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def material(self):
        self.f.p['terminology_ref'] = load_seed().ref
        return dict(terminology_ref=load_seed().ref, prescriptions=[self.f.p])

    def upgrade(self):
        upgraded = apply_content_matcher(self.material(), content_version='v9', snapshot=load_seed())
        self.f.fixture.f.prescription = upgraded['prescriptions'][0]
        self.f.p = upgraded['prescriptions'][0]
        return upgraded

    def test_real_oral_reflux_low_dose_is_host_reasonable_with_note(self):
        for name, frequency in [('雷贝拉唑肠溶片', 'qd'), ('奥美拉唑肠溶胶囊', 'qn'), ('奥美拉唑肠溶胶囊', 'qd')]:
            for route in ['口服(口服)', '口服（口服）']:
                with self.subTest(name=name, frequency=frequency, route=route):
                    self.f.drug(name, frequency=frequency, route=route)
                    self.assertIsNone(self.f.facts('v8')['dose_policy']['required_verdict'])
                    self.upgrade()
                    self.assertEqual(self.f.facts('v9')['dose_policy']['ppi_daily_doses'][0]['daily_mg'], '10')
                    check = self.f.dose_check('v9')
                    self.assertEqual(check['verdict'], '合理')
                    self.assertEqual(check['determination_source'], 'host_institution_reflux_dose_policy')
                    self.assertIn('如为初始治疗，剂量低于标准剂量（20 mg/d），请医生确认', check['reason'])
                    prompt = json.loads(clinical_item(self.f.p, content_version='v9')['judgement'])
                    self.assertEqual(prompt['institution_policy_facts']['dose_policy']['required_verdict'], '合理')

    def test_st_and_unknown_routes_cannot_activate_daily_dose(self):
        for frequency, route in [('st', '口服(口服)'), ('st(st)', '口服(口服)'),
                                 ('qd', '静脉滴注(静脉滴注)'), ('qd', '嚼服(嚼服)'),
                                 ('qd', '口含(口含)'), ('qd', '口服(静滴)'), ('qd', '口服(未知)')]:
            self.f.drug(frequency=frequency, route=route)
            self.upgrade()
            self.assertIsNone(self.f.facts('v9')['dose_policy']['required_verdict'])
            self.assertNotIn('determination_source', self.f.dose_check('v9'))

    def test_injection_form_reaches_container_ceil_and_keeps_diluent_open(self):
        self.f.drug('合成PPI', dose='30mg', specification='40mg', quantity='1支', route='静脉滴注(静脉滴注)')
        old = deepcopy(self.f.p)
        self.assertEqual(old['medications'][0]['supply_days']['reason'], 'route_ambiguous_or_unsupported_for_container')
        self.upgrade()
        supply = self.f.p['medications'][0]['supply_days']
        self.assertEqual(supply['days'], '1')
        self.assertIn('ceil', supply['formula'])
        self.assertTrue(supply['terminology']['route']['is_injection'])
        self.assertNotIn('diluent_admin', host_not_applicable_checks(self.f.p, content_version='v9'))

    def test_inventory_forms_leave_unregistered_bases_unknown(self):
        for route, cid in [('口服(口服)', 'oral'), ('吸入(吸入)', 'inhalation'), ('静脉滴注(静脉滴注)', 'iv_drip'),
                           ('嚼服(嚼服)', None), ('口含(口含)', None)]:
            self.f.drug(route=route)
            self.upgrade()
            term = self.f.p['medications'][0]['supply_days']['terminology']['route']
            self.assertEqual(term['concept_id'], cid)
        for frequency in ['bid', 'q4h', 'qd', 'qid', 'qn', 'qw', 'st', 'tid']:
            fields = dict(specification='10mg', quantity='7粒', dose='10mg', frequency=frequency, route='口服(口服)')
            old, new = compute_supply_days(fields), compute_supply_days(fields, matcher_version=MATCHER_V2)
            self.assertEqual(old['frequency_projection'], new['frequency_projection'])
            self.assertEqual(old['days'], new['days'])

    def test_legacy_material_and_inputs_remain_unchanged(self):
        self.f.drug(route='口服(口服)')
        material = self.material()
        before = deepcopy(material)
        for version in ('v1','v2','v3','v4','v5','v6','v7','v8'):
            self.assertIs(apply_content_matcher(material, content_version=version, snapshot=load_seed()), material)
        new = apply_content_matcher(material, content_version='v9', snapshot=load_seed())
        self.assertEqual(material, before)
        self.assertEqual(new['matcher_version'], MATCHER_V2)
        self.assertEqual(new['terminology_ref'], material['terminology_ref'])
        for old, current in zip(material['prescriptions'][0]['medications'], new['prescriptions'][0]['medications']):
            self.assertEqual(old['cell_refs'], current['cell_refs'])
            self.assertEqual(old['fields'], current['fields'])

    def test_v9_inherits_v8_content_and_concurrency(self):
        old, new = load_content('v8'), load_content('v9')
        self.assertEqual(new.pop('terminology_matcher_version'), MATCHER_V2)
        for key in ('content_version', 'checklist_version'): new[key] = old[key]
        self.assertEqual(new, old)
        d = fixed_definition(['synthetic-guideline'], content_version='v9')
        self.assertEqual(definition_content_version(d), 'v9')
        self.assertEqual(d['nodes'][2]['config']['max_concurrency'], 6)
        self.assertEqual(definition_content_version(fixed_definition(['synthetic-guideline'], content_version='v8')), 'v8')
