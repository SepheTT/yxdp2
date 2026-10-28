"""Generic fixes reproduced with synthetic inputs, pinned reviewers and MinerU data."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from app.services import evidence_floor_service as floor, user_table_review as table, skill_service as skills
from app.services import document_mineru_ir_service as mineru


class SummaryConsistency(unittest.TestCase):
    def test_positive_summary_cannot_hide_explicit_manual_or_downgraded_item(self):
        for item in ('2. 相互作用：需人工核实，资料未提及。', '2. 剂量：不合理，无依据。'):
            text = '总体结论：合理\n1. 结论：合理，原剂量80mg。\n' + item
            result = floor.audit_evidence_floor(text, records={'rows':[{'row':1,'fields':{'剂量':'80mg'}}]})
            self.assertEqual(result['output'], '【需人工】总体结论：合理\n1. 结论：合理，原剂量80mg。\n【需人工】' + item)
            self.assertNotIn('原因：', result['output'])
            self.assertEqual(result['findings'][0]['business_verdict'], '需人工')
            self.assertTrue(result['manual_review']['items'])
            self.assertEqual([i['reasons'] for i in result['manual_review']['items']],
                             [f['review_reasons'] for f in result['findings'] if f['gap_reasons']])
            self.assertTrue(result['needs_manual'])

    def test_supported_negative_and_positive_with_markdown(self):
        records = {'rows':[{'row':1,'fields':{'剂量':'80mg'}}]}
        for item, expected in (('不合理','不合理'),('合理','合理')):
            result = floor.audit_evidence_floor('**总体结论：合理**\n1. 结论：'+item+'，原剂量80mg。',records=records)
            self.assertIn('总体结论：'+expected,result['output'])
            self.assertFalse(result['needs_manual'])

    def test_original_reproduction_with_positive_conclusion_then_manual_prose(self):
        text = '总体结论：合理\n检查项1：每日剂量\n- 结论：合理\n- 理由：原剂量80mg。\n检查项2：相互作用\n- 结论：合理\n- 关于同用药：资料未提及，需人工核实。'
        result = floor.audit_evidence_floor(text, records={'rows':[{'row':1,'fields':{'剂量':'80mg'}}]})
        self.assertEqual(result['output'], '【需人工】总体结论：合理\n检查项1：每日剂量\n- 结论：合理\n- 理由：原剂量80mg。\n检查项2：相互作用\n【需人工】- 结论：合理\n【需人工】- 关于同用药：资料未提及，需人工核实。')
        self.assertNotIn('原因：', result['output'])
        self.assertEqual(result['findings'][0]['business_verdict'], '需人工')
        self.assertTrue(result['manual_review']['items'])
        self.assertEqual([i['reasons'] for i in result['manual_review']['items']],
                         [f['review_reasons'] for f in result['findings'] if f['gap_reasons']])

    def test_quote_and_negated_negative_do_not_become_item_verdict(self):
        records = {'rows':[{'row':1,'fields':{'剂量':'80mg'}}]}
        result = floor.audit_evidence_floor('总体结论：合理\n1. 结论：合理，原剂量80mg，未发现不合理。',records=records)
        self.assertFalse(result['needs_manual'])
        self.assertTrue(result['output'].startswith('总体结论：合理'))

    def test_positive_item_keeps_bullet_reason_and_record_basis_together(self):
        result = floor.audit_evidence_floor('总体结论：合理\n检查项1：剂量\n- 结论：合理\n- 理由：每日剂量在范围内。\n- 审核对象原文：原剂量80mg。',
            records={'rows':[{'row':1,'fields':{'剂量':'80mg'}}]})
        self.assertFalse(result['needs_manual'])
        self.assertTrue(result['output'].startswith('总体结论：合理'))

    def test_historical_child_floor_summary_does_not_override_manual_or_negative_items(self):
        base = dict(reason='原剂量80mg',require='record',basis=[],gap_reasons=[],review_reasons=[],rejected_citations=[])
        for verdict, expected in (('需人工','需人工'),('已核对依据','不合理')):
            f = dict(base,conclusion='2. 剂量：不合理',verdict=verdict)
            child = dict(run_id='child',status='success',evidence_floor=dict(schema_version='evidence_floor/v1',
                original_output='总体结论：合理',needs_manual=verdict=='需人工',findings=[
                    dict(base,conclusion='总体结论：合理',verdict='已核对依据',derived_from='item_judgements'),f]))
            value=table.extract_child_result({'item_key':'one','rows':[]},'总体结论：合理',child,table.DEFAULT_RESULT_FORMAT)
            self.assertEqual(value['verdict'],expected)

    def test_historical_floor_missing_manual_item_still_cannot_promote_object(self):
        child=dict(run_id='child',status='success',evidence_floor=dict(schema_version='evidence_floor/v1',
            original_output='总体结论：合理',needs_manual=False,findings=[dict(conclusion='总体结论：合理',
                reason='已交付资料',verdict='已核对依据',require='source_text',basis=[],gap_reasons=[],review_reasons=[],rejected_citations=[])]))
        result=table.extract_child_result({'item_key':'one','rows':[]},
            '总体结论：合理\n检查项2：资料未提及，需人工核实',child,table.DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'],'需人工')

    def test_structured_summary_derives_from_nested_findings_locally(self):
        records = {'rows':[{'row':1,'fields':{'剂量':'80mg'}}]}
        for judgement, expected in (('合理','合理'),('不合理','不合理'),('需人工','需人工')):
            safe, audit = floor.audit_structured_floor({'总体结论':'合理','findings':[
                {'item':'剂量','verdict':judgement,'reason':'原剂量80mg'}]},records=records)
            self.assertEqual(safe['总体结论'],expected)
            if expected != '合理': self.assertIn('平台按逐项结果',audit['findings'][-1]['reason'])


class PublishedReviewerBindings(unittest.TestCase):
    def graph(self):
        graph=table.definition('检查',reviewer={'skill_id':'reviewer','skill_version_id':'published','input_key':'input'})
        graph['frozen_dependencies']={'skills':{'judge':{'skill_id':'reviewer','skill_version_id':'published'}}}
        return graph

    def test_delegated_table_uses_exact_published_reviewer(self):
        with patch.object(skills,'fetch_one',return_value={'skill_id':'reviewer'}) as read:
            ids=skills._publish_reference_skill_ids(None,{'skill_id':'wrapper','execution_profile':'general_flexible'},
                {'runtime_mode':'workflow','compiled_dsl_json':json.dumps(self.graph())})
        self.assertEqual(ids,['reviewer'])
        self.assertEqual(read.call_args.args[2],('reviewer','published'))
        self.assertIn('is_published=1',read.call_args.args[1])

    def test_missing_unpublished_drift_or_local_reasoning_keeps_own_requirement(self):
        for change in ('missing','drift','llm'):
            graph=self.graph()
            if change=='drift': graph['frozen_dependencies']['skills']['judge']['skill_version_id']='other'
            if change=='llm': graph['nodes'].append({'id':'extra','type':'llm','config':{}})
            with patch.object(skills,'fetch_one',return_value=None if change=='missing' else {'skill_id':'reviewer'}):
                ids=skills._publish_reference_skill_ids(None,{'skill_id':'wrapper','execution_profile':'general_flexible'},
                    {'runtime_mode':'workflow','compiled_dsl_json':json.dumps(graph)})
            self.assertEqual(ids,['wrapper'])

    def test_publish_warns_for_missing_reviewer_binding_and_suppresses_with_bound_reviewer(self):
        from tests.unit.test_skill_editor_backend import TestPublishVersionGeneralFlexible
        version=dict(skill_version_id='v-1',validation_result='ok',runtime_mode='deep_agent',
            execution_protocol='tool_runtime_v1',tool_runtime_tools_json=json.dumps({'enabled_tools':['search_skill_kb']}))
        skill=dict(skill_id='skill-1',skill_code='wrapper',status='draft',archived_at=None,
            execution_profile='general_flexible',visibility_scope='private',owner_user_id='author-1',
            updated_by='author-1',publish_restricted=0,applicable_review_type='general',capability_type='general')
        for count in (0,2):
            with patch.object(skills,'_publish_reference_skill_ids',return_value=['reviewer']):
                warnings,*_=TestPublishVersionGeneralFlexible()._publish_with_rows(version_row=version,skill_row=skill,binding_count=count)
            self.assertEqual(any('被调用审核者尚未绑定' in w for w in warnings),count==0)
            self.assertFalse(any('该 Skill 尚未绑定' in w for w in warnings))


NOTICE='This label may not be the latest approved by FDA. For current labeling information, please visit https://www.fda.gov/drugsatfda'
HEADER='<tr><td>Co-administered drug</td><td colspan="2">Atorvastatin</td></tr><tr><td></td><td>Dose</td><td>Ratio</td></tr>'

def item(i, page, caption, row, bbox):
    return dict(item_id=i,page_idx=page,order_index=0,type='table',bbox=bbox,
        content=dict(caption=caption,html='<table>'+HEADER+'<tr><td>'+row+'</td><td>80 mg</td><td>1.18</td></tr></table>'))


class TableCaption(unittest.TestCase):
    def parse(self, items, pages=()):
        return mineru.normalize_mineru_structured_content(manifest={'source_file_sha256':'synthetic'},
            structured_content=dict(schema_version='mineru_structured_content/v1',tables=items,pages=list(pages)))

    def test_running_caption_removed_and_continuation_recovers_header_and_real_title(self):
        first=item('one',11,['Table 5: Effect of Co-administered Drugs on Atorvastatin'],'Drug A',[150,667,870,938])
        second=item('two',12,[NOTICE],'Amlodipine',[150,42,870,419])
        other=item('three',12,['Table 6: Different table'],'Other',[150,709,870,912])
        other['order_index'] = 1
        tables,cells=self.parse([first,second,other])
        self.assertEqual(len(tables),2)
        self.assertEqual(tables[0]['page_numbers'],[12,13])
        self.assertEqual(tables[0]['caption'],first['content']['caption'])
        self.assertTrue(any(c['text']=='Amlodipine' and c['header_path_json'] for c in cells))
        self.assertNotIn(NOTICE,str(tables))

    def test_continuation_requires_matching_headers_and_page_edge(self):
        first=item('one',0,['Table 1: Interactions'],'Drug A',[150,667,870,938])
        for change in ('header','edge','page'):
            second=item('two',1,[NOTICE],'Drug B',[150,42,870,419])
            if change=='header': second['content']['html']=second['content']['html'].replace('Ratio','Other')
            if change=='edge': second['bbox'][1]=200
            if change=='page': second['page_idx']=3
            tables,_=self.parse([first,second]);self.assertEqual(len(tables),2);self.assertEqual(tables[1]['caption'],[])

    def test_repeated_margin_text_is_filtered_and_adjacent_caption_wins(self):
        title='Repeated publisher notice'
        pages=[dict(page_idx=i,items=[dict(type='title',bbox=[10,5,900,30],content={'text':title})]) for i in (0,1)]
        pages[1]['items'].append(dict(type='title',bbox=[100,100,900,120],content={'text':'Table 2: Drug interactions'}))
        tables,_=self.parse([item('one',1,[title],'Drug',[100,130,900,400])],pages)
        self.assertEqual(tables[0]['caption'],['Table 2: Drug interactions'])

    def test_real_unique_caption_preserved_and_unknown_caption_not_invented(self):
        tables,_=self.parse([item('one',0,['Unique clinical title'],'Drug',[100,100,900,400])])
        self.assertEqual(tables[0]['caption'],['Unique clinical title'])
        tables,_=self.parse([item('one',0,[NOTICE],'Drug',[100,100,900,400])])
        self.assertEqual(tables[0]['caption'],[])
