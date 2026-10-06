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


class NoObjectNormalization(unittest.TestCase):
    def setUp(self):
        self.delivery = DeliverySet({})
        self.entry = dict(entry_id='a', name='新药片', classification='drug', source_role='order',
            scope_screen=screen('新药片', '抗菌药物检查'))
        self.delivery.expected = {'a': self.entry}
        self.report = dict(ledger=[dict(entry_id='a', verdict='class_confirmation_required')],
            facts=[dict(fact_id='patient', dimension='patient_basics', record_refs=[])],
            issues=[], unreferenced_issue_count=0)

    def issue(self, problem, ids=()):
        return dict(issue_id='I1', problem=problem, trigger='', reasoning='', recommendation='请药师核对',
            fact_ids=list(ids), basis_refs=[], prose_check='verified', record_evidence_status='verified', basis_status='not_found')

    def test_zero_in_scope_moves_absence_and_dependent_gap_to_summary_without_losing_content(self):
        originals = [self.issue('未包含任何抗菌药物医嘱，检查无法开展'),
            self.issue('体重未记录，无法按体重核对儿童单次剂量', ['patient'])]
        self.report['issues'] = deepcopy(originals)
        summarize(self.report, self.delivery)
        self.assertEqual(self.report['issues'], [])
        self.assertEqual([n['issue'] for n in self.report['summary_notes']], originals)
        self.assertEqual(self.report['scope_summary']['in_scope_count'], 0)
        self.assertEqual(self.report['scope_summary']['status'], 'class_confirmation_required')
        summarize(self.report, self.delivery)
        self.assertEqual(len(self.report['summary_notes']), 2)

    def test_in_scope_anywhere_in_encounter_disables_normalization(self):
        self.delivery.scope_universe = {'a': self.entry, 'b': dict(entry_id='b', scope_screen=screen('头孢曲松', '抗菌药物'))}
        self.report['issues'] = [self.issue('未包含任何抗菌药物医嘱，无法检查')]
        old = deepcopy(self.report)
        summarize(self.report, self.delivery)
        self.assertEqual(self.report, old)

    def test_medication_fact_or_ledger_issue_and_indicated_omission_are_preserved(self):
        for issue in (self.issue('体重未记录，无法核对儿童单次剂量', ['m_a']),
                      self.issue('未使用抗菌药物，有预防用药指征，应给予预防治疗'),
                      self.issue('血红蛋白未记录，无法检查贫血'),
                      self.issue('检查无法开展'),
                      self.issue('无法判断是否需要抗菌药物'),
                      self.issue('无感染指征，抗菌药物预防需求待评估'),
                      self.issue('未包含任何抗菌药物医嘱，但患者术后伤口感染')):
            with self.subTest(problem=issue['problem']):
                self.report['issues'] = [issue]
                summarize(self.report, self.delivery)
                self.assertEqual(self.report['issues'], [issue])
        self.report['issues'] = [self.issue('未包含任何抗菌药物医嘱，无法检查')]
        self.report['ledger'][0]['verdict'] = 'issue:I1'
        summarize(self.report, self.delivery)
        self.assertEqual(len(self.report['issues']), 1)

    def test_incomplete_frozen_universe_cannot_claim_absence(self):
        self.delivery.expected_complete = False
        self.report['issues'] = [self.issue('未包含任何抗菌药物医嘱，无法检查')]
        old = deepcopy(self.report)
        summarize(self.report, self.delivery)
        self.assertEqual(self.report, old)

    def test_numbering_and_status_follow_remaining_issues(self):
        removed = self.issue('未包含任何抗菌药物医嘱，无法检查')
        kept = self.issue('漏用有指征的抗菌药物')
        kept.update(issue_id='I2', basis_status='unverified')
        self.report.update(issues=[removed, kept], basis_status='not_found')
        self.report['ledger'][0].update(verdict='issue:I2', reason='见 I2')
        summarize(self.report, self.delivery)
        self.assertEqual(self.report['issues'][0]['issue_id'], 'I1')
        self.assertEqual(self.report['basis_status'], 'unverified')
        self.assertEqual(self.report['ledger'][0]['verdict'], 'issue:I1')
        self.assertEqual(self.report['ledger'][0]['reason'], '见 I1')

    def test_recorded_delivered_list_explanation_is_no_object(self):
        issue = self.issue('未包含任何围手术期使用的抗菌药物医嘱，无法核对6项内容')
        issue['reasoning'] = '手术记录已交付，但已交付的用药清单中仅含其他类别用药。'
        self.report['issues'] = [issue]
        summarize(self.report, self.delivery)
        self.assertEqual(self.report['issues'], [])

    def test_medication_raw_field_and_fact_placeholder_preserve_issue(self):
        self.report['facts'].append(dict(fact_id='alias', dimension='other', raw_fields={'drug_name': '新药片'}))
        for issue in (self.issue('体重未记录，无法核对儿童剂量', ['alias']),
                      self.issue('体重未记录，无法核对儿童剂量 {fact:m_a}')):
            self.report['issues'] = [issue]
            summarize(self.report, self.delivery)
            self.assertEqual(self.report['issues'], [issue])


if __name__ == '__main__':
    unittest.main()
