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

    def test_recorded_free_phrasing_absence_and_weight_gap_are_summary(self):
        # Real wording from encounter 1223249 runs on 2026-10-06.
        for problem in ('本次住院已交付材料中未识别出任何围手术期预防用抗菌药物，无法完成6项预防用药检查（时机、品种、疗程、追加、儿童剂量）。',
                        '病历未记录体重，儿童患者按体重核对单次剂量无法执行。'):
            with self.subTest(problem=problem):
                self.setUp()
                self.report['issues'] = [self.issue(problem, ['patient'])]
                summarize(self.report, self.delivery)
                self.assertEqual(self.report['issues'], [])
                self.assertEqual(len(self.report['summary_notes']), 1)

    def test_in_scope_anywhere_in_encounter_disables_normalization(self):
        self.delivery.scope_universe = {'a': self.entry, 'b': dict(entry_id='b', scope_screen=screen('头孢曲松', '抗菌药物'))}
        self.report['issues'] = [self.issue('未包含任何抗菌药物医嘱，无法检查')]
        old = deepcopy(self.report)
        summarize(self.report, self.delivery)
        self.assertEqual(self.report, old)

    def test_medication_fact_or_ledger_issue_and_indicated_omission_are_preserved(self):
        for issue in (self.issue('体重未记录，无法核对儿童单次剂量', ['m_unknown']),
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
        self.report['ledger'][0].update(reason='见 I2')
        summarize(self.report, self.delivery)
        self.assertEqual(self.report['issues'][0]['issue_id'], 'I1')
        self.assertEqual(self.report['basis_status'], 'unverified')
        self.assertEqual(self.report['ledger'][0]['verdict'], 'class_confirmation_required')
        self.assertEqual(self.report['ledger'][0]['reason'], '见 I1')

    def test_recorded_delivered_list_explanation_is_no_object(self):
        issue = self.issue('未包含任何围手术期使用的抗菌药物医嘱，无法核对6项内容')
        issue['reasoning'] = '手术记录已交付，但已交付的用药清单中仅含其他类别用药。'
        self.report['issues'] = [issue]
        summarize(self.report, self.delivery)
        self.assertEqual(self.report['issues'], [])

    def test_medication_raw_field_and_fact_placeholder_preserve_issue(self):
        self.report['facts'].extend([
            dict(fact_id='alias', dimension='medication', raw_fields={'drug_name': '另一种新药'}),
            dict(fact_id='other', dimension='other', raw_fields={'drug_name': '另一种新药'})])
        for issue in (self.issue('体重未记录，无法核对儿童剂量', ['alias']),
                      self.issue('体重未记录，无法核对儿童剂量', ['other']),
                      self.issue('体重未记录，无法核对儿童剂量 {fact:m_unknown}')):
            self.report['issues'] = [issue]
            summarize(self.report, self.delivery)
            self.assertEqual(self.report['issues'], [issue])

    def test_outside_and_pending_medication_facts_do_not_create_check_objects(self):
        for name in ('奥美拉唑', '新药片'):
            for binding in ('id', 'raw', 'merged_id', 'placeholder'):
                with self.subTest(name=name, binding=binding):
                    self.setUp()
                    self.entry['name'] = name
                    self.entry['scope_screen'] = screen(name, '抗菌药物检查')
                    self.report['ledger'][0]['verdict'] = ('not_applicable' if name == '奥美拉唑'
                        else 'class_confirmation_required')
                    fid = dict(id='m_a', raw='alias', merged_id='b2_m_a', placeholder='m_a')[binding]
                    self.report['facts'].append(dict(fact_id=fid, dimension='medication',
                        raw_fields={'drug_name': name} if binding == 'raw' else {}))
                    issue = self.issue('体重未记录，无法核对儿童剂量', [] if binding == 'placeholder' else [fid])
                    if binding == 'placeholder':
                        issue['trigger'] = '{fact:m_a}'
                    self.report['issues'] = [deepcopy(issue)]
                    summarize(self.report, self.delivery)
                    self.assertEqual(self.report['issues'], [])
                    self.assertEqual(self.report['summary_notes'][0]['issue'], issue)
                    self.assertEqual(self.report['summary_notes'][0]['referenced_drug_entry_ids'], ['a'])

    def test_procedure_check_gaps_and_absence_with_delivered_list_reasoning(self):
        for problem in (
            '围手术期用药清单中未识别到任何抗菌药物，无法完成6项检查',
            '手术信息不完整：切口类别、切皮时间、手术持续时间、出血量等未记录，无法核对预防用药时机和术中追加指征',
            '手术关键时间信息缺失，无法判断首剂给药时机、术中追加指征及疗程',
        ):
            with self.subTest(problem=problem):
                self.setUp()
                issue = self.issue(problem, ['patient'])
                issue['reasoning'] = '手术资料已交付，但药物类别未完全确认。'
                self.report['issues'] = [deepcopy(issue)]
                summarize(self.report, self.delivery)
                self.assertEqual(self.report['issues'], [])
                self.assertEqual(self.report['summary_notes'][0]['issue'], issue)

    def test_actual_clinical_dimensions_anywhere_prevent_absence_claim(self):
        for verdict in ('checked', 'partial_checked', 'issue:I2', 'not_checked'):
            with self.subTest(verdict=verdict):
                self.setUp()
                self.report['ledger'][0]['verdict'] = verdict
                self.report['issues'] = [self.issue('切皮时间未记录，无法核对给药时机', ['patient'])]
                old = deepcopy(self.report)
                summarize(self.report, self.delivery)
                self.assertEqual(self.report, old)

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
