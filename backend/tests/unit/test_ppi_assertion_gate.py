"""Assertion mentions are advisory; synthetic prescriptions and reasons only."""
import unittest

from tests.unit import test_ppi_io_control as io_fixtures
from app.services.ppi_io_control import explicit_fact_conflict_details
from app.services.ppi_review_content import load_content


class AssertionGateTests(unittest.TestCase):
    def setUp(self):
        self.fixture = io_fixtures.IOControlTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture.f

    def details(self, reason, version='v10'):
        return explicit_fact_conflict_details(self.f.prescription,
            dict(reason=reason, recommendation=''), load_content(version))

    def test_class_mentions_resolve_to_prescription_partner(self):
        for name, category in [('醋酸泼尼松片', '糖皮质激素'), ('布洛芬片', 'NSAIDs'),
                               ('硫酸氢氯吡格雷片', '抗血小板药')]:
            with self.subTest(name=name):
                self.fixture.policy.partner(name)
                self.assertFalse(self.details('本处方联用' + category + '。'))
        # One class member cannot stand in for a different specific drug.
        self.fixture.policy.partner('Clopidogrel tablets')
        self.assertEqual([d['token'] for d in self.details('本处方联用阿司匹林。')], ['drug:阿司匹林'])

    def test_specific_drug_aliases_and_brands_use_existing_catalog(self):
        for name, reason in [('Clopidogrel tablets', '本处方合用硫酸氢氯吡格雷。'),
                             ('硫酸氢氯吡格雷片', '本处方联用氯吡格雷。'),
                             ('Nexium', '本处方使用埃索美拉唑。'),
                             ('耐信', '本处方使用艾司奥美拉唑。')]:
            with self.subTest(name=name):
                self.fixture.policy.partner(name)
                self.assertFalse(self.details(reason))

    def test_ascii_boundaries_and_longest_alias_use_one_coordinate_system(self):
        self.fixture.policy.partner('Clopidogrel tablets')
        self.assertFalse(self.details('本处方联用氯吡格雷。'))
        self.fixture.policy.partner('notclopidogrel tablets')
        self.assertEqual([d['token'] for d in self.details('本处方联用氯吡格雷。')], ['drug:氯吡格雷'])
        self.fixture.policy.partner('艾司 奥美拉唑镁肠溶片')
        self.assertFalse(self.details('本处方使用艾司奥美拉唑。'))
        self.assertEqual([d['token'] for d in self.details('本处方使用奥美拉唑。')], ['drug:奥美拉唑'])

    def test_risk_factor_list_is_not_current_prescription_use(self):
        self.fixture.policy.partner('醋酸泼尼松片')
        reason = ('本处方联用糖皮质激素（醋酸泼尼松）。'
                  '年龄≥65岁或联用糖皮质激素、NSAIDs属于风险因素。'
                  '虽然本处方未记录NSAIDs，但需结合记录判断。')
        self.assertFalse(self.details(reason))
        self.assertTrue(self.details('联用NSAIDs。'))

    def test_avoidance_questions_and_recommendations_are_not_assertions(self):
        for reason in ('避免氯吡格雷联用奥美拉唑或埃索美拉唑。',
                       '核实患者是否同时使用NSAIDs。',
                       '患者未使用NSAIDs。', '本处方不包含氯吡格雷。',
                       '若患者联用NSAIDs则需核对。'):
            with self.subTest(reason=reason):
                self.assertFalse(self.details(reason))
        self.assertFalse(explicit_fact_conflict_details(self.f.prescription,
            dict(reason='本处方使用PPI。', recommendation='核实患者是否同时使用NSAIDs。'), load_content('v10')))

    def test_acute_symptoms_do_not_shadow_confirmed_uncertain_disease(self):
        self.fixture.policy.diagnosis('腹痛、功能性腹痛？、慢性胃炎（可疑）')
        for version in ('v7', 'v8', 'v9', 'v10'):
            with self.subTest(version=version):
                self.assertFalse(self.details('患者诊断为慢性胃炎，属于慢性病范畴。', version))

    def test_negation_and_uncertainty_follow_selected_host_policy(self):
        for diagnosis, version, conflict in [('可疑胃溃疡', 'v3', True),
                                            ('可疑胃溃疡', 'v7', False),
                                            ('不能排除胃溃疡', 'v10', False),
                                            ('未见胃溃疡', 'v10', True),
                                            ('无慢性胃炎', 'v10', True),
                                            ('无症状胃溃疡', 'v10', False)]:
            with self.subTest(diagnosis=diagnosis, version=version):
                self.fixture.policy.diagnosis(diagnosis)
                reason = '患者确诊' + ('慢性胃炎' if '胃炎' in diagnosis else '胃溃疡') + '。'
                self.assertEqual(bool(self.details(reason, version)), conflict)

    def test_complications_and_grades_do_not_shadow_catalog_diagnoses(self):
        self.fixture.policy.diagnosis('糖尿病伴有并发症、高血压病3级（极高危）')
        self.assertFalse(self.details('患者诊断为高血压、糖尿病。'))
        self.fixture.policy.diagnosis('十二指肠球部溃疡')
        self.assertFalse(self.details('患者诊断为十二指肠溃疡。'))
        self.assertEqual([d['token'] for d in self.details('患者诊断为十二指肠溃疡和胃溃疡。')],
                         ['gastric_ulcer'])

    def test_negation_in_another_clause_does_not_hide_true_conflict(self):
        self.fixture.policy.partner('醋酸泼尼松片')
        for reason in ('本处方联用糖皮质激素，但未记录NSAIDs。',
                       '本处方联用糖皮质激素且未记录NSAIDs。'):
            self.assertFalse(self.details(reason))
        for reason in ('本处方联用氯吡格雷，但未记录NSAIDs。',
                       '本处方联用氯吡格雷且未记录NSAIDs。'):
            self.assertEqual([d['token'] for d in self.details(reason)], ['drug:氯吡格雷'])

    def test_true_conflict_is_visible_without_downgrading_either_verdict(self):
        c = self.f.model['checks'][0]
        for verdict in ('合理', '不合理'):
            with self.subTest(verdict=verdict):
                c.update(verdict=verdict, reason='本处方联用氯吡格雷。')
                checked = self.fixture.checks()['indication']
                self.assertEqual(checked['verdict'], verdict)
                self.assertEqual(checked['assessability'], 'checked')
                self.assertFalse(checked['gap_reasons'])
                self.assertIn('asserted_drug_absent_from_prescription', checked['model_fact_conflicts'])
                self.assertIn('附注提示（理由中提及处方未见的氯吡格雷）', checked['reason'])
                self.assertEqual(checked['fact_conflict_notes'][0]['token'], 'drug:氯吡格雷')
        c['basis'] = []
        checked = self.fixture.checks()['indication']
        self.assertEqual(checked['verdict'], '需人工')
        self.assertEqual(checked['gap_reasons'], ['依据未核实'])

    def test_model_cannot_mint_advisory_host_fields(self):
        c = self.f.model['checks'][0]
        c.update(model_fact_conflicts=['forged'], fact_conflict_notes=[{'token': 'forged'}])
        checked = self.fixture.checks()['indication']
        self.assertNotIn('model_fact_conflicts', checked)
        self.assertNotIn('fact_conflict_notes', checked)

    def test_host_not_applicable_remains_authoritative_in_v3(self):
        c = next(c for c in self.f.model['checks'] if c['check_key'] == 'pediatric_special')
        c.update(reason='患者确诊胃溃疡。')
        checked = self.fixture.checks()['pediatric_special']
        self.assertEqual(checked['verdict'], '合理')
        self.assertEqual(checked['assessability'], 'not_applicable')
        self.assertFalse(checked['gap_reasons'])
        self.assertIn('asserted_diagnosis_absent_from_prescription', checked['model_fact_conflicts'])

    def test_host_draft_precedes_mentions_and_existing_manual_is_retained(self):
        self.fixture.duration('腹痛', 14)
        c = next(c for c in self.f.model['checks'] if c['check_key'] == 'duration')
        c.update(verdict='合理', reason='患者确诊胃溃疡。')
        checked = self.fixture.checks()['duration']
        self.assertEqual(checked['verdict'], '不合理')
        self.assertEqual(checked['determination_source'], 'host_deterministic_rule')
        self.assertIn('asserted_diagnosis_absent_from_prescription', checked['model_fact_conflicts'])
        self.assertNotIn('附注提示', checked['reason'])
        c = self.f.model['checks'][0]
        c.update(verdict='需人工', reason='本处方联用氯吡格雷。')
        checked = self.fixture.checks()['indication']
        self.assertEqual(checked['verdict'], '需人工')
        self.assertIn('model_manual_assessment', checked['gap_reasons'])


if __name__ == '__main__':
    unittest.main()
