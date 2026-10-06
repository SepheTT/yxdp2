from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.material_blocks import consistency, l7_report, runtime
from app.services.material_blocks.assembly import DeliverySet, model_medication
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.scope import screen, requirements, exemption, scope_classes
from tests.unit.test_patient_record_result_contract import fixture


class ScopeAssets(unittest.TestCase):
    def test_confirmed_text_overrides_old_intent_and_negative_scope(self):
        meta = dict(clinical_intent='抗菌药物', record_check_requirements=
                    '旧稿抗菌药物【用户已确认的专业要求】仅检查PPI【用户要求结束】')
        self.assertEqual(scope_classes(requirements(meta)), ['PPI'])
        self.assertEqual(scope_classes('不检查抗菌药物'), [])
        self.assertEqual(scope_classes('全部用药；PPI与抗菌药物'), [])

    def test_general_classes_union_aliases_and_context_not_scope(self):
        self.assertEqual(screen('Nexium', 'PPI检查')['status'], 'in_scope')
        self.assertEqual(screen('omeprazole', '抗菌药物检查')['status'], 'outside_scope')
        self.assertEqual(screen('华法林钠片', '抗凝药检查')['status'], 'in_scope')
        self.assertEqual(screen('奥美拉唑', '仅检查PPI和抗凝药')['status'], 'in_scope')
        self.assertEqual(scope_classes('检查PPI适应证，联用NSAID时评价风险'), ['PPI'])
        self.assertEqual(scope_classes('PPI检查，注意NSAID相互作用'), ['PPI'])

    def test_unknown_named_class_extracted_without_false_host_exclusion(self):
        self.assertEqual(scope_classes('仅检查抗癫痫药'), ['literal:抗癫痫药'])
        host = dict(scope_screen=screen('奥美拉唑', '仅检查抗癫痫药'))
        self.assertEqual(host['scope_screen']['status'], 'undetermined')
        self.assertIsNotNone(exemption(dict(verdict='not_applicable', reason='该药为抑酸药，不属于本次检查范围的抗癫痫药'), host))

    def test_catalog_name_without_class_unknown_compounds_and_broad_classes(self):
        for name in ('全新药片', '头孢合成新药', '奥美拉唑与未收录复方药', '复方奥美拉唑片', '奥美拉唑（含阿莫西林）'):
            self.assertEqual(screen(name, '抗菌药物')['status'], 'undetermined')
        self.assertEqual(screen('多潘立酮', 'PPI检查')['status'], 'undetermined')
        self.assertEqual(screen('新药注射液', '未知新药类别检查')['status'], 'undetermined')

    def test_provenance_retained_host_only_model_projection(self):
        host = dict(entry_id='a', scope_screen=screen('奥美拉唑', '抗菌药物'))
        before = copy.deepcopy(host); visible = model_medication(host)
        self.assertIn('drug_master.json', ' '.join(host['scope_screen']['class_sources']))
        self.assertEqual(len(host['scope_screen']['requirement_hash']), 64)
        self.assertNotIn('class_sources', visible['scope_screen'])
        self.assertEqual(host, before)


class ScopeLedger(unittest.TestCase):
    def setUp(self):
        self.context, self.source, self.registry, self.draft = fixture()
        self.draft.update(issues=[], ledger=[], gaps=[])
        self.delivery = DeliverySet(self.context)
        self.delivery.ledger_mode = 'medication_entries'
        self.delivery.ranges = {'record': [(self.source['start'], self.source['end'])]}
        for target in (
            patch.object(gate.contexts, 'start_run_context', return_value=(self.context, {}, {})),
            patch.object(gate.contexts, 'receipt_context', return_value=(self.context, {}, {})),
            patch.object(gate.evidence, 'lookup', return_value=self.source),
        ):
            target.start(); self.addCleanup(target.stop)

    def entries(self, values):
        entries = [dict(entry_id=str(n), name=name, classification='drug', source_role='order',
                        scope_screen=screen(name, req)) for n, (name, req) in enumerate(values)]
        self.delivery.expected = {r['entry_id']:r for r in entries}
        self.delivery.medications = [dict(ok=True, **{k:self.context[k] for k in
            ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')}, items=entries)]
        return entries

    def validate(self, rows):
        self.draft['ledger'] = rows
        return gate.validate_report(None, 'run', self.draft, self.registry,
            medication_deliveries=self.delivery.medications, model_delivery=self.delivery, local_review=True)

    def test_host_outside_needs_no_model_row_or_dimensions(self):
        self.entries([('奥美拉唑', '抗菌药物')])
        result = self.validate([])
        self.assertEqual(result['status'], 'success')
        row = result['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'not_applicable')
        self.assertEqual(row['scope_decision']['source'], 'host_assets')
        self.assertEqual(result['output_object']['ledger_missing_entries'], [])

    def test_unknown_scope_model_reason_accepted_despite_missing_category_and_dimensions(self):
        self.entries([('新药胶囊', '抗菌药物')])
        result = self.validate([dict(entry_id='0', verdict='not_applicable', reason='该药为免疫抑制剂，不属于抗菌药物检查范围',
            dimensions={'dose': {'verdict': 'not_checked', 'reason': '未提供免疫抑制剂依据'}})])
        row = result['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'not_applicable')
        self.assertNotIn('dimensions', row)
        self.assertTrue(row['scope_decision']['pharmacist_review_required'])
        self.assertEqual(row['scope_decision']['reason'], '该药为免疫抑制剂，不属于抗菌药物检查范围')

    def test_not_checked_other_class_basis_gap_is_not_target_material_gap(self):
        self.entries([('新药片', '抗菌药物')])
        result = self.validate([dict(entry_id='0', verdict='not_checked', reason='该药为中成药，未提供中成药剂量审核依据',
            dimensions={'dose': {'verdict': 'not_checked', 'reason': '缺中成药依据'}})])
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_applicable')

    def test_real_target_gap_stays_unchecked_other_drug_mentioned_not_exemption(self):
        self.entries([('新药片', '抗菌药物')])
        for reason in ('缺少该药的抗菌药物剂量依据', '缺少患者合用糖皮质激素的材料', '不适用', '该药类别不明，不能排除属于抗菌药物',
                       '该药相互作用检查需要判断合用药是否为糖皮质激素，未提供合用药材料',
                       '该药相互作用检查中患者使用的药物为糖皮质激素，缺少合用药材料',
                       '该药为抗菌药物，不属于抗菌药物检查范围'):
            with self.subTest(reason=reason):
                result = self.validate([dict(entry_id='0', verdict='not_checked', reason=reason)])
                self.assertEqual(result['output_object']['ledger'][0]['verdict'],
                    'class_confirmation_required' if '类别不明' in reason else 'not_checked')

    def test_known_target_cannot_be_exempted_by_model(self):
        self.entries([('头孢曲松', '抗菌药物')])
        result = self.validate([dict(entry_id='0', verdict='not_applicable', category_code='outside_requirement', reason='该药不是抗菌药物，属于检查范围外')])
        self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_checked')
        self.assertIn('not_applicable_scope_unconfirmed', [e['reason'] for e in result['audit']['ledger_errors']])

    def test_model_probiotic_declaration_overrides_host_unknown_not_clinical_basis_gap(self):
        self.entries([('新药片', '抗菌药物')])
        reason = '宿主药名类别未确定；该药为益生菌制剂，知识库检索未返回围手术期条款'
        row = self.validate([dict(entry_id='0', verdict='not_checked', reason=reason)])['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'not_applicable')
        self.assertEqual(row['scope_decision']['reason'], reason)

    def test_model_traditional_spray_needs_no_perioperative_basis_and_no_dimensions(self):
        self.entries([('新药片', '抗菌药物')])
        reason = '该药为中成药喷剂，不属于抗菌药物范围；知识库未返回围手术期条款'
        for verdict in ('not_checked', 'not_applicable'):
            row = self.validate([dict(entry_id='0', verdict=verdict, reason=reason,
                dimensions={'dose':dict(verdict='not_checked', reason='未返回围手术期条款', basis_not_found='围手术期条款')})])['output_object']['ledger'][0]
            self.assertEqual(row['verdict'], 'not_applicable')
            self.assertNotIn('dimensions', row)

    def test_genuinely_unknown_class_separate_from_unchecked_and_not_completed(self):
        self.entries([('新药片', '抗菌药物')])
        for verdict in ('not_checked', 'class_confirmation_required'):
            with self.subTest(verdict=verdict):
                result = self.validate([dict(entry_id='0', verdict=verdict, reason='药名类别未确定，无法判断类别；知识库无围手术期条款')])
                row = result['output_object']['ledger'][0]
                self.assertEqual(row['verdict'], 'class_confirmation_required')
                self.assertNotIn('dimensions', row)
                self.assertTrue(row['scope_decision']['pharmacist_review_required'])
                result = runtime.annotate_report(result, self.delivery, [], RunBudget())
                self.assertEqual(result['output_object']['analysis_completion'], 'completed')
                self.assertIn('需人工确认药物类别', result['output'])
                self.assertNotIn('全部未检查', result['output'])

    def test_class_confirmation_cannot_override_known_in_scope_or_checked_dimensions(self):
        self.entries([('头孢曲松', '抗菌药物')])
        row = self.validate([dict(entry_id='0', verdict='class_confirmation_required', reason='类别不明')])['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'not_checked')
        self.entries([('新药片', '抗菌药物')])
        row = self.validate([dict(entry_id='0', verdict='not_checked', reason='该药类别不明',
            dimensions={'dose':dict(verdict='checked', reason='已查')})])['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'partial_checked')

    def test_model_class_in_scope_missing_basis_is_unchecked_not_class_confirmation(self):
        self.entries([('新药片', '抗菌药物')])
        row = self.validate([dict(entry_id='0', verdict='not_checked', reason='宿主药名类别未确定；药物为抗菌药物，缺少该药剂量依据')])['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'not_checked')
        self.assertIsNone(exemption(dict(verdict='not_checked', reason='该药不是益生菌，剂量依据缺失'), self.delivery.expected['0']))

    def test_local_bad_row_does_not_void_other_scope_decisions(self):
        self.entries([('新药片', '抗菌药物'), ('奥美拉唑', '抗菌药物')])
        result = self.validate([dict(entry_id='0', verdict='not_applicable', reason='不适用'),
                                dict(entry_id='1', dimensions={'dose': '错误写法'})])
        self.assertEqual(result['status'], 'success')
        self.assertEqual([r['verdict'] for r in result['output_object']['ledger']], ['not_checked', 'not_applicable'])

    def test_in_scope_dimension_gaps_not_promoted_to_no_concern(self):
        self.entries([('头孢曲松', '抗菌药物')])
        result = self.validate([dict(entry_id='0', dimensions={'dose': dict(verdict='checked', reason='剂量已查')})])
        row = result['output_object']['ledger'][0]
        self.assertEqual(row['verdict'], 'partial_checked')
        self.assertEqual(row['dimensions']['duration']['verdict'], 'not_checked')

    def test_host_scope_does_not_bypass_frozen_identity_or_foreign_entries(self):
        self.entries([('奥美拉唑', '抗菌药物')])
        self.draft['encounter_ref']['version_id'] = 'foreign'
        self.assertEqual(self.validate([])['status'], 'failed')

    def test_conflicting_checked_dimensions_do_not_make_unknown_whole_drug_na(self):
        row = dict(verdict='not_applicable', reason='该药不是抗菌药物，不属于检查范围',
                   dimensions={'dose': dict(verdict='checked', reason='剂量已查')})
        self.assertIsNone(exemption(row, dict(scope_screen=screen('新药片', '抗菌药物'))))

    def test_scope_explanation_with_malformed_dimensions_still_local(self):
        self.entries([('新药片', '抗菌药物')])
        for dimensions in ('坏格式', {'dose': '坏格式'}):
            result = self.validate([dict(entry_id='0', verdict='not_applicable',
                reason='该药为中成药，不属于抗菌药物检查范围', dimensions=dimensions)])
            self.assertEqual(result['status'], 'success')
            self.assertEqual(result['output_object']['ledger'][0]['verdict'], 'not_applicable')

    def test_complete_na_is_judgement_absence_and_irrelevant_missing_material_are_summary(self):
        self.entries([('奥美拉唑', '抗菌药物')])
        result = self.validate([]); report = result['output_object']
        report['issues'] = [dict(issue_id='I1', problem='本次住院未识别出任何抗菌药物', trigger='', reasoning='需核对', prose_check='verified'),
                            dict(issue_id='I2', problem='未提供手术切口类型', trigger='', reasoning='缺少预防用药判断材料', prose_check='verified')]
        result = runtime.annotate_report(result, self.delivery, [], RunBudget())
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertEqual(report['issues'], [])
        self.assertEqual(report['scope_summary']['absence_issue_count'], 2)
        self.assertIn('无相关用药/不适用', result['output'])

    def test_omitted_indicated_treatment_is_not_suppressed_and_incomplete_scope_no_absence_claim(self):
        self.entries([('奥美拉唑', '抗菌药物')])
        result = self.validate([]); report = result['output_object']
        report['issues'] = [dict(issue_id='I1', problem='未使用抗菌药物，存在预防用药指征，应给予预防治疗', trigger='', reasoning='', recommendation='请药师核对',
            fact_ids=[], basis_refs=[], prose_check='verified', record_evidence_status='verified', basis_status='not_found')]
        runtime.annotate_report(result, self.delivery, [], RunBudget())
        self.assertEqual(len(report['issues']), 1)
        result = self.validate([]); self.delivery.expected_complete = False
        runtime.annotate_report(result, self.delivery, [], RunBudget())
        self.assertNotIn('scope_summary', result['output_object'])

    def test_partial_batch_cannot_conclude_whole_encounter_absent(self):
        entries = self.entries([('奥美拉唑', '抗菌药物')])
        self.delivery.scope_universe = {**self.delivery.expected, 'elsewhere': dict(entry_id='elsewhere')}
        result = self.validate([])
        runtime.annotate_report(result, self.delivery, [], RunBudget())
        self.assertNotIn('scope_summary', result['output_object'])

    def test_private_scope_provenance_survives_model_visibility(self):
        entry = self.entries([('奥美拉唑', '抗菌药物')])[0]
        self.delivery.medications = []
        self.delivery.activate([dict(block_id='record.medications', items=[model_medication(entry)], originals=[])])
        delivered = self.delivery.medications[0]['items'][0]['scope_screen']
        self.assertEqual(delivered, entry['scope_screen'])
