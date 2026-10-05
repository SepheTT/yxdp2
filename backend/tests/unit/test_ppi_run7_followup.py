"""Run 7 follow-up: synthetic facts, frozen versions and current deliveries."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, MagicMock, patch

from tests.unit import test_ppi_clinical_policy as fixtures
from app.services.ppi_review_content import clinical_policy_facts, load_content
from app.services.ppi_review_workflow import fixed_definition, definition_content_version, clinical_item
from app.services.ppi_io_control import (host_conclusion_drafts, required_policy_evidence,
    retrieve_policy_evidence, policy_evidence_delivered)
from app.services.table_review_result_contract import bind_guideline_delivery, model_result_schema
from app.services.table_supply_days import compute_supply_days
from app.services import general_workflow_v2_executors as ex


class Run7FollowupTests(unittest.TestCase):
    def setUp(self):
        self.policy = fixtures.ClinicalPolicyTests()
        self.policy.setUp()
        self.addCleanup(self.policy.doCleanups)
        self.f = self.policy.f
        self.policy.diagnosis('高血压')

    def facts(self):
        return clinical_policy_facts(self.f.prescription, 'v4')

    def checks(self, **kwargs):
        return {c['check_key']: c for c in self.f.run_contract(content_version='v4', **kwargs)['checks']}

    def age(self, value):
        self.f.prescription['fields']['age'] = value

    def short_partner(self, name, days=7):
        self.policy.partner(name)
        d = self.f.prescription['medications'][1]
        d['fields'].update(specification='10mg', quantity=str(days), dose='10mg', frequency='qd')
        d['supply_days'] = compute_supply_days(d['fields'], {})

    def evidence_set(self, ids, extra_list=True):
        entries = load_content('v4')['institution_policy']['deterministic_evidence_queries']
        texts = {
            'renal_sup': '危险因素：急性肾功能衰竭或接受肾脏替代治疗。',
            'nsaid_low_risk': '没有危险因素的低风险患者，不需要预防性用药。',
            'nsaid_risks': '危险因素：年龄>65岁；溃疡病史；抗凝剂或糖皮质激素。',
            'antithrombotic_risks': '危险因素包括老年>65岁，消化道出血或溃疡史，联用其他抗栓药。',
            'antithrombotic_ppi': '建议消化道损伤高风险患者联用PPI。',
        }
        deliveries = [self.f.delivery] if extra_list else []
        allowed = set(self.f.allowed) if extra_list else set()
        for e in entries:
            if e['id'] in ids:
                self.policy.evidence(texts[e['id']], e['document_id'], e['page_no'])
                deliveries.append(self.f.delivery)
                allowed.add(e['document_id'])
        return dict(deliveries=tuple(deliveries), allowed_document_ids=frozenset(allowed))

    def test_certain_is_not_a_ppi_indication_and_prompt_says_so(self):
        self.policy.diagnosis('腹痛；疑似胃溃疡')
        facts = self.facts()
        self.assertEqual(facts['certain_diagnoses'], ['腹痛'])
        self.assertNotIn('eligible_diagnoses', facts)
        self.assertIsNone(facts['required_verdict'])
        self.assertEqual(facts['duration_policy']['classification'], 'acute')
        definition = fixed_definition(['synthetic-guideline'], content_version='v4')
        prompt = definition['nodes'][2]['config']['body']['nodes'][2]['config']['prompt_template']
        self.assertIn('确定诊断≠PPI适应证', prompt)
        self.assertNotIn('eligible_diagnoses', clinical_item(self.f.prescription, content_version='v4')['judgement'])
        self.assertNotIn('fact_refs', model_result_schema(content_version='v4')['properties']['checks']['items']['properties'])
        self.assertNotIn('maxItems', model_result_schema(content_version='v4')['properties']['checks'])

    def test_versions_remain_recognizable(self):
        for v in ('v1', 'v2', 'v3', 'v4'):
            self.assertEqual(definition_content_version(fixed_definition(['synthetic-guideline'], content_version=v)), v)

    def test_only_clear_ppi_course_terms_expand(self):
        for diagnosis in ('慢性萎缩性胃炎', '喉咽反流', '反流性咽喉炎'):
            self.policy.diagnosis(diagnosis)
            self.assertEqual(self.facts()['duration_policy']['classification'], 'chronic')
        for diagnosis in ('胃炎', '食管炎', '腹胀', '高血压；慢性肾功能不全'):
            self.policy.diagnosis(diagnosis)
            self.assertEqual(self.facts()['duration_policy']['classification'], 'unknown')

    def test_chronic_renal_requires_no_other_treatment_or_prevention(self):
        for diagnosis, required in [('慢性肾功能不全', '不合理'), ('慢性肾脏病5期', '不合理'),
                ('慢性肾脏病5期血液透析', None), ('慢性肾功能不全；胃溃疡', None),
                ('慢性肾功能不全；急性肾功能衰竭', None)]:
            self.policy.diagnosis(diagnosis)
            self.assertEqual(self.facts()['required_verdict'], required)
        self.policy.diagnosis('慢性肾功能不全')
        self.policy.partner('利伐沙班片')
        self.age('65岁')
        self.assertIsNone(self.facts()['required_verdict'])

    def test_renal_negative_needs_both_list_and_current_renal_clause(self):
        self.policy.diagnosis('慢性肾功能不全')
        self.assertEqual(self.checks()['indication']['verdict'], '需人工')
        kwargs = self.evidence_set(['renal_sup'])
        c = self.checks(**kwargs)
        self.assertEqual(c['indication']['verdict'], '不合理')
        self.assertEqual(c['duration']['verdict'], '不合理')
        self.assertEqual(c['duration']['determination_source'], 'host_inherited_no_ppi_indication')
        self.assertEqual(c['duration']['basis'], c['indication']['basis'])
        self.assertEqual(c['dose']['verdict'], '合理')
        self.assertEqual(self.checks(deliveries=())['indication']['verdict'], '需人工')

    def test_nsaid_risk_boundary_short_course_and_cox2(self):
        self.short_partner('布洛芬片')
        for age, expected in [('64岁', '不合理'), ('65岁', '合理'), ('66岁', '合理'), ('未知', None)]:
            self.age(age)
            self.assertEqual(self.facts()['gastroprotection_risk']['required_verdict'], expected)
        self.age('40岁')
        self.short_partner('布洛芬片', 8)
        self.assertIsNone(self.facts()['gastroprotection_risk']['required_verdict'])
        self.short_partner('塞来昔布胶囊')
        self.assertIsNone(self.facts()['gastroprotection_risk']['required_verdict'])
        self.short_partner('布洛芬片')
        self.policy.diagnosis('既往胃溃疡')
        self.assertEqual(self.facts()['gastroprotection_risk']['required_verdict'], '合理')

    def test_uncertain_and_negated_history_is_not_positive_risk(self):
        self.short_partner('布洛芬片')
        self.age('40岁')
        for diagnosis in ('疑似胃溃疡', '否认胃溃疡史', '无消化道出血史'):
            self.policy.diagnosis(diagnosis)
            self.assertNotIn('recorded_ulcer_or_gi_bleeding', self.facts()['gastroprotection_risk']['nsaid_risk_factors'])

    def test_nsaid_low_risk_requires_original_delivery(self):
        self.short_partner('布洛芬片')
        self.age('40岁')
        self.assertEqual(self.checks()['gastroprotection']['verdict'], '需人工')
        kwargs = self.evidence_set(['nsaid_low_risk', 'nsaid_risks'])
        self.assertEqual(self.checks(**kwargs)['gastroprotection']['verdict'], '不合理')
        partial = dict(kwargs, deliveries=kwargs['deliveries'][:2])
        self.assertEqual(self.checks(**partial)['gastroprotection']['verdict'], '需人工')

    def test_oral_anticoagulant_factors_and_missing_age(self):
        for name in ('利伐沙班片', '华法林钠片', 'Apixaban tablets'):
            self.policy.partner(name)
            self.age('40岁')
            risk = self.facts()['gastroprotection_risk']
            self.assertTrue(risk['oral_anticoagulant_present'])
            self.assertEqual(risk['required_verdict'], '不合理')
            self.age('65岁')
            self.assertEqual(self.facts()['gastroprotection_risk']['required_verdict'], '合理')
            self.age('未知')
            self.assertIsNone(self.facts()['gastroprotection_risk']['required_verdict'])
        self.age('40岁')
        self.policy.diagnosis('胃食管反流病')
        self.assertIn('recorded_consensus_gi_risk', self.facts()['gastroprotection_risk']['anticoagulant_risk_factors'])
        self.policy.partner('依诺肝素注射液')
        self.assertFalse(self.facts()['gastroprotection_risk']['oral_anticoagulant_present'])

    def test_anticoagulant_negative_requires_risk_and_ppi_recommendation(self):
        self.policy.partner('利伐沙班片')
        self.age('40岁')
        kwargs = self.evidence_set(['antithrombotic_risks'])
        self.assertEqual(self.checks(**kwargs)['gastroprotection']['verdict'], '需人工')
        kwargs = self.evidence_set(['antithrombotic_risks', 'antithrombotic_ppi'])
        self.assertEqual(self.checks(**kwargs)['gastroprotection']['verdict'], '不合理')

    def test_multiple_antithrombotics_distinct_agents_and_other_risks(self):
        self.policy.partner('利伐沙班片')
        self.age('40岁')
        partner = self.f.prescription['medications'][1]
        self.f.prescription['medications'].append(deepcopy(partner))
        self.assertNotIn('multiple_antithrombotic_agents', self.facts()['gastroprotection_risk']['anticoagulant_risk_factors'])
        self.f.prescription['medications'][-1]['fields']['raw_name'] = '阿司匹林肠溶片'
        self.assertIn('multiple_antithrombotic_agents', self.facts()['gastroprotection_risk']['anticoagulant_risk_factors'])
        self.f.prescription['medications'][-1]['fields']['raw_name'] = '泼尼松片'
        self.assertIn('concomitant_glucocorticoid', self.facts()['gastroprotection_risk']['anticoagulant_risk_factors'])

    def test_model_all_indication_exclusion_inherits_duration_only_with_verified_basis(self):
        self.policy.diagnosis('胃炎')
        indication = self.policy.indication()
        indication.update(verdict='不合理', reason='无任何PPI治疗或预防适应证。')
        duration = next(c for c in self.f.model['checks'] if c['check_key'] == 'duration')
        duration.update(verdict='需人工', reason='宿主分类unknown')
        self.assertEqual(self.checks()['duration']['verdict'], '不合理')
        indication['basis'] = []
        self.assertEqual(self.checks()['duration']['verdict'], '需人工')

    def test_partial_exclusion_and_positive_prevention_do_not_inherit(self):
        self.policy.indication().update(verdict='不合理', reason='无溃疡治疗适应证。')
        duration = next(c for c in self.f.model['checks'] if c['check_key'] == 'duration')
        duration['verdict'] = '需人工'
        self.policy.partner('氯吡格雷片')
        self.assertEqual(self.checks()['duration']['verdict'], '需人工')
        self.policy.indication()['reason'] = '无任何PPI治疗或预防适应证。'
        self.assertEqual(self.checks()['duration']['verdict'], '需人工')

    def test_empty_diagnosis_does_not_become_host_all_indications_exclusion(self):
        self.policy.diagnosis('')
        self.age('40岁')
        self.policy.partner('利伐沙班片')
        self.assertIsNone(self.facts()['required_verdict'])

    def test_policy_literal_retrieval_uses_existing_scope_and_mints_real_location(self):
        e = load_content('v4')['institution_policy']['deterministic_evidence_queries'][0]
        scope = SimpleNamespace(canonical_scopes=[SimpleNamespace(doc_id=e['document_id'],
            active_parse_run_id='parse-current', active_projection_id='projection-current')],
            authoritative_doc_title=lambda doc: '合成指南')
        ctx = SimpleNamespace(conn_factory=MagicMock(), registry=self.f.registry, user_id='synthetic-user', parent_run_id='synthetic-run')
        rows = [{'kb_chunk_id':'synthetic-renal', 'page_no':9, 'evidence_text':'急性肾功能衰竭或接受肾脏替代治疗'}]
        with patch('app.services.document_retrieval_gateway.resolve_retrieval_scope', return_value=scope) as resolve, \
             patch('app.services.document_retrieval_gateway.find_canonical_children_literal', return_value=rows) as find:
            hits = retrieve_policy_evidence(ctx, e)
        self.assertEqual(resolve.call_args.args[2].requested_doc_ids, (e['document_id'],))
        self.assertEqual(find.call_args.kwargs['literal_keyword'], e['literal_keyword'])
        receipt = self.f.registry.get(hits[0]['source_ref'])
        self.assertEqual((receipt.parse_run_id,receipt.projection_id,receipt.page_no), ('parse-current','projection-current',9))
        self.assertTrue(policy_evidence_delivered([dict(hits[0],document_id=receipt.document_id)], e))

    def test_forbidden_scope_or_no_clause_never_mints_evidence(self):
        entry = load_content('v4')['institution_policy']['deterministic_evidence_queries'][0]
        ctx = SimpleNamespace(conn_factory=MagicMock(), registry=Mock(), user_id='synthetic-user', parent_run_id='synthetic-run')
        with patch('app.services.document_retrieval_gateway.resolve_retrieval_scope', return_value=SimpleNamespace(canonical_scopes=[])):
            self.assertEqual(retrieve_policy_evidence(ctx, entry), [])
        ctx.registry.mint.assert_not_called()

    def test_executor_supplements_and_binds_only_current_delivered_policy_clauses(self):
        from contextlib import contextmanager
        from app.services import general_task_service
        self.age('40岁')
        self.policy.partner('利伐沙班片')
        kwargs = self.evidence_set(['antithrombotic_risks', 'antithrombotic_ppi'])
        docs = list(kwargs['allowed_document_ids'])
        definition = fixed_definition(docs, content_version='v4')
        nodes = definition['nodes'][2]['config']['body']['nodes']
        @contextmanager
        def connection():
            yield object()
        ctx = SimpleNamespace(parent_run_id='synthetic-run', parent_skill_id='synthetic-skill',
            user_id='synthetic-user', is_admin=False, run_purpose='production_review', registry=self.f.registry,
            conn_factory=connection, table_definition=definition,
            table_item={'item_key': self.f.prescription['item_key'], 'frozen_input_json': json.dumps(self.f.prescription)},
            table_cost={}, manifest={'knowledge_scopes': {'guidelines': {'resolved_doc_ids': docs}}})
        extras = {entry['id']: [] for entry in required_policy_evidence(self.facts(), load_content('v4'))}
        for d in kwargs['deliveries'][1:]:
            receipt = self.f.registry.get(d.source_ref)
            for e in load_content('v4')['institution_policy']['deterministic_evidence_queries']:
                hit = dict(source_ref=d.source_ref, excerpt=d.text, page_no=receipt.page_no,
                           doc_title=receipt.document_name, document_id=receipt.document_id)
                if e['id'] in extras and policy_evidence_delivered([hit], e):
                    extras[e['id']].append(hit)
        resolver = ex.ValueResolver({'query': {'text': ex.RuntimeValue('合成查询')}})
        empty = Mock(return_value=json.dumps({'results': []}))
        with patch.object(general_task_service, '_build_skill_runtime_tools', return_value=([], {'search_skill_kb': empty}, [])), \
             patch('app.services.ppi_io_control.retrieve_policy_evidence', side_effect=lambda ctx, e: extras[e['id']]) as fallback:
            value = ex.exec_knowledge_retrieval(ctx, nodes[1], resolver)
        self.assertEqual(fallback.call_count, 2)
        self.assertEqual(len(ctx.table_guideline_passages), 2)
        self.assertEqual(set(value.trace['policy_evidence_fallback'].values()), {'retrieved'})
        ctx.llm_invoke = Mock(return_value=json.dumps(self.f.model))
        resolver.outputs['guidelines'] = value.outputs
        resolver.iteration_vars = {'item': ex.RuntimeValue(clinical_item(self.f.prescription, content_version='v4'))}
        result = ex.exec_llm(ctx, nodes[2], resolver)
        prompt = ctx.llm_invoke.call_args.kwargs['user_message']
        self.assertIn('certain_diagnoses', prompt)
        self.assertNotIn('eligible_diagnoses', prompt)
        self.assertIn('anticoagulant_risk_factors', prompt)
        self.assertEqual(len(ctx.table_deliveries), 2)
        resolver.outputs['judge'] = result.outputs
        checked = ex.exec_table_review_result(ctx, nodes[3], resolver).outputs['object'].value
        gastro = next(c for c in checked['checks'] if c['check_key'] == 'gastroprotection')
        self.assertEqual(gastro['verdict'], '不合理')
        self.assertEqual({b['page_no'] for b in gastro['basis']}, {2, 3})


if __name__ == '__main__':
    unittest.main()
