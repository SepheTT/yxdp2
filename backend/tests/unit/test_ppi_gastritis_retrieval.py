"""Gastritis retrieval and institution policy: synthetic, no model calls."""
from contextlib import contextmanager
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.unit import test_ppi_clinical_policy as fixtures
from app.services.ppi_review_content import clinical_policy_facts, load_content
from app.services.ppi_review_workflow import (retrieval_query_groups, fixed_definition,
    definition_content_version, clinical_item, select_policy_retrieval_hits)
from app.services.ppi_io_control import required_policy_evidence, policy_evidence_delivered
from app.services import general_workflow_v2_executors as ex


CLAUSE = ('表题：表 16 PPIs 在部分临床应用中的审方推荐意见\n'
          '表格行：序号: 1；临床应用: 用于慢性胃炎或功能性消化不良；推荐意见: '
          '用药指征:慢性胃炎或功能性消化不良患者只有在下列情况下可口服PPIs治疗——'
          '(1)以胃黏膜糜烂和/或以上腹痛、反酸、烧灼感等为主要症状的慢性胃炎患者;'
          '(2)以上腹痛、灼烧感为主要症状的功能性消化不良患者。')
DOC = 'b3b9e47d-d713-479c-8ad5-545ccd80c28a'


class GastritisRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.policy = fixtures.ClinicalPolicyTests()
        self.policy.setUp()
        self.addCleanup(self.policy.doCleanups)
        self.f = self.policy.f
        self.policy.diagnosis('慢性胃炎')
        self.policy.evidence(CLAUSE, DOC, 8)
        self.f.prescription['fields']['age'] = '40岁'

    def facts(self):
        return clinical_policy_facts(self.f.prescription, 'v6')

    def checks(self, **kwargs):
        return {c['check_key']:c for c in self.f.run_contract(content_version='v6', **kwargs)['checks']}

    def test_consistent_host_positive_with_clause_for_manual_negative_and_missing_model(self):
        for verdict in ('合理','需人工','不合理'):
            self.policy.indication()['verdict'] = verdict
            c = self.checks()['indication']
            self.assertEqual(c['verdict'],'合理')
            self.assertIn('按机构口径视为满足',c['reason'])
            self.assertEqual(c['basis'][0]['document_id'],DOC)
            self.assertIn(CLAUSE,c['reason'])
        self.f.model['checks'] = [c for c in self.f.model['checks'] if c['check_key'] != 'indication']
        self.assertEqual(self.checks()['indication']['verdict'],'合理')

    def test_missing_or_other_item_delivery_cannot_become_policy_evidence(self):
        self.assertEqual(self.checks(deliveries=())['indication']['verdict'],'需人工')
        self.policy.evidence(CLAUSE,'wrong-document',8)
        self.assertEqual(self.checks()['indication']['verdict'],'需人工')

    def test_nonatrophic_unspecified_uncertain_negated_and_acute(self):
        for diagnosis in ('慢性非萎缩性胃炎','胃炎'):
            self.policy.diagnosis(diagnosis)
            self.assertEqual(self.checks()['indication']['verdict'],'合理')
            self.assertEqual(self.facts()['duration_policy']['classification'],'chronic')
        self.assertIn('未注明急慢性',self.checks()['indication']['reason'])
        for diagnosis in ('慢性胃炎？','疑似慢性胃炎','否认慢性胃炎','急性胃炎','功能性消化不良'):
            self.policy.diagnosis(diagnosis)
            self.assertIsNone(self.facts()['gastritis']['required_verdict'])
            self.assertTrue(self.facts()['gastritis']['delivery_required'])
        self.policy.diagnosis('急性胃炎')
        self.assertEqual(self.facts()['duration_policy']['classification'],'acute')
        self.policy.diagnosis('慢性胃炎；胃溃疡？')
        self.assertEqual(self.checks()['indication']['verdict'],'合理')

    def test_atrophic_only_manual_other_indication_and_prevention_stay_open(self):
        self.policy.diagnosis('慢性萎缩性胃炎；高血压')
        self.assertEqual(self.checks()['indication']['verdict'],'需人工')
        self.policy.diagnosis('慢性萎缩性胃炎；胃溃疡')
        self.assertIsNone(self.facts()['gastritis']['required_verdict'])
        self.policy.diagnosis('慢性萎缩性胃炎')
        self.policy.partner('阿司匹林肠溶片')
        self.assertIsNone(self.facts()['gastritis']['required_verdict'])

    def test_pediatric_requires_endoscopy_and_unknown_age_is_not_adult(self):
        self.f.prescription['fields']['age']='8岁'
        self.assertEqual(self.checks()['indication']['verdict'],'需人工')
        ids={e['id'] for e in required_policy_evidence(self.facts(),load_content('v6'))}
        self.assertTrue({'gastritis_child_table16','gastritis_child_endoscopy'} <= ids)
        self.f.prescription['fields']['age']='未知'
        self.assertEqual(self.checks()['indication']['verdict'],'需人工')

    def test_short_queries_separate_diagnoses_and_partner_names(self):
        self.policy.diagnosis('慢性胃炎；高血压；胃溃疡？')
        groups=retrieval_query_groups(self.f.prescription,'旧的稀释查询',content_version='v6')
        queries=[q for q,_ in groups]
        self.assertIn('慢性胃炎 用药指征',queries)
        self.assertIn('慢性胃炎 PPI',queries)
        self.assertIn('高血压 PPI',queries)
        self.assertNotIn('旧的稀释查询',queries)
        for q in queries:
            self.assertNotIn('诊断 治疗 共识',q)
            self.assertNotIn('适应证 用法用量 疗程',q)
            self.assertNotIn('胃溃疡？',q)
            if '慢性胃炎' in q:
                self.assertNotIn(self.f.prescription['medications'][1]['fields']['raw_name'],q)

    def test_required_drug_rows_course_and_page_navigation_is_not_a_gate(self):
        entries=required_policy_evidence(self.facts(),load_content('v6'))
        self.assertIn('gastritis_course',{e['id'] for e in entries})
        self.assertTrue(any(e['id'].startswith('gastritis_dose_') for e in entries))
        entry=next(e for e in entries if e['id']=='gastritis_indication')
        self.assertTrue(policy_evidence_delivered([dict(document_id=DOC,page_no=8,excerpt=CLAUSE)],entry))
        # A later authorized parse may move the same canonical clause to a new
        # page; its actual receipt page is authoritative, not old navigation.
        self.assertTrue(policy_evidence_delivered([dict(document_id=DOC,page_no=9,excerpt=CLAUSE)],entry))

    def test_bibliography_and_abstract_deprioritized_without_dropping_clinical_lists(self):
        clinical=dict(content='[1] 慢性胃炎用药条件：有糜烂时可治疗。',source_ref='clinical')
        bibliography=dict(content='[6] 中国慢性胃炎共识[J]. 中华消化杂志 2017.',source_ref='bib')
        abstract=dict(content='Abstract: Proton pump inhibitors.',source_ref='abstract')
        selected=select_policy_retrieval_hits([dict(results=[bibliography,abstract,clinical])],[('慢性胃炎 PPI',1)],registry=self.f.registry,content_version='v6')
        self.assertEqual(selected[0],[clinical])

    def test_v6_dispatch_compact_prompt_and_legacy_versions(self):
        for v in ('v1','v2','v3','v4','v5','v6'):
            self.assertEqual(definition_content_version(fixed_definition([DOC],content_version=v)),v)
        definition=fixed_definition([DOC],content_version='v6')
        node=definition['nodes'][2]['config']['body']['nodes'][2]
        self.assertLessEqual(len(node['config']['prompt_template']),8000)
        self.assertNotIn('literal_keyword',node['config']['prompt_template'])
        ctx=SimpleNamespace(table_definition=definition,table_item={'item_key':self.f.prescription['item_key'],'frozen_input_json':json.dumps(self.f.prescription)},table_guideline_refs=frozenset(),table_guideline_passages=(),registry=self.f.registry,parent_run_id='synthetic-run',manifest={},llm_invoke=Mock(return_value=json.dumps(self.f.model)))
        resolver=ex.ValueResolver({'guidelines':{'text':ex.RuntimeValue('[]')}},iteration_vars={'item':ex.RuntimeValue(clinical_item(self.f.prescription,content_version='v6'))})
        ex.exec_llm(ctx,node,resolver)
        self.assertIn('按机构口径视为满足',ctx.llm_invoke.call_args.kwargs['user_message'])
        self.assertIn('无需输出事实编号',ctx.llm_invoke.call_args.kwargs['user_message'])

    def literal_supplement(self, search_error=False):
        from app.services import general_task_service
        definition=fixed_definition([DOC],content_version='v6')
        nodes=definition['nodes'][2]['config']['body']['nodes']
        @contextmanager
        def connection(): yield object()
        ctx=SimpleNamespace(parent_run_id='synthetic-run',parent_skill_id='synthetic-skill',user_id='synthetic-user',is_admin=False,run_purpose='production_review',registry=self.f.registry,conn_factory=connection,table_definition=definition,table_item={'item_key':self.f.prescription['item_key'],'frozen_input_json':json.dumps(self.f.prescription)},table_cost={},manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':[DOC]}}})
        hit=dict(source_ref=self.f.receipt.source_ref,excerpt=CLAUSE,page_no=8,doc_title='合成指南')
        resolver=ex.ValueResolver({'query':{'text':ex.RuntimeValue('旧查询')}})
        search=Mock(side_effect=RuntimeError('synthetic-retrieval-unavailable')) if search_error else Mock(return_value=json.dumps({'results':[]}))
        with patch.object(general_task_service,'_build_skill_runtime_tools',return_value=([],{'search_skill_kb':search},[])), patch('app.services.ppi_io_control.retrieve_policy_evidence',side_effect=lambda ctx,e:[hit] if e['id']=='gastritis_indication' else []):
            retrieved=ex.exec_knowledge_retrieval(ctx,nodes[1],resolver)
        self.assertEqual(retrieved.trace['policy_evidence_fallback']['gastritis_indication'],'retrieved')
        ctx.llm_invoke=Mock(return_value=json.dumps(self.f.model))
        resolver.outputs['guidelines']=retrieved.outputs
        resolver.iteration_vars={'item':ex.RuntimeValue(clinical_item(self.f.prescription,content_version='v6'))}
        judged=ex.exec_llm(ctx,nodes[2],resolver)
        self.assertEqual(len(ctx.table_deliveries),1)
        resolver.outputs['judge']=judged.outputs
        result=ex.exec_table_review_result(ctx,nodes[3],resolver).outputs['object'].value
        indication=next(c for c in result['checks'] if c['check_key']=='indication')
        self.assertEqual(indication['verdict'],'合理')
        self.assertEqual(indication['basis'][0]['document_id'],DOC)

    def test_literal_supplement_is_rendered_bound_and_used_by_result(self):
        self.literal_supplement()

    def test_search_service_failure_does_not_prevent_literal_delivery(self):
        self.literal_supplement(search_error=True)

    def test_diagnosis_groups_are_not_cut_off_at_twelve_deliveries(self):
        from app.services import general_task_service
        self.policy.diagnosis('高血压')
        definition=fixed_definition([DOC],content_version='v6')
        node=definition['nodes'][2]['config']['body']['nodes'][1]
        @contextmanager
        def connection(): yield object()
        ctx=SimpleNamespace(parent_run_id='synthetic-run',parent_skill_id='synthetic-skill',user_id='synthetic-user',is_admin=False,run_purpose='production_review',registry=self.f.registry,conn_factory=connection,table_definition=definition,table_item={'item_key':self.f.prescription['item_key'],'frozen_input_json':json.dumps(self.f.prescription)},table_cost={},manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':[DOC]}}})
        payloads=[]
        for i in range(15):
            text='合成临床条款'+str(i)
            receipt=self.f.registry.mint(document_id=DOC,document_name='合成指南',usage='formal_evidence',runtime_owner='workflow',chunk_id='synthetic-'+str(i),page_no=8,parse_run_id='synthetic-parse',projection_id='synthetic-projection',excerpt=text,origin_run_id='synthetic-run')
            payloads.append(json.dumps({'results':[dict(source_ref=receipt.source_ref,content=text,page_no=8,doc_title='合成指南')]}))
        resolver=ex.ValueResolver({'query':{'text':ex.RuntimeValue('旧查询')}})
        with patch.object(general_task_service,'_build_skill_runtime_tools',return_value=([],{'search_skill_kb':Mock(side_effect=payloads)},[])), patch('app.services.ppi_review_workflow.retrieval_query_groups',return_value=[('合成查询'+str(i),1) for i in range(15)]):
            ex.exec_knowledge_retrieval(ctx,node,resolver)
        self.assertEqual(len(ctx.table_guideline_passages),15)
        self.assertIn('合成临床条款14',ctx.table_guideline_passages[-1]['excerpt'])


if __name__=='__main__': unittest.main()
