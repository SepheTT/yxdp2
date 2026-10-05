"""PPI v3 repairs versus substantive evidence failures, synthetic data only."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.unit import test_ppi_clinical_policy as policy_fixtures
from app.services.ppi_review_content import clinical_policy_facts, load_content
from app.services.ppi_review_workflow import fixed_definition, definition_content_version, clinical_item
from app.services.ppi_io_control import (match_delivered_quote, retrieve_article19,
                                        COMMON_QUOTE_MIN_CHARS)
from app.services.table_review_result_contract import (validate_table_review_result,
    decode_table_review_result, TableReviewProtocolError, GuidelineDelivery)
from app.services import general_workflow_v2_executors as ex
from app.services.table_supply_days import compute_supply_days


class IOControlTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_fixtures.ClinicalPolicyTests()
        self.policy.setUp()
        self.addCleanup(self.policy.doCleanups)
        self.f = self.policy.f

    def result(self, **kwargs):
        return self.f.run_contract(content_version='v3', **kwargs)

    def checks(self, **kwargs):
        return {c['check_key']: c for c in self.result(**kwargs)['checks']}

    def duration(self, diagnosis='腹痛', days=14, emergency=False):
        self.policy.diagnosis(diagnosis)
        if emergency:
            self.f.prescription['fields']['department'] = '急诊'
        self.policy.days(days)
        d = self.f.prescription['medications'][0]
        doc = load_content('v3')['prescription_quantity_basis']['navigation']['document_id']
        self.policy.evidence('第十九条 处方一般不得超过7日用量；急诊处方一般不得超过3日用量。', doc, 8)
        # Rebuild model fact quotes after modifying the synthetic cells.
        for c in self.f.model['checks']:
            c['fact_refs'] = []
        return d

    def test_binding_repair_all_dimensions_and_invalid_refs_are_ignored(self):
        for c in self.f.model['checks']:
            c['fact_refs'] = [{'ref_id': '[F999]'}, {'ref_id': 'other-prescription'}]
            c['medication_ids'] = ['other-prescription-medication']
        r = self.result()
        self.assertEqual(len(r['checks']), 13)
        self.assertEqual(r['verdict'], '合理')
        for c in r['checks']:
            self.assertTrue(c['fact_refs'])
            self.assertFalse(c['gap_reasons'])
            self.assertNotIn('other-prescription', {x['ref_id'] for x in c['fact_refs']})

    def test_fabricated_fact_quote_is_optional_annotation(self):
        self.f.model['checks'][0]['fact_refs'][0]['quote'] = '编造诊断'
        c = self.checks()['indication']
        self.assertEqual(c['verdict'], '合理')
        self.assertFalse(c['gap_reasons'])
        self.assertEqual(self.checks()['dose']['verdict'], '合理')

    def test_host_display_does_not_invent_missing_diagnosis(self):
        self.policy.diagnosis('')
        self.assertEqual(self.checks()['indication']['host_facts']['diagnoses'], '')

    def test_quote_normalization_and_common_fragment_emit_actual_delivery(self):
        original = '指南：PPI治疗适应证包括胃食管反流病以及消化性溃疡，按患者疾病情况调整治疗方案。'
        variant = '指南:PPI 治疗适应证包括胃食管反流病以及消化性溃疡,\n按患者疾病情况调整治疗方案。'
        self.policy.evidence(original)
        c = self.f.model['checks'][0]
        c.update(verdict='不合理', basis=[dict(source_ref=self.f.receipt.source_ref, quote=variant)])
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '不合理')
        self.assertIn(checked['basis'][0]['quote'], original)
        self.assertIn('basis_quote_normalized', checked['io_repairs'])
        fragment = 'PPI治疗适应证包括胃食管反流病以及消化性溃疡，按患者疾病情况调整治疗方案'
        self.assertGreaterEqual(len(fragment), COMMON_QUOTE_MIN_CHARS)
        matched = match_delivered_quote(fragment + '少量变体', original)
        self.assertIsNotNone(matched)
        self.assertIn(matched[0], original)
        self.assertNotIn('少量变体', matched[0])
        self.assertIsNone(match_delivered_quote('胃食管反流病：未交付的完全不同建议，禁止使用PPI。', original))
        self.assertIsNone(match_delivered_quote('，， \n', original))

    def test_only_delivered_evidence_can_support_negative(self):
        c = self.f.model['checks'][0]
        c.update(verdict='不合理', basis=[{'source_ref': '[G999]', 'quote': '未交付的指南原文'}])
        self.assertEqual(self.checks()['indication']['verdict'], '需人工')
        self.assertIn('依据未核实', self.checks()['indication']['gap_reasons'])
        c['basis'] = [dict(source_ref=self.f.receipt.source_ref, quote='完全未交付的尾段依据')]
        self.assertEqual(self.checks()['indication']['verdict'], '需人工')
        for delivery in [GuidelineDelivery('other-run', self.f.delivery.item_key, self.f.delivery.registry_id,
                                         self.f.delivery.source_ref, self.f.delivery.text),
                         GuidelineDelivery(self.f.delivery.run_id, 'other-item', self.f.delivery.registry_id,
                                         self.f.delivery.source_ref, self.f.delivery.text)]:
            c['basis'][0]['quote'] = self.f.delivery.text
            self.assertEqual(self.checks(deliveries=(delivery,))['indication']['verdict'], '需人工')

    def test_invalid_extra_basis_does_not_destroy_valid_negative_or_reasonable(self):
        c = self.f.model['checks'][0]
        c.update(verdict='不合理')
        c['basis'].append({'source_ref': 'other-item', 'quote': '假引用'})
        self.assertEqual(self.checks()['indication']['verdict'], '不合理')
        c.update(verdict='合理', basis=[{'source_ref': 'other-item', 'quote': '假引用'}])
        self.assertEqual(self.checks()['indication']['verdict'], '合理')
        self.assertFalse(self.checks()['indication']['basis'])

    def test_host_duration_override_and_missing_model_dimension(self):
        self.duration()
        duration = next(c for c in self.f.model['checks'] if c['check_key'] == 'duration')
        duration.update(verdict='合理', conflict=True, reason='模型试图放行')
        c = self.checks()['duration']
        self.assertEqual(c['verdict'], '不合理')
        self.assertTrue(c['model_host_conflict'])
        self.assertNotIn('模型试图放行', c['reason'])
        self.assertFalse(c['conflict'])
        self.assertFalse(c['gap_reasons'])
        self.assertTrue(any(r['field'] == 'diagnoses' for r in c['fact_refs']))
        self.f.model['checks'] = [x for x in self.f.model['checks'] if x['check_key'] != 'duration']
        self.assertEqual(self.checks()['duration']['verdict'], '不合理')
        self.assertEqual(self.result()['verdict'], '不合理')

    def test_host_negative_without_delivered_required_clause_remains_manual(self):
        self.duration()
        self.policy.evidence('与处方用量无关的合成指南建议。')
        c = self.checks()['duration']
        self.assertEqual(c['verdict'], '需人工')
        self.assertEqual(c['basis_status'], '依据未核实')
        self.assertEqual(c['gap_reasons'], ['依据未核实'])

    def test_acute_emergency_limits_and_chronic_not_forced_to_seven_days(self):
        for diagnosis, days, emergency, expected in [('腹痛', 7, False, '合理'), ('腹痛', 8, False, '不合理'),
                ('腹痛', 3, True, '合理'), ('腹痛', 4, True, '不合理'), ('胃食管反流病', 28, False, '合理')]:
            with self.subTest(diagnosis=diagnosis, days=days):
                self.f.prescription['fields'].pop('department', None)
                self.duration(diagnosis, days, emergency)
                self.assertEqual(self.checks()['duration']['verdict'], expected)

    def test_pci_host_draft_has_current_list_and_cannot_be_overridden(self):
        self.policy.diagnosis('PCI术后')
        c = self.f.model['checks'][0]
        c.update(verdict='合理', conflict=True, basis=[])
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '不合理')
        self.assertEqual(checked['determination_source'], 'host_deterministic_rule')
        self.assertTrue(checked['model_host_conflict'])
        self.assertTrue(checked['basis'])
        self.policy.diagnosis('PCI术后；胃食管反流病')
        self.assertEqual(self.checks()['indication']['verdict'], '合理')  # optional conflict is an annotation
        self.assertNotIn('determination_source', self.checks()['indication'])

    def test_safely_repaired_structure_and_omitted_host_na(self):
        model = deepcopy(self.f.model)
        for c in model['checks']:
            c.update(extra='ignored', verdict='REASONABLE', assessability='CHECKED')
            c.pop('fact_refs')
            c['check_key'] = c['check_key'].upper()
        model['other'] = 'ignored'
        self.f.model = model
        r = self.result()
        self.assertEqual(r['verdict'], '合理')
        self.assertTrue(r['io_repairs'])
        self.f.model['checks'].pop()
        self.assertEqual(self.checks()['conditional_indication']['verdict'], '需人工')
        self.assertEqual(self.result()['verdict'], '需人工')
        # A clinical missing dimension cannot be invented; host NA can be filled.
        self.f.model['checks'] = [c for c in self.f.model['checks'] if c['check_key'] != 'DUPLICATE']
        self.assertEqual(self.checks()['duplicate']['assessability'], 'not_applicable')

    def test_ambiguous_duplicate_and_unusable_check_are_isolated(self):
        self.f.model['checks'].append(deepcopy(self.f.model['checks'][0]))
        self.f.model['checks'][-1]['verdict'] = '不合理'
        self.assertIn('model_manual_assessment', self.checks()['indication']['gap_reasons'])
        self.assertEqual(self.checks()['dose']['verdict'], '合理')
        self.f.model['checks'][3]['verdict'] = 'unknown-clinical-decision'
        self.assertEqual(self.checks()['dose']['verdict'], '需人工')

    def test_legacy_unchanged_and_import_explicitly_v3(self):
        self.f.model['checks'][0]['fact_refs'] = []
        self.assertEqual(self.f.run_contract(content_version='v2')['checks'][0]['verdict'], '需人工')
        self.assertEqual(self.result()['checks'][0]['verdict'], '合理')
        for version in ('v1', 'v2', 'v3'):
            self.assertEqual(definition_content_version(fixed_definition(['synthetic-guideline'], content_version=version)), version)
        self.assertNotEqual(fixed_definition(['synthetic-guideline'], content_version='v2'),
                            fixed_definition(['synthetic-guideline'], content_version='v3'))

    def test_term_coverage_and_non_indication_chronic_comorbidity(self):
        for diagnosis in ('GERD', '胃食管反流病', '反流性食管炎', '消化性溃疡', '胃溃疡',
                          '十二指肠溃疡', '慢性胃炎', 'Barrett', 'Hp 根除', '抗凝预防'):
            self.policy.diagnosis(diagnosis)
            self.assertEqual(clinical_policy_facts(self.f.prescription, 'v3')['duration_policy']['classification'], 'chronic')
        self.policy.diagnosis('高血压；糖尿病')
        self.assertEqual(clinical_policy_facts(self.f.prescription, 'v3')['duration_policy']['classification'], 'unknown')
        self.policy.diagnosis('可疑胃溃疡；腹痛')
        self.assertEqual(clinical_policy_facts(self.f.prescription, 'v3')['duration_policy']['classification'], 'acute')

    def test_executor_delivers_host_draft_and_repairs_native_output(self):
        self.duration()
        definition = fixed_definition(list(self.f.allowed), content_version='v3')
        nodes = definition['nodes'][2]['config']['body']['nodes']
        passage = dict(citation_id='[G1]', source_ref=self.f.delivery.source_ref,
            document_name=self.f.receipt.document_name, page_no=8, excerpt=self.f.delivery.text)
        ctx = SimpleNamespace(table_definition=definition, table_item={'item_key': self.f.prescription['item_key'],
            'frozen_input_json': json.dumps(self.f.prescription)}, table_guideline_refs=frozenset({self.f.delivery.source_ref}),
            table_guideline_passages=(passage,), registry=self.f.registry, parent_run_id='synthetic-run',
            manifest={'knowledge_scopes': {'guidelines': {'resolved_doc_ids': list(self.f.allowed)}}},
            llm_invoke=Mock(return_value=json.dumps({'checks': self.f.model['checks'], 'extra': 'ignored'})))
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue(json.dumps([passage], ensure_ascii=False),
            refs=ctx.table_guideline_refs)}}, iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription, content_version='v3'))})
        value = ex.exec_llm(ctx, nodes[2], resolver)
        prompt = ctx.llm_invoke.call_args.kwargs['user_message']
        self.assertIn('[宿主确定性结论草案]', prompt)
        self.assertIn('host_deterministic_rule', prompt)
        resolver.outputs['judge'] = value.outputs
        r = ex.exec_table_review_result(ctx, nodes[3], resolver).outputs['object'].value
        self.assertEqual(r['verdict'], '不合理')
        self.assertEqual(len(r['checks']), 13)

    def test_json_string_transport_repaired_and_unparseable_still_rejected(self):
        decoded = decode_table_review_result({'checks_json': json.dumps(self.f.model['checks']), 'extra': 123}, content_version='v3')
        self.assertEqual(len(decoded['checks']), 13)
        self.assertEqual(decode_table_review_result({'checks_json': '{broken'}, content_version='v3')['checks'], [])
        with self.assertRaises(TableReviewProtocolError):
            decode_table_review_result(None, content_version='v3')

    def test_long_claim_arrays_are_soft_and_identical_duplicates_repaired(self):
        c = self.f.model['checks'][0]
        c['basis'] *= 105
        c['fact_refs'] *= 105
        self.f.model['checks'].append(deepcopy(c))
        r = self.result()
        self.assertEqual(r['verdict'], '合理')
        self.assertIn('indication:identical_duplicate_removed', r['io_repairs'])
        self.assertEqual(len(r['checks']), 13)

    def test_model_cannot_supply_host_audit_markers(self):
        self.f.model['_io_repairs'] = ['pretend_host_verified']
        self.assertNotIn('pretend_host_verified', self.result()['io_repairs'])

    def test_uncertain_only_host_reason_does_not_invent_pci(self):
        self.policy.diagnosis('可疑胃溃疡')
        c = self.checks()['indication']
        self.assertEqual(c['verdict'], '不合理')
        self.assertNotIn('PCI术后', c['reason'])

    def test_article19_literal_find_uses_existing_run_acl_and_exact_scope(self):
        from contextlib import contextmanager
        from app.services import document_retrieval_gateway as gateway
        @contextmanager
        def connection():
            yield object()
        scope = SimpleNamespace(canonical_scopes=(SimpleNamespace(doc_id='synthetic-doc',
            active_parse_run_id='synthetic-parse', active_projection_id='synthetic-projection'),),
            authoritative_doc_title=lambda _: '合成处方管理办法')
        ctx = SimpleNamespace(conn_factory=connection, user_id='synthetic-user', parent_run_id='synthetic-run', registry=self.f.registry)
        text = '第十九条 处方一般不得超过七日用量；急诊处方一般不得超过三日用量。'
        with patch.object(gateway, 'resolve_retrieval_scope', return_value=scope) as resolve, patch.object(
                gateway, 'find_canonical_children_literal', return_value=[dict(kb_chunk_id='synthetic-clause', page_no=8, evidence_text=text)]) as find:
            hits = retrieve_article19(ctx, 'synthetic-doc')
        self.assertEqual(len(hits), 1)
        self.assertEqual(resolve.call_args.args[1].persisted_run_id, 'synthetic-run')
        self.assertEqual(resolve.call_args.args[1].actor_user_id, 'synthetic-user')
        self.assertEqual(find.call_args.kwargs['literal_keyword'], '第十九条')
        self.assertEqual(find.call_args.kwargs['exact_scope'].doc_id, 'synthetic-doc')
        self.assertEqual(self.f.registry.get(hits[0]['source_ref']).origin_run_id, 'synthetic-run')
        scope.canonical_scopes = ()
        with patch.object(gateway, 'resolve_retrieval_scope', return_value=scope), patch.object(gateway, 'find_canonical_children_literal') as find:
            self.assertEqual(retrieve_article19(ctx, 'synthetic-doc'), [])
            find.assert_not_called()

    def test_retrieval_missing_article19_appends_one_bound_passage_with_lineage(self):
        from contextlib import contextmanager
        from app.services import general_task_service
        from app.services.ppi_io_control import retrieve_article19
        self.duration()
        receipt = self.f.receipt
        definition = fixed_definition(list(self.f.allowed), content_version='v3')
        node = definition['nodes'][2]['config']['body']['nodes'][1]
        @contextmanager
        def connection():
            yield object()
        ctx = SimpleNamespace(parent_run_id='synthetic-run', parent_skill_id='synthetic-skill',
            user_id='synthetic-user', is_admin=False, run_purpose='production_review', registry=self.f.registry,
            conn_factory=connection, table_definition=definition,
            table_item={'item_key': self.f.prescription['item_key'], 'frozen_input_json': json.dumps(self.f.prescription)},
            table_cost={}, manifest={'knowledge_scopes': {'guidelines': {'resolved_doc_ids': list(self.f.allowed)}}})
        resolver = ex.ValueResolver({'query': {'text': ex.RuntimeValue('合成处方查询')}})
        empty_search = Mock(return_value=json.dumps({'results': []}))
        extra = [{'source_ref': receipt.source_ref, 'excerpt': self.f.delivery.text, 'doc_title': receipt.document_name, 'page_no': 8}]
        with patch.object(general_task_service, '_build_skill_runtime_tools', return_value=([], {'search_skill_kb': empty_search}, [])), patch(
                'app.services.ppi_io_control.retrieve_article19', return_value=extra) as fallback:
            value = ex.exec_knowledge_retrieval(ctx, node, resolver)
        fallback.assert_called_once()
        self.assertEqual(value.trace['article19_fallback'], 'delivered')
        self.assertEqual(value.outputs['hits'].element_refs, (frozenset({receipt.source_ref}),))
        self.assertEqual(len(ctx.table_guideline_passages), 1)
        self.assertIn(self.f.delivery.text, value.outputs['text'].value)
        # The same literal clause already returned by normal searches needs no extra find.
        present = Mock(return_value=json.dumps({'results': [{'source_ref': receipt.source_ref, 'content': self.f.delivery.text,
            'page_no': 8, 'doc_title': receipt.document_name}]}))
        with patch.object(general_task_service, '_build_skill_runtime_tools', return_value=([], {'search_skill_kb': present}, [])), patch(
                'app.services.ppi_io_control.retrieve_article19') as fallback:
            value = ex.exec_knowledge_retrieval(ctx, node, resolver)
        fallback.assert_not_called()
        self.assertEqual(value.trace['article19_fallback'], None)

    def test_explicit_assertions_only_and_dimension_isolation(self):
        for reason, gap in [('本处方合用氯吡格雷。', 'asserted_drug_absent_from_prescription'),
                            ('患者确诊胃溃疡。', 'asserted_diagnosis_absent_from_prescription'),
                            ('联用阿司匹林。', 'asserted_drug_absent_from_prescription')]:
            with self.subTest(reason=reason):
                self.f.model['checks'][0]['reason'] = reason
                c = self.checks()['indication']
                self.assertEqual(c['verdict'], '合理')
                self.assertFalse(c['gap_reasons'])
                self.assertIn(gap, c['model_fact_conflicts'])
                self.assertIn('附注提示（理由中提及处方未见的', c['reason'])
                self.assertEqual(self.checks()['dose']['verdict'], '合理')
        for reason in ('若合用氯吡格雷应核对。', '本处方未使用氯吡格雷。', '建议使用氯吡格雷。',
                       '指南建议胃溃疡患者使用PPI。', '本处方无胃溃疡。', '患者可疑胃溃疡。',
                       '氯吡格雷存在相互作用风险。', '本处方使用未收录药物。'):
            with self.subTest(reason=reason):
                self.f.model['checks'][0]['reason'] = reason
                self.assertFalse(self.checks()['indication']['gap_reasons'])
        self.policy.partner('Clopidogrel tablets')
        self.f.model['checks'][0]['reason'] = '本处方合用氯吡格雷。'
        self.assertFalse(self.checks()['indication']['gap_reasons'])
        self.policy.diagnosis('GERD')
        self.f.model['checks'][0]['reason'] = '患者诊断为胃食管反流病。'
        self.assertFalse(self.checks()['indication']['gap_reasons'])

    def test_optional_fields_never_downgrade_decision(self):
        c = self.f.model['checks'][0]
        c.update(reason=None, recommendation=17, gap_reason=[], conflict={'invalid': True},
                 assessability='NOT_APPLICABLE', fact_refs=[None, {}, {'ref_id': '[F999]', 'quote': '假的'}])
        self.f.model['item_key'] = 'wrong-model-id'
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '合理')
        self.assertFalse(checked['gap_reasons'])
        c['verdict'] = '不合理'
        self.assertEqual(self.checks()['indication']['verdict'], '不合理')
        c['basis'] = [{'source_ref': self.f.receipt.source_ref, 'quote': self.f.delivery.text, 'extra': 1}]
        self.assertEqual(self.checks()['indication']['verdict'], '不合理')

    def test_v3_prompt_and_native_schema_have_no_fact_binding_requirements(self):
        from app.services.table_review_result_contract import table_review_result_prompt, model_result_schema
        schema = model_result_schema(content_version='v3')
        self.assertNotIn('fact_refs', schema['properties']['checks']['items']['properties'])
        judgement = json.loads(clinical_item(self.f.prescription, content_version='v3')['judgement'])
        self.assertNotIn('cell_refs', judgement)
        self.assertNotIn('[F', json.dumps(judgement))
        self.assertIn('无需输出事实编号', table_review_result_prompt('v3'))
        self.duration()
        definition = fixed_definition(list(self.f.allowed), content_version='v3')
        nodes = definition['nodes'][2]['config']['body']['nodes']
        ctx = SimpleNamespace(table_definition=definition, table_item={'item_key': self.f.prescription['item_key'],
            'frozen_input_json': json.dumps(self.f.prescription)}, table_guideline_refs=frozenset(),
            table_guideline_passages=(), registry=self.f.registry, parent_run_id='synthetic-run',
            manifest={}, llm_invoke=Mock(return_value=json.dumps(self.f.model)))
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('[]')}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription, content_version='v3'))})
        ex.exec_llm(ctx, nodes[2], resolver)
        prompt = ctx.llm_invoke.call_args.kwargs['user_message']
        self.assertNotIn('fact_refs', prompt)
        self.assertNotIn('[F', prompt)
        self.assertNotIn('input_refs', prompt)

    def test_host_facts_all_dimensions_are_independent_of_model_selection(self):
        for c in self.f.model['checks']: c['fact_refs'] = []
        r = self.result()
        for c in r['checks']:
            self.assertEqual(c['host_facts'], r['host_facts'])
            self.assertEqual(len(c['host_facts']['medications']), len(self.f.prescription['medications']))
            self.assertIn('supply_days', c['host_facts']['medications'][0])
        self.assertFalse(any('binding' in g for c in r['checks'] for g in c['gap_reasons']))

    def test_citation_format_repaired_only_with_unique_current_delivery(self):
        c = self.f.model['checks'][0]
        c.update(verdict='不合理', basis=[{'document': 'model title', 'page': '2', 'quote': self.f.delivery.text}])
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '不合理')
        self.assertEqual(checked['basis'][0]['source_ref'], self.f.receipt.source_ref)
        self.assertEqual(checked['basis'][0]['page_no'], self.f.receipt.page_no)
        self.assertIn('basis_source_ref_repaired', checked['io_repairs'])
        self.assertEqual(self.checks(deliveries=())['indication']['verdict'], '需人工')

    def test_duplicate_optional_field_differences_are_not_clinical_conflicts(self):
        c = deepcopy(self.f.model['checks'][0])
        c.update(reason='同一判断的补充说明', fact_refs=[{'ref_id': 'bogus'}], assessability='missing')
        self.f.model['checks'].append(c)
        self.assertEqual(self.checks()['indication']['verdict'], '合理')

    def test_host_computed_fact_conflicts_are_corrected_and_recorded(self):
        self.duration('腹痛', 7)
        c = next(x for x in self.f.model['checks'] if x['check_key'] == 'duration')
        c.update(reason='本处方为慢性；供药天数为14天。')
        checked = self.checks()['duration']
        self.assertEqual(checked['verdict'], '合理')
        self.assertTrue(checked['model_host_conflict'])
        self.assertEqual(set(checked['model_policy_conflicts']),
                         {'model_supply_days_conflict', 'model_duration_classification_conflict'})
        self.assertNotIn('14天', checked['reason'])
        self.assertEqual(checked['host_facts']['medications'][0]['supply_days']['days'], '7')

    def test_diagnosis_aliases_use_existing_catalog_and_absent_second_diagnosis_is_not_hidden(self):
        self.policy.diagnosis('十二指肠球部溃疡')
        c = self.f.model['checks'][0]
        c['reason'] = '患者诊断为十二指肠溃疡。'
        self.assertEqual(self.checks()['indication']['verdict'], '合理')
        c['reason'] = '患者诊断为十二指肠溃疡和胃溃疡。'
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '合理')
        self.assertFalse(checked['gap_reasons'])
        self.assertIn('asserted_diagnosis_absent_from_prescription', checked['model_fact_conflicts'])

    def test_missing_or_invalid_check_container_uses_host_drafts_and_isolates_unassessed_dimensions(self):
        self.duration()
        for model in ({}, {'checks': None}, {'checks': 'unusable'}, {'checks_json': '{broken'}):
            with self.subTest(model=model):
                self.f.model = model
                r = self.result()
                self.assertEqual(len(r['checks']), 13)
                self.assertEqual(r['execution_status'], 'succeeded')
                checks = {c['check_key']: c for c in r['checks']}
                self.assertEqual(checks['duration']['verdict'], '不合理')
                self.assertEqual(checks['dose']['verdict'], '需人工')
                self.assertEqual(checks['diluent_admin']['verdict'], '合理')
