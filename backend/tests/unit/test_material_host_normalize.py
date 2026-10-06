"""Host normalization boundaries, using synthetic records only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest

from app.services.material_blocks import runtime
from app.services.material_blocks.assembly import DeliverySet
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.scope import decision, screen, summarize
from app.services import patient_record_result_contract as gate


class CategoryNormalization(unittest.TestCase):
    def setUp(self):
        self.host = dict(scope_screen=screen('新药片', '抗菌药物检查'))

    def test_recorded_reason_forms_and_preservation(self):
        for reason in (
            '类别未确认（scope_screen=undetermined），需药师确认是否为抗菌药物；知识库未返回条款',
            '药名类别未确认，需药师确认是否纳入检查范围；知识库检索未返回相关预防用药条款',
            '无法确认是否属于本次检查范围，需药师确认',
            '本次检查范围不确定，需人工确认药物类别',
        ):
            with self.subTest(reason=reason):
                value = decision(dict(verdict='not_checked', reason=reason), self.host)
                self.assertIsNotNone(value)
                self.assertEqual(value['verdict'], 'class_confirmation_required')
                self.assertEqual(value['reason'], reason)
                self.assertEqual(value['scope_decision']['reason_classification']['category'], 'scope_uncertain')

    def test_real_gaps_and_ambiguous_reasons_are_not_promoted(self):
        for reason in (
            '类别未确认；材料未交付，无法检查',
            '类别不明；缺少患者体重，无法核对剂量',
            '类别不明；缺少该药剂量依据，无法核对剂量',
            '类别不明；该药原文证据未交付',
            'scope_screen=undetermined；知识库未返回条款',
            '类别未确认；未检查原因尚不清楚',
            '类别未确认；未取得说明书',
            '类别未确认，未取得说明书',
            '类别未确认；无法核对剂量，缺少依据',
            '并非类别未确认，其他原因未查',
            '类别未确认；该药为益生菌，材料未交付',
            '类别未确认；该药为益生菌，原文证据缺失',
        ):
            with self.subTest(reason=reason):
                self.assertIsNone(decision(dict(verdict='not_checked', reason=reason), self.host))
        self.assertIsNone(decision(dict(verdict='not_checked', reason='类别未确认',
            dimensions={'dose': dict(verdict='not_checked', reason='剂量依据缺失', basis_not_found='剂量')}), self.host))
        self.assertIsNone(decision(dict(verdict='class_confirmation_required', reason='类别不明；材料未交付'), self.host))
        for dimensions in ({'dose': '错误格式'}, {'dose': dict(verdict='not_checked', reason='缺依据')},
                           {'dose': dict(verdict='not_checked', reason='模型未判断')}):
            self.assertIsNone(decision(dict(verdict='not_checked', reason='类别未确认', dimensions=dimensions), self.host))

    def test_known_scope_or_actual_judgement_is_not_promoted(self):
        row = dict(verdict='not_checked', reason='类别未确认')
        self.assertIsNone(decision(row, dict(scope_screen=screen('头孢曲松', '抗菌药物'))))
        row['dimensions'] = {'dose': dict(verdict='checked', reason='已核对')}
        self.assertIsNone(decision(row, self.host))

    def test_pending_class_is_complete_but_real_missing_delivery_is_not(self):
        delivery = DeliverySet({})
        entry = dict(entry_id='a', name='新药片', classification='drug', source_role='order', **self.host)
        delivery.expected = {'a': entry}
        delivery.medications = [dict(items=[entry])]
        report = dict(facts=[], issues=[], gaps=[], ledger=[dict(entry_id='a', name='新药片',
            verdict='class_confirmation_required', reason='类别未确认')], ledger_missing_entries=[],
            ledger_status='complete', unreferenced_issue_count=0, record_evidence_status='not_found')
        result = dict(status='success', output_object=report, audit={})
        runtime.annotate_report(result, delivery, [], RunBudget())
        self.assertEqual(report['analysis_completion'], 'completed')
        self.assertFalse(gate.ledger_incomplete(report['ledger'][0]))
        report['ledger'][0].update(verdict='not_checked', reason='材料未交付')
        runtime.annotate_report(result, delivery, [], RunBudget())
        self.assertEqual(report['ledger'][0]['verdict'], 'not_checked')
        self.assertNotEqual(report['analysis_completion'], 'completed')


class ScopeSummary(unittest.TestCase):
    def setUp(self):
        self.delivery = DeliverySet({})
        self.entry = dict(entry_id='a', name='新药片', classification='drug', source_role='order',
            scope_screen=screen('新药片', '抗菌药物检查'))
        self.delivery.expected = {'a': self.entry}
        self.report = dict(ledger=[dict(entry_id='a', verdict='class_confirmation_required')],
            facts=[], issues=[], unreferenced_issue_count=0)

    def test_legacy_issues_are_never_classified_or_renumbered_by_prose(self):
        for problem in ('未包含任何抗菌药物医嘱，检查无法开展',
                        '病历未记录体重，儿童患者按体重核对单次剂量无法执行。',
                        '未使用抗菌药物，有预防用药指征，应给予预防治疗'):
            with self.subTest(problem=problem):
                issue = dict(issue_id='I2', problem=problem, fact_ids=['unbound_medication_fact'])
                self.report['issues'] = [deepcopy(issue)]
                summarize(self.report, self.delivery)
                self.assertEqual(self.report['issues'], [issue])
                self.assertNotIn('summary_notes', self.report)

    def test_explicit_notes_and_issues_stay_separate(self):
        self.report['summary_notes'] = [dict(text='体重缺失，无法核对剂量')]
        self.report['issues'] = [dict(issue_id='I1', problem='有指征却漏用')]
        original = deepcopy(self.report)
        summarize(self.report, self.delivery)
        summarize(self.report, self.delivery)
        for key in ('issues', 'summary_notes'):
            self.assertEqual(self.report[key], original[key])
        self.assertEqual(self.report['scope_summary']['in_scope_count'], 0)

    def test_incomplete_frozen_universe_cannot_claim_absence(self):
        self.delivery.expected_complete = False
        summarize(self.report, self.delivery)
        self.assertNotIn('scope_summary', self.report)

    def test_in_scope_or_clinical_judgements_prevent_absence_claim(self):
        self.delivery.scope_universe = {'a': self.entry, 'b': dict(entry_id='b', scope_screen=screen('头孢曲松', '抗菌药物'))}
        original = deepcopy(self.report)
        summarize(self.report, self.delivery)
        self.assertEqual(self.report, original)
        del self.delivery.scope_universe
        for verdict in ('checked', 'partial_checked', 'issue:I2', 'not_checked'):
            self.report['ledger'][0]['verdict'] = verdict
            summarize(self.report, self.delivery)
            self.assertNotIn('scope_summary', self.report)

    def test_pending_recheck_is_visible_even_without_model_issues(self):
        summarize(self.report, self.delivery)
        summary = self.report['scope_summary']
        self.assertIn('若下列待确认药物属于抗菌药物/需求范围，需重新检查', summary['text'])
        self.assertEqual(summary['class_confirmation_entry_ids'], ['a'])
        self.report['ledger'][0]['verdict'] = 'not_applicable'
        summarize(self.report, self.delivery)
        self.assertNotIn('需重新检查', self.report['scope_summary']['text'])


class VitaminScope(unittest.TestCase):
    def test_vitamin_d_names_share_explicit_class_mapping(self):
        for name in ('维生素D', '维生素 D', '维生素Ｄ', '维生素D滴剂'):
            with self.subTest(name=name):
                value = screen(name, '抗菌药物检查')
                self.assertEqual(value['status'], 'outside_scope')
                self.assertEqual(value['drug_classes'], ['vitamin'])
                self.assertTrue(value['class_sources'])
                self.assertEqual(screen(name, '维生素检查')['status'], 'in_scope')

    def test_compound_ingredients_and_unclassified_traditional_drugs_stay_unknown(self):
        for name in ('复方维生素D滴剂', '维生素D（另一成分）', '维生素D类似物',
                     '痰热清注射液', '金振口服液', '槐杞黄颗粒（还尔金）'):
            with self.subTest(name=name):
                self.assertEqual(screen(name, '抗菌药物检查')['status'], 'undetermined')


if __name__ == '__main__':
    unittest.main()
