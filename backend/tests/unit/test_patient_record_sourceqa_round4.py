"""Uncertain medication retention, question classes and frozen revision syntax."""
from tests.support import test_env  # noqa: F401
import copy
import json
import time
import unittest
from unittest.mock import patch
from app.services import patient_record_sourceqa_facts as facts
from app.services import patient_record_medication_tool as tool
from app.services.source_qa_service import generation_messages
from app.services.source_qa_contract import parse_answer, CITATION_FORMAT_POLICY
from tests.unit.test_patient_record_medication_tool import fixture as medication_fixture
from tests.unit.test_patient_record_sourceqa_review_batches import fixture, supported


class ClassDelivery(unittest.TestCase):
    def test_uncertain_order_survives_default_navigation_without_promotion(self):
        raw = medication_fixture()
        target = copy.deepcopy(raw['items'][0])
        target.update(item_id='uncertain', source_role='order', name='注射用头孢哌酮钠舒巴坦钠',
                      name_raw='注射用头孢哌酮钠舒巴坦钠', classification='undetermined',
                      classification_reason='his_fields_need_review', issues=['FIELD_MISSING:execution_date'])
        raw['unresolved_items'].append(target); raw['partitions'].setdefault('order', []).append('uncertain')
        self.assertFalse(any(i['name'] == target['name'] for i in tool.slim_list(raw, tool.MedicationInput())['items']))
        rows = tool.slim_list(facts.medication_view(raw, '用了哪些抗菌药？'), tool.MedicationInput())['items']
        kept = next(i for i in rows if i['name'] == target['name'])
        self.assertEqual(kept['classification'], 'undetermined')
        self.assertEqual(kept['issues'], ['FIELD_MISSING:execution_date'])
        self.assertEqual(raw['unresolved_items'][-1]['classification'], 'undetermined')
        self.assertFalse(any(i['source_role'] == 'billing' for i in rows))

    def packet(self, names, complete=True):
        sources={f'S{i}':dict(chunk_id=f'u{i}',candidate_id=f'u{i}',doc_id='d',doc_title='合成资料',
                     text=f'{name} 合成医嘱',source_type='paragraph', page_no=i, paragraph_id=f'p{i}',parse_run_id='p',projection_id='pr') for i,name in enumerate(names,1)}
        sources['S1']['_record_fact_packet']=dict(facts=[dict(name=name,entry_id=f'e{i}',
            fact_id=f'f{i}',dimension='record.medications',source_chunks=[f'u{i}']) for i,name in enumerate(names,1)],
            calculations=[],medication_coverage=dict(complete=complete,delivered_count=len(names)))
        return sources

    def test_long_list_target_classes_first_with_drug_citations_and_coverage_instruction(self):
        for category,name in [('抗菌药','阿莫西林'),('抗凝药','华法林'),('激素','地塞米松'),('PPI','奥美拉唑')]:
            with self.subTest(category=category):
                sources=self.packet(['阿托伐他汀']*100+[name])
                frozen=dict(version='source-qa/v2',question=f'用了哪些{category}？',history=[],patient_record_context={'version_id':'v'})
                messages,_=generation_messages(frozen,sources,[],None,False)
                payload=json.loads(messages[1]['content'])['record_materials'];row=payload['facts'][0]
                self.assertEqual(row['name'],name)
                self.assertEqual(row['citations'],['S101'])
                self.assertEqual(row['scope_screen']['status'],'in_scope')
                self.assertTrue(row['scope_screen']['class_sources'])
                self.assertEqual(len(payload['facts']),101)
                self.assertIn('先覆盖',payload['notice']);self.assertIn('逐条判断',payload['notice'])

    def test_unclassified_compound_and_unknown_category_keep_complete_list(self):
        sources=self.packet(['注射用头孢哌酮钠舒巴坦钠','合成未知药'])
        for q in ('用了哪些抗菌药？','仅检查未收录类药物'):
            payload=facts.model_materials(sources,question=q)
            self.assertEqual(len(payload['facts']),2)
            self.assertTrue(all(r['scope_screen']['status']=='undetermined' for r in payload['facts']))
            self.assertIn('引用对应药名事实',payload['notice'])
            self.assertIn('逐条引用药名事实并排除所有条目',payload['notice'])

    def test_negative_precondition_is_false_for_partial_legacy_missing_or_scoped_list(self):
        sources=self.packet(['阿莫西林','奥美拉唑'])
        self.assertTrue(facts.model_materials(sources)['medication_coverage']['complete'])
        for kind in ('partial','legacy','missing','scoped'):
            s=copy.deepcopy(sources);kwargs={}
            if kind=='partial':s['S1']['_record_fact_packet']['medication_coverage']['complete']=False
            elif kind=='legacy':s['S1']['_record_fact_packet'].pop('medication_coverage')
            elif kind=='missing':s.pop('S2')
            else:kwargs['citation_refs']={'S1'}
            payload=facts.model_materials(s,**kwargs)
            self.assertFalse(payload['medication_coverage']['complete'])
            self.assertIn('只有medication_coverage.complete=true',payload['notice'])


    def test_compaction_keeps_all_values_citations_and_missing_reasons(self):
        sources=self.packet(['阿莫西林','合成未知药'])
        packet=sources['S1']['_record_fact_packet']
        packet['facts'][0].update(name_raw='阿莫西林',route='口服',route_raw='po',frequency='每日两次',frequency_raw='bid')
        computed=dict(status='computed',entry_id='e1',fact_id='calc1',source_chunks=['u1'],
            start='2026-10-01 09:00',stop='2026-10-03 08:30',display='47.5 小时（跨 2 个日期）',
            time_basis='医嘱时间，不证明连续给药',algorithm_version='record_arithmetic/v1')
        packet['calculations']=[computed,dict(status='missing',entry_id='e2',fact_id='calc2',source_chunks=['u2'],
            missing=['缺停止时间或可定位原文'],text='重复说明',time_basis='重复说明')]
        original=copy.deepcopy(sources)
        payload=facts.model_materials(sources,question='用了哪些抗菌药？')
        self.assertEqual(sources,original)
        self.assertEqual({r['entry_id'] for r in payload['facts']},{'e1','e2'})
        row=next(r for r in payload['facts'] if r['entry_id']=='e1')
        self.assertEqual(row['route_raw'],'po');self.assertEqual(row['frequency_raw'],'bid')
        for k,v in computed.items():
            if k!='source_chunks':self.assertEqual(payload['platform_calculations'][0][k],v)
        self.assertEqual(payload['platform_calculations'][0]['citations'],['S1'])
        self.assertEqual(payload['platform_calculations'][1]['missing'],['缺停止时间或可定位原文'])
        self.assertEqual(payload['platform_calculations'][1]['citations'],['S2'])

    def test_budget_retains_class_target_and_uncertain_candidate_first(self):
        raw=medication_fixture()
        raw['items']=[dict(raw['items'][0],name='阿托伐他汀',item_id=str(i)) for i in range(100)]
        raw['unresolved_items']=[dict(raw['items'][0],name='合成未知药',classification='undetermined',source_role='order')]
        raw['items'].append(dict(raw['items'][0],name='华法林',item_id='target'))
        view=facts.medication_view(raw,'用了哪些抗凝药？')
        self.assertEqual(view['items'][0]['name'],'华法林')
        self.assertEqual(view['items'][1]['name'],'合成未知药')
        self.assertEqual(len(view['items']),102)


class RevisionSyntax(unittest.IsolatedAsyncioTestCase):
    async def check_revision(self,body,policy=True):
        e,answer,sources=fixture(count=1)
        if policy:e.frozen['citation_format_policy']=CITATION_FORMAT_POLICY
        calls=[]
        async def call(role,task,messages,deadline):
            calls.append(role)
            if role=='revision':
                self.assertIn('[S1][S2]',messages[0]['content'])
                self.assertIn('禁止[S1,S2]',messages[0]['content'])
                return dict(kind='answer',body=body,completeness='answered')
            p=json.loads(messages[1]['content']);result=supported(p)
            if role=='semantic_review':
                result.update(support_assessment='partial',answer_support='partial',task_completeness='partial')
                result['segment_reviews'][0]['verdict']='unsupported'
                result['issues']=[dict(segment_id='segment-1',reason='合成需修订',missing_evidence='合成缺口')]
            return result
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+20)
        return e,result,calls

    async def test_canonical_revision_reaches_recheck(self):
        e,result,calls=await self.check_revision('合成修订[S1][S2]')
        self.assertEqual(e.receipt['semantic_review'],'revised')
        self.assertEqual(e.receipt['revision_citation']['syntax_gate'],'passed')
        self.assertEqual(result['body'],'合成修订[S1][S2]')
        self.assertIn('semantic_recheck',calls)

    async def test_frozen_existing_range_and_page_contract_matches_generation(self):
        for body in ('合成修订[S1-S2]','合成修订[S1,P1]'):
            e,result,calls=await self.check_revision(body)
            self.assertEqual(e.receipt['semantic_review'],'revised')
            self.assertNotIn('-',result['body']);self.assertNotIn(',P',result['body'])

    async def test_grouped_unknown_mismatched_page_and_unfrozen_range_still_rejected(self):
        for body,policy in [('合成[S1,S2]',True),('合成[S999]',True),('合成[S1,P2]',True),('合成[S1-S2]',False)]:
            e,result,calls=await self.check_revision(body,policy)
            self.assertEqual(e.receipt['semantic_review'],'revision_failed')
            self.assertEqual(e.receipt['revision_citation']['syntax_gate'],'rejected')
            self.assertNotIn('semantic_recheck',calls)
            self.assertNotEqual(result['body'],body)

    async def test_v2_frozen_revision_splits_listed_citations(self):
        from app.services.source_qa_contract import CITATION_FORMAT_POLICY_V2
        e,answer,sources=fixture(count=1)
        e.frozen['citation_format_policy']=CITATION_FORMAT_POLICY_V2
        async def call(role,task,messages,deadline):
            if role=='revision':
                return dict(kind='answer',body='合成修订[S1, S2]',completeness='answered')
            p=json.loads(messages[1]['content']);result=supported(p)
            if role=='semantic_review':
                result.update(support_assessment='partial',answer_support='partial',task_completeness='partial')
                result['segment_reviews'][0]['verdict']='unsupported'
                result['issues']=[dict(segment_id='segment-1',reason='合成需修订',missing_evidence='合成缺口')]
            return result
        with patch.object(e,'call',side_effect=call):
            result=await e.finalize(answer,sources,time.monotonic()+20)
        self.assertEqual(e.receipt['revision_citation']['syntax_gate'],'passed')
        self.assertEqual(result['body'],'合成修订[S1][S2]')

    def test_strict_parser_gate_has_not_changed(self):
        with self.assertRaisesRegex(ValueError,'citation_syntax_invalid'):
            parse_answer(json.dumps(dict(kind='answer',body='合成[S1,S2]',completeness='answered')),
                         {'S1':{},'S2':{}},transport_complete=True,normalize_citation_ranges=True)
