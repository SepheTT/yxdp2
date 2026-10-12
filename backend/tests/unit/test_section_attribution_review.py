"""Named section attribution is separate from semantic support and read coverage."""
import copy
import unittest
from app.services import document_section_attribution_service as section


class SectionAttributionTests(unittest.TestCase):
    def setUp(self):
        self.target = {'document_id':'doc','parse_run_id':'parse','projection_id':'proj',
            'document_title':'说明书.pdf','section_label':'老年用药','section_node_id':'n1',
            'inventory_complete':True,'members':[
                {'chunk_id':'h','source_unit_id':'sh','content_hash':'hh','path':['老年用药'],'heading_only':True},
                {'chunk_id':'b','source_unit_id':'sb','content_hash':'hb','path':['老年用药'],'heading_only':False}]}
    def unit(self, cid='b', path=None):
        return {'candidate_id':'u-'+cid,'doc_id':'doc','parse_run_id':'parse','projection_id':'proj',
            'chunk_id':cid,'source_unit_id':'s'+cid,'evidence_text_hash':'h'+cid,
            'source_identity':{'section_path_json':path if path is not None else ['老年用药']}}
    def test_l04_reference_body_is_only_positive_member(self):
        self.assertEqual('in_section',section.classify_unit(self.target,self.unit()))
    def test_l04_elderly_pharmacokinetics_is_other_section(self):
        self.assertEqual('outside_section',section.classify_unit(self.target,self.unit('x',['老年患者'])))
    def test_l04_heading_cannot_support_body(self):
        self.assertEqual('heading_only',section.classify_unit(self.target,self.unit('h')))
    def test_missing_path_is_undetermined(self):
        self.assertEqual('undetermined',section.classify_unit(self.target,self.unit(path=[])))
    def test_identity_drift_is_undetermined(self):
        unit=self.unit();unit['projection_id']='other'
        self.assertEqual('undetermined',section.classify_unit(self.target,unit))
    def test_composite_same_path_but_not_exact_member_is_undetermined(self):
        self.assertEqual('undetermined',section.classify_unit(self.target,self.unit('x')))
    def test_l03_two_items_must_both_be_read(self):
        target=copy.deepcopy(self.target)
        target['members'].append({'chunk_id':'c','source_unit_id':'sc','content_hash':'hc','path':['老年用药'],'heading_only':False})
        self.assertFalse(section.coverage(target,[self.unit()])['complete'])
        self.assertTrue(section.coverage(target,[self.unit(),self.unit('c')])['complete'])
    def test_missing_ir_inventory_never_complete(self):
        self.target['inventory_complete']=False
        self.assertFalse(section.coverage(self.target,[self.unit()])['complete'])
    def test_unnamed_section_no_requirement(self):
        self.assertEqual([],section.requested_sections('说明书说老年患者半衰期多少',[]))
    def test_multiple_parts_bind_each_document(self):
        docs=[{'source_document_id':'a','document_title':'A.pdf'},{'source_document_id':'b','document_title':'B.pdf'}]
        got=section.requested_sections('《A.pdf》的【禁忌】章节；《B.pdf》的【老年用药】章节',docs)
        self.assertEqual([('a','禁忌'),('b','老年用药')],[(d['source_document_id'],s) for d,s in got])
    def test_ambiguous_document_not_bound(self):
        docs=[{'source_document_id':str(i),'document_title':'A.pdf'} for i in range(2)]
        self.assertEqual([],section.requested_sections('《A.pdf》的【禁忌】章节',docs))


class SectionReviewPublicationTests(unittest.TestCase):
    def make(self, *, texts=None, paths=None, cited=None, missing=False, version='v22'):
        from app.services import document_source_limited_explanation_service as review
        from backend.tests.unit.test_document_source_quote_publication_service import _base_context, _candidate
        from app.services.document_source_quote_publication_service import bind_controlled_excerpt_publication
        texts=texts or ['见【用法用量】项。']
        paths=paths or [['老年用药'] for _ in texts]
        units=[_candidate('u'+str(i),text=t) for i,t in enumerate(texts)]
        for u,p in zip(units,paths):u['source_identity']['section_path_json']=p
        doc=_base_context();doc['document_title']='说明书.pdf'
        target={'document_id':doc['source_document_id'],'parse_run_id':doc['parse_run_id'],'projection_id':doc['retrieval_projection_id'],
            'section_label':'老年用药','section_node_id':'n1','inventory_complete':True,
            'members':[{'chunk_id':u['chunk_id'],'source_unit_id':u['source_unit_id'],'content_hash':u['evidence_text_hash'],
                'path':['老年用药'],'heading_only':u['text']=='【老年用药】'} for u in units if u['source_identity']['section_path_json']==['老年用药']]}
        if missing:target['members'].append({'chunk_id':'unread','source_unit_id':'unread','content_hash':'unread','path':['老年用药'],'heading_only':False})
        ctx=bind_controlled_excerpt_publication({**doc,section.KEY:[target]})
        question='《说明书.pdf》的【老年用药】章节写了什么？'
        segments=cited or [{'text':t,'evidence_refs':[u['candidate_id']]} for t,u in zip(texts,units)]
        candidate=review.build_explanation_candidate(question=question,segments=segments,read_units=units)
        issued=review.build_isolated_review_context(context=ctx,question=question,candidate=candidate,read_units=units,
            revision_index=0,include_read_workset=True,tool_contract_version='default-agent-controlled-excerpt-tool/'+version)
        action={'candidate_hash':issued['candidate_hash'],'evidence_hash':issued['evidence_hash'],'support_assessment':'complete',
            'task_completeness':'complete','answer_support':'direct','applicability_boundary':'within_source_scope',
            'segment_reviews':[{'segment_id':s['segment_id'],'verdict':'supported','evidence_refs':s['evidence_unit_refs']} for s in candidate['segments']]}
        return review,ctx,units,candidate,issued,action
    def publish(self, values):
        review,ctx,units,candidate,issued,action=values
        selected=[u for u in units if u['candidate_id'] in candidate['cited_unit_refs']]
        result=review.build_limited_explanation_result(context=ctx,candidate=candidate,review=action,selected_candidates=selected,
            candidate_count=len(units),reading_trace={},review_context=issued)
        review.validate_limited_explanation_publication(result['publication'],context=ctx)
        return result['publication']
    def test_complete_reference_body_passes_real_review_publication_validator(self):
        p=self.publish(self.make())
        self.assertIn('见【用法用量】项。',p['body_markdown'])
        self.assertNotIn('只交付了部分',p['body_markdown'])
    def test_mixed_answer_omits_other_chapter_keeps_correct_segment(self):
        values=self.make(texts=['见【用法用量】项。','半衰期延长40%'],paths=[['老年用药'],['老年患者']])
        p=self.publish(values)
        self.assertIn('见【用法用量】项。',p['body_markdown'])
        self.assertNotIn('半衰期',p['body_markdown'])
        self.assertEqual(1,len(p['segments']))
    def test_read_incomplete_cannot_be_complete_even_reviewer_says_direct(self):
        p=self.publish(self.make(missing=True))
        self.assertIn('只交付了部分',p['body_markdown'])
        self.assertEqual('partial',p['review']['answer_support'])
    def test_heading_and_outside_ref_cannot_launder_pharmacokinetics(self):
        review,ctx,units,candidate,issued,action=self.make(texts=['【老年用药】','半衰期延长40%'],
            paths=[['老年用药'],['老年患者']],cited=[{'text':'本章半衰期延长40%','evidence_refs':['u0','u1']}])
        checked=review.validate_isolated_review_response(issued,action)
        self.assertEqual('conflict',checked['segment_reviews'][0]['verdict'])
        self.assertFalse(review.review_allows_publication(checked))
    def test_unknown_path_cannot_be_published_as_body(self):
        review,ctx,units,candidate,issued,action=self.make(paths=[[]])
        checked=review.validate_isolated_review_response(issued,action)
        self.assertIn('未能确定',checked['section_attribution_issues'][0]['reason'])
        self.assertFalse(review.review_allows_publication(checked))
    def test_v23_recovery_keeps_scoped_policy_after_prompt_rebuild(self):
        values=self.make(version='v23')
        self.assertIn(section.POLICY,values[4]['system_prompt'])
        self.assertIn('section_attribution',values[4]['evidence_model_view'])
    def test_unscoped_question_exactly_preserves_existing_context(self):
        from app.services import document_source_limited_explanation_service as review
        values=self.make();_,ctx,units,_,_,_=values
        question='药代动力学说了什么？'
        candidate=review.build_explanation_candidate(question=question,segments=[{'text':units[0]['text'],'evidence_refs':['u0']}],read_units=units)
        def build(c):return review.build_isolated_review_context(context=c,question=question,candidate=candidate,
            read_units=units,revision_index=0,include_read_workset=True,tool_contract_version='default-agent-controlled-excerpt-tool/v22')
        plain={k:v for k,v in ctx.items() if k!=section.KEY}
        self.assertEqual(build(plain),build(ctx))

    def test_json_review_transport_keeps_section_policy(self):
        from app.services.document_source_json_review_service import with_json_review, validate_json_review_contract
        values=self.make();issued=with_json_review(values[4])
        self.assertIn(section.POLICY,issued['system_prompt'])
        validate_json_review_contract(issued)

    def test_model_partial_after_full_read_explicitly_marks_delivery(self):
        values=self.make();values[5].update(answer_support='partial',task_completeness='partial')
        self.assertIn('只交付了部分',self.publish(values)['body_markdown'])

    def test_unused_other_section_citation_does_not_veto_supported_answer(self):
        values=self.make(texts=['见【用法用量】项。','半衰期延长40%'],paths=[['老年用药'],['老年患者']],
            cited=[{'text':'见【用法用量】项。','evidence_refs':['u0','u1']}])
        values[5]['segment_reviews'][0]['evidence_refs']=['u0']
        p=self.publish(values)
        self.assertIn('见【用法用量】项。',p['body_markdown'])
        self.assertNotIn('section_attribution_issues',p['review'])


class SectionFactSupportTests(unittest.TestCase):
    def test_same_chapter_fact_rejected_by_model_is_hidden_preserving_supported_body(self):
        fixture=SectionReviewPublicationTests()
        values=fixture.make(texts=['见【用法用量】项。','第二条真实正文。'],cited=[
            {'text':'见【用法用量】项。','evidence_refs':['u0']},
            {'text':'本章还写了虚构的半衰期事实。','evidence_refs':['u1']}])
        values[5].update(answer_support='partial',task_completeness='partial',support_assessment='partial')
        values[5]['segment_reviews'][1]['verdict']='unsupported'
        p=fixture.publish(values)
        self.assertIn('见【用法用量】项。',p['body_markdown'])
        self.assertNotIn('虚构的半衰期事实',p['body_markdown'])


class SectionFreezeTests(unittest.TestCase):
    def freeze(self, *, repeated=False, uncertain=False, missing=False, table=False, missing_note=False, composite=False):
        from unittest.mock import patch
        doc={'source_document_id':'doc','document_title':'A.pdf','parse_run_id':'p','retrieval_projection_id':'v',
             'document_ir_hash':'ir','source_file_sha256':'file'}
        ir={'ir_hash':'ir','source_file_sha256':'file','blocks':[
            {'block_id':'h','block_kind':'paragraph','text':'【禁忌】','page_no':1,'page_order_index':1},
            {'block_id':'b','block_kind':'paragraph','text':'见【用法用量】项。','page_no':2,'page_order_index':1}]}
        if composite:ir['blocks'][1]['text']='本章正文【注意事项】别章正文'
        node={'node_kind':'section','label':'禁忌','structure_node_id':'n','heading_block_id':'h',
              'eligibility':'unresolved' if uncertain else 'exhaustive_eligible','start_unit_order':0,'end_unit_order':2}
        annotations=[{'unit_kind':'block','unit_id':i,'source_unit_id':'s'+i,'unit_order':j,
             'section_node_id':'n','section_path_json':['禁忌'],'resolution_status':'resolved'} for j,i in enumerate(['h','b'])]
        rows=[{'kb_chunk_id':i,'source_unit_id':'s'+i,'section_path_json':['禁忌'],
            'source_ref_json':{'source_unit_id':'s'+i,'window_index':1,'window_count':1},
            'evidence_text_hash':'hash'+i,'evidence_text':text} for i,text in [('h','【禁忌】'),('b','见【用法用量】项。')]]
        if missing:rows=rows[:1]
        if table:
            ir['tables']=[{'table_id':'tab','caption':['表题'],'footnote':['完整表注']}]
            ir['table_rows']=[{'table_id':'tab','row_id':'row'}]
            annotations.append({'unit_kind':'table','unit_id':'tab','source_unit_id':'st','unit_order':2,
                'section_node_id':'n','section_path_json':['禁忌'],'resolution_status':'resolved'})
            for i,(kind,key,value) in enumerate([('table_caption','caption_index',1),('table_row','row_id','row'),('table_footnote','footnote_index',1)]):
                if missing_note and kind=='table_footnote':continue
                rows.append({'kb_chunk_id':kind,'source_unit_id':kind,'section_path_json':['禁忌'],
                    'source_ref_json':{'unit_kind':kind,'table_id':'tab',key:value,'source_unit_id':kind,'window_index':1,'window_count':1},
                    'evidence_text_hash':'hash','evidence_text':'表格原文'})
        ann={'structure_nodes':[node,copy.deepcopy(node)] if repeated else [node],'unit_annotations':annotations,'annotation_hash':'ann'}
        with patch('app.core.database.fetch_one',return_value={"status":"verified"}),patch('app.core.database.fetch_all',return_value=rows),\
             patch('app.services.document_ir_repository_service.load_document_ir_view',return_value={'document_ir':ir}),\
             patch('app.services.document_structure_annotation_repository_service.load_structure_annotation',return_value=ann):
            return section.freeze_requirements(object(),'《A.pdf》的【禁忌】章节写了什么？',[doc])
    def test_unique_heading_freezes_identity_and_cross_page_body(self):
        t=self.freeze()[0]
        self.assertTrue(t['inventory_complete'])
        self.assertEqual('n',t['section_node_id'])
        self.assertEqual('h',t['heading_block_id'])
        self.assertEqual([True,False],[m['heading_only'] for m in t['members']])
    def test_repeated_names_without_unique_span_are_not_enabled(self):
        self.assertEqual([],self.freeze(repeated=True))
    def test_uncertain_ocr_heading_keeps_members_unknown(self):
        t=self.freeze(uncertain=True)[0]
        self.assertFalse(t['inventory_complete'])
        self.assertTrue(all(not m['confirmed'] for m in t['members']))
    def test_ir_body_missing_from_projection_cannot_claim_whole_chapter(self):
        self.assertFalse(self.freeze(missing=True)[0]['inventory_complete'])
    def test_old_composite_block_without_current_structural_span_is_undetermined(self):
        t=self.freeze(composite=True)[0]
        self.assertFalse(t['inventory_complete'])
        self.assertFalse(t['members'][1]['confirmed'])

    def test_table_all_rows_caption_and_footnote_required(self):
        t=self.freeze(table=True)[0]
        self.assertTrue(t['inventory_complete'])
        self.assertEqual(5,len(t['members']))
        self.assertFalse(self.freeze(table=True,missing_note=True)[0]['inventory_complete'])

class UnknownAttributionDeliveryTests(unittest.TestCase):
    def test_all_unknown_returns_undetermined_without_original_fact(self):
        fixture=SectionReviewPublicationTests()
        p=fixture.publish(fixture.make(texts=['不确定归属的正文事实'],paths=[[]]))
        self.assertIn('未能确定',p['body_markdown'])
        self.assertNotIn('不确定归属的正文事实',p['body_markdown'])
        self.assertEqual([],p['segments'])

class SectionRevisionGuidanceTests(unittest.TestCase):
    def test_measured_rejected_review_feedback_uses_frozen_request_scope(self):
        from unittest.mock import patch
        from app.services import agent_controlled_excerpt_tool_service as tool
        from app.services.document_source_reading_service import ReadingBudget
        values=SectionReviewPublicationTests().make()
        _,context,units,candidate,issued,_=values
        q=issued['question'];state={'read_units':units,'model_input_bytes':0,'request_scope':[0,len(q)],
            'rejected_review':{'section_attribution':issued['evidence']['section_attribution']}}
        policy={'tool_contract_version':'default-agent-controlled-excerpt-tool/v10','measured_terminal_input_budget':True,
            'max_cumulative_model_input_bytes':100000,'max_single_model_input_bytes':100000,'cumulative_model_input_limit_enabled':False}
        with patch.object(tool,'_terminal_input_projection',return_value={'current_model_payload_hash':'sha256:'+'a'*64,'current_model_input_bytes':100}),patch.object(tool,'_next_model_input_bytes',return_value=100):
            result=tool._budgeted_result(object(),invocation={'frozen_target_json':{'execution_request':q}},context=context,
                prior=[],budget=ReadingBudget(24000,7),policy=policy,phase='review_rejected',status='candidate_rejected_revision_available',
                allowed_actions=['revise','stop'],host_state=state)
        self.assertIn('不是可忽略的模型意见',result['answer_guidance'])
        self.assertIn('in_section',result['answer_guidance'])
        self.assertIn(units[0]['candidate_id'],result['answer_guidance'])

class MultipartAttributionTests(unittest.TestCase):
    def test_unscoped_second_document_part_is_preserved(self):
        target={'document_id':'a','document_title':'A.pdf','section_label':'禁忌','coverage':{'complete':True},
            'units':[{'unit_ref':'a1','membership':'in_section'},{'unit_ref':'b1','membership':'outside_section'}],
            'unscoped_unit_refs':['b1'],'unscoped_documents':[{'source_document_id':'b','document_title':'B.pdf'}]}
        candidate={'segments':[{'segment_id':'segment-1','text':'《A.pdf》的【禁忌】章节：对本品过敏者禁用。','evidence_unit_refs':['a1']},
            {'segment_id':'segment-2','text':'《B.pdf》的【禁忌】章节说明给药途径。','evidence_unit_refs':['b1']}]}
        review={'segment_reviews':[{'segment_id':s['segment_id'],'verdict':'supported','evidence_unit_refs':s['evidence_unit_refs']} for s in candidate['segments']],
                'support_assessment':'complete','answer_support':'direct','task_completeness':'complete'}
        checked=section.enforce_review(review,candidate,[target])
        self.assertTrue(all(r['verdict']=='supported' for r in checked['segment_reviews']))
        self.assertNotIn('section_attribution_issues',checked)
        candidate['segments'][1]['text']='《A.pdf》的【禁忌】章节还说明给药途径。'
        self.assertEqual('conflict',section.enforce_review(review,candidate,[target])['segment_reviews'][1]['verdict'])
    def test_two_named_chapters_cannot_swap_their_document_citations(self):
        targets=[{'document_id':d,'document_title':d+'.pdf','section_label':'禁忌','coverage':{'complete':True},
            'units':[{'unit_ref':x,'membership':'in_section' if x==d else 'outside_section'} for x in ('A','B')]} for d in ('A','B')]
        candidate={'segments':[{'segment_id':'segment-1','text':'《A.pdf》的【禁忌】章节正文。','evidence_unit_refs':['B']}]}
        review={'segment_reviews':[{'segment_id':'segment-1','verdict':'supported','evidence_unit_refs':['B']}],
                'support_assessment':'complete','answer_support':'direct','task_completeness':'complete'}
        self.assertEqual('conflict',section.enforce_review(review,candidate,targets)['segment_reviews'][0]['verdict'])

    def test_review_context_projects_only_the_actual_unscoped_part_refs(self):
        fixture=SectionAttributionTests();fixture.setUp()
        target={**fixture.target,'document_title':'A.pdf'}
        docs=[{'source_document_id':'doc','document_title':'A.pdf'},{'source_document_id':'other','document_title':'B.pdf'}]
        own=fixture.unit();other={**fixture.unit('x'),'candidate_id':'other-ref','doc_id':'other'}
        context={'documents':docs,section.KEY:[target]}
        question='《A.pdf》的【老年用药】章节写了什么？另请解释《B.pdf》的剂型。'
        got=section.review_attribution(context,question,[own,other])
        self.assertEqual(['other-ref'],got[0]['unscoped_unit_refs'])
        single=section.review_attribution(context,'《A.pdf》的【老年用药】章节写了什么？',[own,other])
        self.assertNotIn('unscoped_unit_refs',single[0])
