"""Institutional PPI policy, synthetic prescriptions and host-bound evidence only."""
from copy import deepcopy
import json
import hashlib
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from app.services.ppi_review_content import clinical_policy_facts, identify_drug, load_content
from app.services.ppi_review_workflow import (clinical_item, fixed_definition,
    qualified_definition, definition_content_version)
from app.services import general_workflow_v2_executors as ex
from app.services.table_review_result_contract import GuidelineDelivery, bind_guideline_delivery, build_judgement_material
from app.services.table_supply_days import compute_supply_days
from app.services.ppi_review_workflow import retrieval_query_groups
from tests.unit import test_ppi_review_s1s2 as fixtures


class ClinicalPolicyTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReviewContractTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        text = 'PPI口服剂适应证清单：GERD、消化性溃疡、卓-艾综合征、H.pylori根除；预防用药指征：抗血小板治疗伴出血危险因素。'
        self.evidence(text)

    def evidence(self, text, document='synthetic-guideline', page=2):
        self.f.receipt = self.f.registry.mint(document_id=document, document_name='合成指南',
            usage='formal_evidence', runtime_owner='workflow', chunk_id='chunk-' + hashlib.sha256(text.encode()).hexdigest(), page_no=page,
            parse_run_id='synthetic-parse', projection_id='synthetic-projection',
            excerpt=text, origin_run_id='synthetic-run')
        self.f.allowed = frozenset({document})
        self.f.delivery = bind_guideline_delivery(registry=self.f.registry, run_id='synthetic-run',
            item_key=self.f.prescription['item_key'], source_ref=self.f.receipt.source_ref,
            delivered_text=text, allowed_document_ids=self.f.allowed)
        for c in self.f.model['checks']:
            c['basis'] = [dict(source_ref=self.f.receipt.source_ref, quote=text)]

    def diagnosis(self, text):
        self.f.prescription['fields']['diagnoses'] = text
        refs = [r for r in self.f.prescription['cell_refs'].values() if r['field'] == 'diagnoses']
        for ref in refs:
            ref['value'] = text
        for c in self.f.model['checks']:
            for claim in c['fact_refs']:
                if claim['ref_id'] in {r['ref_id'] for r in refs}:
                    claim['quote'] = text

    def partner(self, name):
        d = self.f.prescription['medications'][1]
        d['fields']['raw_name'] = name
        d['cell_refs']['raw_name']['value'] = name
        d['drug_identity'] = identify_drug(name)
        for c in self.f.model['checks']:
            for claim in c['fact_refs']:
                if claim['ref_id'] == d['cell_refs']['raw_name']['ref_id']:
                    claim['quote'] = name

    def indication(self):
        return next(c for c in self.f.model['checks'] if c['check_key'] == 'indication')

    def result(self, **kwargs):
        return self.f.run_contract(content_version='v2', **kwargs)

    def checks(self, **kwargs):
        return {c['check_key']: c for c in self.result(**kwargs)['checks']}

    def facts(self):
        return clinical_policy_facts(self.f.prescription, 'v2')

    def test_pci_without_antiplatelet_cannot_be_reasonable_but_negative_requires_model_basis(self):
        for diagnosis in ('PCI术后复诊', '冠脉支架术后', '冠状动脉支架植入术后', '冠脉介入术后'):
            with self.subTest(diagnosis=diagnosis):
                self.diagnosis(diagnosis)
                self.assertEqual(self.facts()['triggered_rules'], ['pci_without_antiplatelet'])
                self.indication().update(verdict='合理', assessability='checked')
                c = self.checks()['indication']
                self.assertEqual(c['verdict'], '需人工')
                self.assertIn('institution_policy_requires_unreasonable_assessment', c['gap_reasons'])
                self.indication()['verdict'] = '不合理'
                self.assertEqual(self.checks()['indication']['verdict'], '不合理')
                self.assertEqual(self.result()['verdict'], '不合理')

    def test_antiplatelet_aliases_keep_indication_open_and_are_not_automatic_approval(self):
        self.diagnosis('PCI术后')
        for name in ('阿司匹林肠溶片', '硫酸氢氯吡格雷片', '替格瑞洛片',
                     'Aspirin tablets', 'Clopidogrel tablets', 'Ticagrelor tablets'):
            with self.subTest(name=name):
                self.partner(name)
                self.assertTrue(self.facts()['antiplatelet_present'])
                self.assertFalse(self.facts()['triggered_rules'])
                self.indication().update(verdict='合理', assessability='checked')
                self.assertEqual(self.checks()['indication']['verdict'], '合理')
                self.indication().update(verdict='需人工', assessability='missing')
                self.assertEqual(self.checks()['indication']['verdict'], '需人工')

    def test_anticoagulant_is_separate_from_explicit_antiplatelet_condition(self):
        self.diagnosis('PCI术后')
        self.partner('华法林钠片')
        facts = self.facts()
        self.assertTrue(facts['anticoagulant_present'])
        self.assertFalse(facts['antiplatelet_present'])
        self.assertEqual(facts['required_verdict'], '不合理')
        self.assertNotEqual(self.checks()['gastroprotection']['assessability'], 'not_applicable')

    def test_uncertain_forms_are_excluded_and_cannot_establish_indication(self):
        for text in ('可疑胃溃疡', '疑似胃溃疡', '胃溃疡？', '?胃溃疡', '胃溃疡（可疑）',
                     '考虑胃溃疡', '胃溃疡待排'):
            with self.subTest(text=text):
                self.diagnosis(text)
                facts = self.facts()
                self.assertEqual(facts['eligible_diagnoses'], [])
                self.assertEqual(facts['excluded_diagnoses'][0]['text'], text)
                self.assertEqual(facts['triggered_rules'], ['uncertain_diagnosis_excluded'])
                self.indication()['verdict'] = '合理'
                self.assertEqual(self.checks()['indication']['verdict'], '需人工')
                self.indication()['verdict'] = '不合理'
                self.assertEqual(self.checks()['indication']['verdict'], '不合理')

    def test_definite_ulcer_and_mixed_diagnoses_are_not_overridden(self):
        for text in ('胃溃疡', '可疑胃溃疡；胃食管反流病', '疑似胃溃疡、十二指肠溃疡',
                     '胃溃疡？/胃食管反流病', '胃食管反流病\n胃溃疡（可疑）'):
            with self.subTest(text=text):
                self.diagnosis(text)
                self.assertTrue(self.facts()['eligible_diagnoses'])
                self.assertIsNone(self.facts()['required_verdict'])
                self.assertEqual(self.checks()['indication']['verdict'], '合理')
        self.diagnosis('可疑胃溃疡；高血压')
        self.indication().update(verdict='需人工', assessability='missing')
        self.assertEqual(self.checks()['indication']['verdict'], '需人工')

    def test_uncertain_pci_does_not_become_a_confirmed_postoperative_fact(self):
        self.diagnosis('疑似PCI术后；胃溃疡')
        self.assertFalse(self.facts()['pci_postoperative'])
        self.assertIsNone(self.facts()['required_verdict'])
        self.assertEqual(self.checks()['indication']['verdict'], '合理')
        for text in ('SPCI术后', '食管支架术后', '胆道支架置入术后', '股动脉支架术后', '支架术后'):
            with self.subTest(text=text):
                self.diagnosis(text)
                self.assertFalse(self.facts()['pci_postoperative'])
                self.assertIsNone(self.facts()['required_verdict'])

    def test_both_policy_negatives_keep_absent_invalid_old_and_other_item_evidence_closed(self):
        for diagnosis in ('PCI术后', '可疑胃溃疡'):
            with self.subTest(diagnosis=diagnosis):
                self.diagnosis(diagnosis)
                self.indication()['verdict'] = '不合理'
                original = deepcopy(self.indication()['basis'])
                other = GuidelineDelivery('synthetic-run', 'other-item', self.f.registry.registry_id,
                    self.f.receipt.source_ref, self.f.delivery.text)
                old = GuidelineDelivery('old-run', self.f.prescription['item_key'], self.f.registry.registry_id,
                    self.f.receipt.source_ref, self.f.delivery.text)
                for deliveries in ((), (other,), (old,)):
                    c = self.checks(deliveries=deliveries)['indication']
                    self.assertEqual(c['verdict'], '需人工')
                    self.assertEqual(c['basis_status'], '依据未核实')
                for basis in ([], [{'source_ref': 'fake', 'quote': '合成依据'}],
                              [{'source_ref': self.f.receipt.source_ref, 'quote': '未交付尾段。'}]):
                    self.indication()['basis'] = basis
                    c = self.checks()['indication']
                    self.assertEqual(c['verdict'], '需人工')
                    self.assertEqual(c['basis_status'], '依据未核实')
                self.indication()['basis'] = original
                self.assertEqual(self.checks()['indication']['verdict'], '不合理')

    def test_policy_reasonable_with_no_guideline_and_guideline_conflict_stay_manual(self):
        for diagnosis in ('PCI术后', '可疑胃溃疡'):
            self.diagnosis(diagnosis)
            self.indication().update(verdict='合理', basis=[], conflict=False)
            c = self.checks()['indication']
            self.assertEqual(c['verdict'], '需人工')
            self.assertEqual(c['basis_status'], '依据未核实')
            self.assertIn('依据未核实', c['reason'])
            self.evidence('PPI适应证清单：GERD、消化性溃疡；可疑GERD可使用质子泵抑制剂试验性治疗。')
            self.indication().update(verdict='不合理', basis=[dict(source_ref=self.f.receipt.source_ref,
                                      quote=self.f.delivery.text)], conflict=True)
            self.assertIn('guideline_conflict_requires_manual', self.checks()['indication']['gap_reasons'])
            self.assertEqual(self.checks()['indication']['verdict'], '需人工')

    def test_policy_does_not_make_indication_not_applicable_or_skip_ddi(self):
        self.diagnosis('PCI术后')
        checks = self.checks()
        for key in ('duplicate', 'ddi_clopidogrel', 'gastroprotection'):
            self.assertEqual(checks[key]['assessability'], 'not_applicable')
        self.assertNotEqual(checks['indication']['assessability'], 'not_applicable')
        self.assertNotEqual(checks['ddi_other']['assessability'], 'not_applicable')
        self.partner('硫酸氢氯吡格雷片')
        for key in ('ddi_clopidogrel', 'ddi_other'):
            c = next(c for c in self.f.model['checks'] if c['check_key'] == key)
            ref = self.f.prescription['medications'][1]['cell_refs']['raw_name']['ref_id']
            c['fact_refs'] = [r for r in c['fact_refs'] if r['ref_id'] != ref]
            self.assertIn('same_prescription_drug_facts_not_bound', self.checks()[key]['gap_reasons'])

    def test_policy_negative_requires_diagnosis_and_all_drug_facts_for_absence(self):
        self.diagnosis('PCI术后')
        self.indication()['verdict'] = '不合理'
        for field, code in [('raw_name', 'policy_partner_drug_facts_not_bound'),
                            ('diagnoses', 'diagnosis_fact_binding_missing')]:
            original = deepcopy(self.indication()['fact_refs'])
            ref_ids = {r['ref_id'] for r in self.f.prescription['cell_refs'].values() if r['field'] == field}
            if field == 'raw_name': ref_ids.add(self.f.prescription['medications'][1]['cell_refs'][field]['ref_id'])
            self.indication()['fact_refs'] = [r for r in original if r['ref_id'] not in ref_ids]
            self.assertIn(code, self.checks()['indication']['gap_reasons'])
            self.assertEqual(self.checks()['indication']['verdict'], '需人工')
            self.indication()['fact_refs'] = original

    def test_legacy_definition_material_and_verdict_do_not_enable_policy(self):
        old = fixed_definition(['synthetic-guideline'], content_version='v1')
        new = fixed_definition(['synthetic-guideline'])
        self.assertTrue(qualified_definition(old))
        # Exact baseline exported from origin/main dafd343, not regenerated v2.
        self.assertEqual(hashlib.sha256(json.dumps(old, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                         '49fb383d6c6d7da37b25e9371609c0be2799e0353c6fb6bfcddaa4fb0c598d6d')
        self.assertTrue(qualified_definition(new))
        self.assertEqual(definition_content_version(old), 'v1')
        self.assertEqual(definition_content_version(new), 'v2')
        self.assertNotEqual(old, new)
        self.assertNotIn('institution_policy', load_content('v1'))
        self.diagnosis('PCI术后')
        self.assertNotIn('institution_policy_facts', json.loads(clinical_item(self.f.prescription)['judgement']))
        self.assertNotIn('institution_policy_facts', self.f.run_contract())
        self.assertEqual(self.f.run_contract()['checks'][0]['verdict'], '合理')
        tampered = deepcopy(new)
        tampered['nodes'][2]['config']['body']['nodes'][2]['config']['prompt_template'] += '放宽口径'
        self.assertFalse(qualified_definition(tampered))

    def test_host_recomputes_policy_and_records_source_without_trusting_input_annotations(self):
        self.diagnosis('可疑胃溃疡；胃食管反流病')
        before = deepcopy(self.f.prescription)
        material = json.loads(clinical_item(self.f.prescription, content_version='v2')['judgement'])
        self.assertEqual(self.f.prescription, before)
        self.assertEqual(material['fields']['diagnoses'], before['fields']['diagnoses'])
        self.assertEqual(material['institution_policy_facts']['eligible_diagnoses'], ['胃食管反流病'])
        source = material['institution_policy_facts']['source']
        self.assertEqual(source, dict(authority='产品负责人', decision_date='2026-10-05', kind='机构点评口径'))
        self.f.prescription['institution_policy_facts'] = {'required_verdict': '不合理'}
        self.assertIsNone(self.result()['institution_policy_facts']['required_verdict'])
        self.assertEqual(self.result()['checklist_version'], 'ppi-checklist/v2')
        self.diagnosis('')
        self.assertIsNone(self.facts()['required_verdict'])
        self.assertIn('diagnosis_missing', self.checks()['indication']['gap_reasons'])

    def test_executor_uses_frozen_definition_for_prompt_and_result(self):
        self.diagnosis('PCI术后')
        for c in self.f.model['checks']:
            c['basis'] = []
        for version in ('v1', 'v2'):
            definition = fixed_definition(['synthetic-guideline'], content_version=version)
            nodes = definition['nodes'][2]['config']['body']['nodes']
            invoke = Mock(return_value=json.dumps(self.f.model))
            ctx = SimpleNamespace(table_definition=definition,
                table_item={'item_key': self.f.prescription['item_key'],
                            'frozen_input_json': json.dumps(self.f.prescription)},
                table_guideline_refs=frozenset(), table_deliveries=(), table_guideline_passages=(),
                registry=self.f.registry, parent_run_id='synthetic-run',
                manifest={'knowledge_scopes': {'guidelines': {'resolved_doc_ids': list(self.f.allowed)}}},
                llm_invoke=invoke)
            resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('[]')}},
                iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription, content_version=version))})
            judged = ex.exec_llm(ctx, nodes[2], resolver)
            prompt = invoke.call_args.kwargs['user_message']
            self.assertEqual('宿主机构口径事实' in prompt, version == 'v2')
            resolver.outputs['judge'] = judged.outputs
            result = ex.exec_table_review_result(ctx, nodes[3], resolver).outputs['object'].value
            self.assertEqual(result['checks'][0]['verdict'], '需人工' if version == 'v2' else '合理')
            self.assertEqual('institution_policy_facts' in result, version == 'v2')

    def days(self, days):
        drug = self.f.prescription['medications'][0]
        drug['fields'].update(quantity=str(days), frequency='qd')
        for k in ('quantity', 'frequency'):
            drug['cell_refs'][k].update(value=drug['fields'][k], raw_text=drug['fields'][k])
        drug['supply_days'] = compute_supply_days(drug['fields'], drug['cell_refs'])
        refs = build_judgement_material(self.f.prescription)['cell_refs']
        for c in self.f.model['checks']:
            c['fact_refs'] = [dict(ref_id=r['ref_id'], quote=r['value']) for r in refs.values() if r['value']]

    def duration(self):
        return next(c for c in self.f.model['checks'] if c['check_key'] == 'duration')

    def article19(self):
        self.evidence('第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量；对于某些慢性病、老年病或特殊情况，处方用量可适当延长，但医师应当注明理由。',
            '2a8fed7b-3954-46a1-8d75-e16c9021a746', 8)

    def test_other_definite_indication_exempts_pci_and_uncertain_constraints(self):
        for text in ('PCI术后；胃溃疡', 'PCI术后；反流性食管炎', '可疑胃溃疡；慢性胃炎'):
            self.diagnosis(text)
            self.assertIsNone(self.facts()['required_verdict'])
            self.assertEqual(self.checks()['indication']['verdict'], '合理')
        self.diagnosis('PCI术后；高血压')
        self.assertEqual(self.facts()['required_verdict'], '不合理')

    def test_list_exclusion_is_valid_negative_and_unrelated_positive_is_insufficient(self):
        self.diagnosis('PCI术后')
        self.indication().update(verdict='不合理', reason='清单列GERD、溃疡及抗血小板相关预防；本处方均无，仅PCI术后不符合任一指征。')
        self.assertEqual(self.checks()['indication']['verdict'], '不合理')
        self.evidence('建议联合应用质子泵抑制剂。')
        result = self.checks()['indication']
        self.assertEqual(result['verdict'], '需人工')
        self.assertEqual(result['basis_status'], '依据未核实')
        self.assertIn('indication_list_not_delivered', result['gap_reasons'])
        self.assertIn('缺本次交付', result['reason'])

    def test_duration_acute_28_and_7_and_emergency_4(self):
        self.diagnosis('急性胃炎')
        self.article19()
        self.days(28)
        self.assertEqual(self.facts()['duration_policy']['classification'], 'acute')
        self.assertEqual(self.facts()['duration_policy']['required_verdict'], '不合理')
        self.assertEqual(self.checks()['duration']['verdict'], '需人工')
        self.duration()['verdict'] = '不合理'
        self.assertEqual(self.checks()['duration']['verdict'], '不合理')
        self.days(7)
        self.duration()['verdict'] = '合理'
        self.assertIsNone(self.facts()['duration_policy']['required_verdict'])
        self.assertEqual(self.checks()['duration']['verdict'], '合理')
        self.f.prescription['fields']['department'] = '急诊'
        self.days(4)
        self.assertEqual(self.facts()['duration_policy']['outpatient_limit_days'], 3)
        self.duration()['verdict'] = '不合理'
        self.assertEqual(self.checks()['duration']['verdict'], '不合理')
        material = json.loads(clinical_item(self.f.prescription, content_version='v2')['judgement'])
        self.assertTrue(material['institution_policy_facts']['duration_policy']['emergency'])
        self.assertNotIn('department', material['fields'])

    def test_duration_chronic_28_ulcer_12_weeks_and_mixed(self):
        self.article19()
        for diagnosis, expected in [('慢性胃炎', 'chronic'), ('急性胃炎；慢性胃炎', 'mixed'),
                                    ('腹痛；胃溃疡', 'mixed')]:
            self.diagnosis(diagnosis)
            self.days(28)
            facts = self.facts()['duration_policy']
            self.assertEqual(facts['classification'], expected)
            self.assertIsNone(facts['required_verdict'])
            self.assertEqual(self.checks()['duration']['verdict'], '合理')
        self.diagnosis('胃溃疡')
        self.days(84)
        self.assertEqual(self.facts()['duration_policy']['guideline_upper_days'], 56)
        self.assertEqual(self.facts()['duration_policy']['required_verdict'], '不合理')
        self.duration()['verdict'] = '不合理'
        self.assertEqual(self.checks()['duration']['basis_status'], '依据未核实')
        self.evidence('消化性溃疡治疗：十二指肠溃疡疗程4~6周，胃溃疡6~8周；高危因素或巨大溃疡可延长到12周。', page=6)
        self.assertEqual(self.checks()['duration']['verdict'], '不合理')
        self.diagnosis('胃溃疡；巨大溃疡')
        self.assertEqual(self.facts()['duration_policy']['guideline_upper_days'], 84)
        self.assertIsNone(self.facts()['duration_policy']['required_verdict'])
        self.duration()['verdict'] = '合理'
        self.assertEqual(self.checks()['duration']['verdict'], '合理')

    def test_duration_unknown_and_unrelated_chronic_comorbidity(self):
        self.diagnosis('未收录合成诊断；糖尿病')
        self.days(28)
        self.assertEqual(self.facts()['duration_policy']['classification'], 'unknown')
        self.assertIsNone(self.facts()['duration_policy']['required_verdict'])
        self.diagnosis('急性胃炎；糖尿病；高血压')
        self.assertEqual(self.facts()['duration_policy']['classification'], 'acute')
        self.diagnosis('疑似胃溃疡；急性胃炎')
        self.assertEqual(self.facts()['duration_policy']['classification'], 'acute')
        self.diagnosis('Barrett食管；腹痛')
        self.assertEqual(self.facts()['duration_policy']['classification'], 'mixed')
        self.assertIsNone(self.facts()['duration_policy']['guideline_upper_days'])

    def test_duration_evidence_and_supply_binding_are_item_bound(self):
        self.diagnosis('急性胃炎')
        self.days(28)
        self.article19()
        self.duration()['verdict'] = '不合理'
        for deliveries in ((), (GuidelineDelivery('synthetic-run', 'other-item', self.f.registry.registry_id,
                              self.f.receipt.source_ref, self.f.delivery.text),)):
            result = self.checks(deliveries=deliveries)['duration']
            self.assertEqual(result['verdict'], '需人工')
            self.assertEqual(result['basis_status'], '依据未核实')
        self.duration()['fact_refs'] = [r for r in self.duration()['fact_refs']
                                     if r['ref_id'] not in self.f.prescription['medications'][0]['supply_days']['input_refs']]
        self.assertIn('supply_days_inputs_not_bound', self.checks()['duration']['gap_reasons'])

    def test_v2_fixed_list_queries_are_reserved_and_v1_recall_stays_frozen(self):
        groups = retrieval_query_groups(self.f.prescription, '核心', content_version='v2')
        self.assertEqual([n for _, n in groups], [2, 2, 2, 2, 2, 2])
        self.assertIn('适应证', groups[0][0])
        self.assertIn('预防SRMD的药物使用指征', groups[1][0])
        self.assertEqual(sum(n for _, n in groups), 12)
        self.assertEqual([n for _, n in retrieval_query_groups(self.f.prescription, '核心')], [2, 3, 4, 3])
        policy = load_content('v2')['institution_policy']
        self.assertIn('清单原文', policy['evidence_instruction'])
        self.assertIn('一般正向联用/治疗建议本身不是冲突', policy['evidence_instruction'])
        self.assertNotIn('不得用正向联用/治疗建议反推', policy['evidence_instruction'])

    def test_positive_list_recommendation_does_not_create_policy_conflict(self):
        self.diagnosis('PCI术后')
        self.indication().update(verdict='不合理', conflict=True)
        c = self.checks()['indication']
        self.assertEqual(c['verdict'], '不合理')
        self.assertFalse(c['conflict'])
        self.assertTrue(c['unsupported_policy_conflict_ignored'])
        self.assertNotIn('guideline_conflict_requires_manual', c['gap_reasons'])
        # Explicit trial permission only counts if actually quoted/delivered.
        self.evidence('适应证清单：GERD、消化性溃疡；疑似GERD可以PPI试验性治疗。')
        c = self.checks()['indication']
        self.assertTrue(c['conflict'])
        self.assertEqual(c['verdict'], '需人工')

    def test_retrieval_selects_returned_host_receipts_for_lists_and_article(self):
        from app.services.ppi_review_workflow import select_policy_retrieval_hits
        g = load_content('v2')['institution_policy']['retrieval_queries'][0]
        def hit(doc, page, text):
            receipt = self.f.registry.mint(document_id=doc, document_name='合成来源',
                usage='formal_evidence', runtime_owner='workflow', chunk_id=hashlib.sha256(text.encode()).hexdigest(),
                page_no=page, parse_run_id='parse', projection_id='projection', excerpt=text, origin_run_id='synthetic-run')
            return dict(source_ref=receipt.source_ref, content=text)
        noise = hit('synthetic-other', 2, '其他适应证')
        oral = hit(g['navigation_document_id'], 2, '表题：表1-1 PPI口服剂适应证；GERD；消化性溃疡；H.pylori根除')
        injection = hit(g['navigation_document_id'], 2, '表题：表1-2 PPI注射剂适应证；GERD；消化性溃疡；应激损伤')
        payload = {'results': [noise, oral, injection]}
        selected = select_policy_retrieval_hits([payload], [(g['query'], 2)], registry=self.f.registry, content_version='v2')
        self.assertEqual(selected, [[oral, injection]])
        self.assertEqual(select_policy_retrieval_hits([payload], [(g['query'], 2)], registry=self.f.registry, content_version='v1'), [[noise, oral]])
        article = hit('2a8fed7b-3954-46a1-8d75-e16c9021a746', 8, '第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量')
        selected = select_policy_retrieval_hits([{'results':[noise, injection, article]}],
            [('处方一般不得超过七日用量 急诊处方一般不得超过三日用量', 2)], registry=self.f.registry, content_version='v2')
        self.assertEqual(selected[0][0], article)
        # No returned article -> no fabricated or stored paragraph is added.
        selected = select_policy_retrieval_hits([{'results':[noise]}],
            [('处方一般不得超过七日用量', 2)], registry=self.f.registry, content_version='v2')
        self.assertEqual(selected, [[noise]])

    def test_negative_trial_recommendation_is_not_explicit_permission(self):
        self.diagnosis('可疑胃溃疡')
        self.evidence('PPI适应证清单：GERD、消化性溃疡；可疑胃溃疡不推荐使用PPI试验性治疗。')
        self.indication().update(verdict='不合理', conflict=True)
        result = self.checks()['indication']
        self.assertEqual(result['verdict'], '不合理')
        self.assertFalse(result['conflict'])
        self.assertTrue(result['unsupported_policy_conflict_ignored'])
        # Exact permission formulations observed in the bound pediatric/LPRD
        # texts must not be rejected by a too-narrow keyword recognizer.
        for quote in ('用药仅限于明确或可疑GERD的酸性相关食管损伤的治疗与缓解症状。',
                      'PPI试验性治疗适合作为临床上疑诊LPRD时的初筛试验。',
                      'PPI是目前试验性治疗LPRD的首选药物。'):
            self.evidence('PPI适应证清单：GERD、消化性溃疡；' + quote)
            checked = self.checks()['indication']
            self.assertEqual(checked['verdict'], '需人工')
            self.assertTrue(checked['conflict'])
