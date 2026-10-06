"""0.3.9 synthetic label, delivery, repair, trace and protected-draft regressions."""
from tests.support import test_env  # noqa: F401
from contextlib import nullcontext
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch
from app.services.material_blocks import label_sections as labels, medication_lookup as lookup, drafts, l7_report
from app.services.material_blocks.assembly import DeliverySet
from app.services.material_blocks.run_budget import RunBudget, estimate_tokens
from app.services import patient_record_result_contract as gate
from app.services.trace_view_service import build_general_run_trace_payload, parse_general_run_trace_view
from tests.unit import test_l7_rule_review as review_fixtures


class Sections(unittest.TestCase):
    def test_chinese_cross_page_glyph_and_english_subsections(self):
        text='【药品名称】\n通用名称：测试药口服溶液\n【⽤法⽤量】\n每日10 mg。\n跨页继续。\n【⼉童⽤药】\n儿童5 mg。\n【禁忌】\n过敏禁用。'
        sections=labels.split_sections(text)
        self.assertEqual([s['section_name'] for s in sections],['药品名称','用法用量','儿童用药','禁忌'])
        self.assertIn('跨页继续',sections[1]['content'])
        self.assertTrue(all(text[s['start']:s['end']]==s['content'] for s in sections))
        en='TABLE OF CONTENTS\n2 DOSAGE AND ADMINISTRATION .... 3\n2 DOSAGE AND ADMINISTRATION\nDose 10 mg.\n2.1 Pediatric dosage\nDose 5 mg.\n8 USE IN SPECIFIC POPULATIONS\n8.4 Pediatric Use\nChildren.\n9 DRUG ABUSE AND DEPENDENCE\nNone.'
        sections=labels.split_sections(en)
        self.assertEqual(len(sections),3)
        self.assertIn('2.1 Pediatric',sections[0]['content'])
        self.assertIn('8.4 Pediatric',sections[1]['content'])

    def test_cross_reference_not_heading_and_missing_sections(self):
        self.assertEqual(labels.split_sections('见【用法用量】了解剂量。'),[])
        self.assertEqual(labels.split_sections('Dose 5 mg without headers'),[])

    def test_alias_form_selection_and_ambiguity(self):
        docs=[dict(title='测试药注射用浓溶液_说明书',doc_id='iv'),dict(title='测试药口服溶液_说明书',doc_id='oral'),dict(title='测试药片_说明书',doc_id='tablet')]
        self.assertEqual(labels.select_documents(dict(name='测试药',route='口服',name_raw='测试药口服溶液'),docs)[0],[docs[1]])
        self.assertEqual(labels.select_documents(dict(name='测试药',route='口服'),docs)[0],docs[1:])
        self.assertTrue(labels.select_documents(dict(name='测试药'),docs)[1])
        aliases={'别名药':'测试药','测试药':'测试药'}
        self.assertTrue(labels.same_drug('别名药','01_测试药口服溶液_说明书',[],aliases))
        self.assertFalse(labels.same_drug('测试药','复方测试药片说明书',[],aliases))
        self.assertFalse(labels.same_drug('测试药','测试药甲片说明书',[],aliases))

    def test_columns_use_existing_projection_order_and_window_continuity(self):
        # Projection has already ordered left column before right, unlike raw rows.
        hits=[dict(text='【用法用量】\n儿童每日',source_unit_id='left',source_ref=dict(char_start=0,char_end=12)),
              dict(text='每日5 mg。',source_unit_id='left',source_ref=dict(char_start=10,char_end=17)),
              dict(text='【儿童用药】\n核对体重。',source_unit_id='right',source_ref=dict(char_start=0,char_end=12))]
        text,spans=labels.assemble(hits)
        self.assertEqual(text.count('每日'),1)
        self.assertIn('每日5 mg',text)
        self.assertEqual(len(labels.split_sections(text)),2)
        broken=deepcopy(hits);broken[1]['source_ref']['char_start']=13
        with self.assertRaisesRegex(ValueError,'order_unreliable'):labels.assemble(broken)

    def test_per_route_grouping_fallback_and_all_sections_fit(self):
        material=[dict(block_id='record.medications',items=[dict(entry_id='a',name='测试药',route='口服',classification='drug'),
            dict(entry_id='b',name='测试药',route='静脉',classification='drug')])]
        reader=Mock(side_effect=[dict(results=[dict(source_ref=f's{i}',doc_id='oral',section_name=s,content='原文。') for i,s in enumerate(('用法用量','儿童用药','禁忌','药物相互作用'))],matched_doc_ids=['oral'],reason_codes=[]),
            dict(results=[],matched_doc_ids=['iv'],reason_codes=['label_sections_missing'])])
        tool=Mock();tool.dispatch.return_value.payload=dict(ok=True,results=[dict(source_ref='fallback',content='检索。')])
        packets=lookup.lookup(material,tool,RunBudget(),label_reader=reader)
        self.assertEqual(len(packets),2);self.assertEqual(tool.dispatch.call_count,1)
        self.assertEqual(packets[1]['reason_codes'],['label_sections_missing'])
        selected,omitted=lookup.fit(packets,dict(messages=[]),RunBudget())
        self.assertEqual(len(selected[0]['payload']['results']),4)
        self.assertEqual(selected[1]['payload']['results'][0]['source_ref'],'fallback')
        self.assertTrue(all(h['section_complete'] for h in selected[0]['payload']['results']))

    def test_budget_fairness_and_partial_section_disclosure(self):
        packets=[dict(tool='search_skill_kb',entry_ids=[str(i)],payload=dict(ok=True,results=[
            dict(source_ref=f'{i}-{j}',doc_id=str(i),section_name='用法用量' if j==0 else '儿童用药',content=('每日5 mg。'*1000)) for j in range(2)])) for i in range(3)]
        budget=RunBudget(dict(max_prompt_tokens=4000))
        selected,omitted=lookup.fit(packets,dict(messages=[]),budget)
        self.assertTrue(all(p['payload']['results'] for p in selected))
        self.assertTrue(all(not p['payload']['results'][0]['section_complete'] for p in selected))
        payload=dict(messages=[dict(role='user',content=json.dumps({'looked_up_guidelines':selected},ensure_ascii=False))])
        self.assertLessEqual(estimate_tokens(payload),3488)
        self.assertEqual(len(omitted),3)

    def test_reader_uses_run_scoped_gateway_and_cross_page_sections(self):
        from app.services import document_retrieval_gateway as gateway
        from app.services.document_version_scope_service import CanonicalDocumentScope
        from tests.unit.test_patient_record_result_contract import fixture
        _,_,registry,_ = fixture()
        identity=CanonicalDocumentScope('label','parse','projection')
        scope=Mock(canonical_scopes=[identity])
        scope.authoritative_doc_title.return_value='说明书.pdf'
        text1='【药品名称】\n通用名称：阿司匹林\n【用法用量】\n每次5 mg。'
        text2='每日10 mg。\n【儿童用药】\n按体重核对。\n【禁忌】\n过敏。'
        chunks=[dict(chunk_id='c1',page_no=1,source_unit_id='left',text=text1,source_ref=dict(char_start=0,char_end=len(text1))),
                dict(chunk_id='c2',page_no=2,source_unit_id='right',text=text2,source_ref=dict(char_start=0,char_end=len(text2)))]
        for i,hit in enumerate(chunks):hit['chunk_order']=i
        with patch.object(gateway,'resolve_retrieval_scope',return_value=scope) as resolve,patch.object(gateway,'browse_canonical_children',side_effect=[chunks,[]]) as fetch:
            reader=labels.LabelReader(Mock(),'run','owner',registry)
            result=reader(dict(name='阿司匹林'))
            self.assertEqual(resolve.call_args.args[1].persisted_run_id,'run')
            self.assertEqual(resolve.call_args.args[1].actor_user_id,'owner')
            self.assertEqual(fetch.call_args.kwargs['exact_scope'],identity)
            self.assertEqual(fetch.call_args.kwargs['after_chunk_order'],1)
            self.assertEqual(result['matched_doc_ids'],['label'])
            self.assertEqual(result['reason_codes'],[])
            doses=[h for h in result['results'] if h['section_name']=='用法用量']
            self.assertEqual([h['page_no'] for h in doses],[1,2])
            self.assertIn('每次5 mg',doses[0]['content']);self.assertIn('每日10 mg',doses[1]['content'])
            self.assertNotIn('儿童用药',doses[1]['content'])
            self.assertEqual(len(reader.documents),1)

    def test_missing_verdict_eight_carriers_from_category_or_reason(self):
        rows=[dict(entry_id=str(i),reason='作为溶媒使用') for i in range(8)]
        rows[0]=dict(entry_id='0')
        repairs=[]
        deliveries=[dict(ok=True,items=[dict(entry_id='0',category_code='solvent_or_carrier')])]
        result=l7_report._repair_ledger(rows,repairs,deliveries)
        self.assertTrue(all(r['verdict']=='not_applicable' and r['reason'] for r in result))
        self.assertTrue(all(r['category_code']=='solvent_or_carrier' for r in result))
        self.assertIn(dict(path='ledger[0].verdict',rule='required_field_missing',action='not_applicable_from_category'),repairs)
        ordinary=l7_report._repair_ledger([dict(entry_id='x',reason='剂量未知'),dict(entry_id='y',reason='不是溶媒，应核对剂量')],[])
        self.assertTrue(all(r['verdict']=='not_checked' for r in ordinary))

    def test_acl_denies_before_body_read(self):
        for acl in ((False,None),(True,'access_denied'),(True,'SUPPLEMENT_ACCESS_DENIED')):
            with patch.object(drafts,'bound_run_read_access',return_value=acl),patch.object(drafts,'fetch_all') as fetch:
                from fastapi import HTTPException
                with self.assertRaises(HTTPException): drafts.read(Mock(),'run','foreign')
                fetch.assert_not_called()

    def test_storage_failure_is_logged_without_content_and_does_not_fail_the_run(self):
        with patch.object(drafts,'get_conn',side_effect=ValueError('db')):
            with self.assertLogs(drafts.logger, level='ERROR') as logs:
                self.assertFalse(drafts.persist('run',1,'SYNTHETIC DRAFT'))
        self.assertIn('PATIENT_RECORD_DRAFT_STORAGE_FAILED', logs.output[0])
        self.assertNotIn('SYNTHETIC DRAFT', ''.join(logs.output))


class Replay(unittest.TestCase):
    def setUp(self):
        self.f=review_fixtures.LocalReviewTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def test_five_missing_basis_issues_remain_and_other_dimension_checked(self):
        self.f.draft['issues']=[self.f.issue(basis=False) for _ in range(5)]
        self.f.draft['ledger'][0]['dimensions']['dose']=dict(verdict='issue:I1',reason='需核对',basis_not_found='儿童剂量说明书')
        r,steps=self.f.run_draft()
        self.assertEqual(len(r['output_object']['issues']),5)
        self.assertTrue(all(i['basis_status']=='not_found' for i in r['output_object']['issues']))
        self.assertEqual(r['output_object']['ledger'][0]['dimensions']['route']['verdict'],'checked')
        self.assertNotIn('issue_basis_required',str(r['audit']))
        self.assertIn('依据未核实，需药师确认',r['output'])
        trace=build_general_run_trace_payload(runtime_mode='deep_agent',agent_trace=dict(steps=steps))
        reopened=parse_general_run_trace_view(dict(trace_json=json.dumps(trace)))[0]
        step=next(s for s in reopened['steps'] if s['step']=='material_medication_lookup')
        self.assertEqual(step['host_calls'],1);self.assertEqual(step['drugs'][0]['entry_ids'],['m1'])
        self.assertNotIn('阿司匹林',str(step));self.assertNotEqual(step,{})

    def test_runtime_saves_original_before_format_and_item_repair(self):
        from app.services.material_blocks.runtime import run_record_agent
        runtime=self.f.runtime
        raw=deepcopy(self.f.draft);raw['issues']=[self.f.issue(['unknown'])]
        original='```json\n'+json.dumps(raw,ensure_ascii=False)+'\n```'
        reader=Mock(return_value=dict(results=[],matched_doc_ids=[],reason_codes=['label_not_found']))
        conn=Mock();conn.execute.return_value.fetchone.return_value=None
        with patch.object(labels,'LabelReader',return_value=reader),patch.object(drafts,'persist') as persist, \
             patch('app.services.material_blocks.transaction.bounded_lock_wait', return_value=nullcontext()):
            result,steps=run_record_agent(conn=conn,run_id='run',context=runtime.context,version_meta=runtime.meta,
                prompt=gate.report_prompt(runtime.context),user_input='合成检查',tool_set=runtime.tools,registry=runtime.registry,
                call_model=Mock(return_value=dict(content=original)),llm_kwargs={},source_context={})
        self.assertEqual(persist.call_args_list[0].args,('run',1,original))
        audit=persist.call_args_list[1].kwargs['audit']
        self.assertIn(dict(path='issues[0]',reason='issue_fact_not_verified'),audit['local_rejections'])
        self.assertEqual(result['output_object']['issues'],[])
        self.assertNotIn(original,json.dumps(steps,ensure_ascii=False))
        step=next(x for x in steps if x['step']=='material_medication_lookup')
        self.assertEqual(step['drugs'][0]['delivered_count'],1)
        self.assertEqual(step['drugs'][0]['reason_codes'],['label_not_found'])

    def test_sections_same_chunk_receipt_cites_only_actually_delivered_slices(self):
        d=DeliverySet(self.f.runtime.context)
        original='说明书开始。用法用量：每日5 mg。儿童用药：核对体重。未交付：其他内容。'
        receipt=self.f.runtime.registry.mint(document_id='label',document_name='说明书',chunk_id='c2',page_no=1,
            parse_run_id='kp',projection_id='proj',excerpt=original,runtime_owner='tool_runtime',usage='citation',origin_run_id='run',channel='search_skill_kb')
        d.receive('search_skill_kb',dict(results=[dict(source_ref=receipt.source_ref,section_name='用法用量',content='用法用量：每日5 mg。'),
            dict(source_ref=receipt.source_ref,section_name='儿童用药',content='儿童用药：核对体重。')]))
        d.activate([]); d.facts['m_m1']=dict(fact_id='m_m1',dimension='medication',record_refs=[dict(source_ref='record')])
        d.receive('record',self.f.runtime.source)
        raw=deepcopy(self.f.draft);raw['issues']=[self.f.issue()];raw['issues'][0]['basis_refs']=[dict(source_ref=receipt.source_ref)]
        r=gate.validate_report(None,'run',lookup.bind_delivered_facts(raw,d),self.f.runtime.registry,model_delivery=d)
        basis=r['output_object']['issues'][0]['basis_refs'][0]
        self.assertNotIn('未交付',basis['excerpt']);self.assertIn('每日5 mg',basis['excerpt'])
        d.kb_section_content[receipt.source_ref]=['编造的剂量']
        r=gate.validate_report(None,'run',lookup.bind_delivered_facts(raw,d),self.f.runtime.registry,model_delivery=d)
        self.assertIn('basis_not_delivered_to_model',str(r['audit']['rejections']))


class RealDataRegressions(unittest.TestCase):
    """L7 0.3.9 real runs: every drug reported label_not_found."""

    def test_order_names_with_form_and_procurement_tags_match_bare_label_titles(self):
        from app.services.material_blocks.label_sections import same_drug, core_drug_name, catalog
        aliases = catalog()
        self.assertEqual(core_drug_name('注射用头孢噻肟钠（国采）'), '头孢噻肟钠')
        self.assertEqual(core_drug_name('左乙拉西坦口服溶液（集采）'), '左乙拉西坦')
        self.assertTrue(same_drug('注射用头孢噻肟钠（国采）', '06_头孢噻肟钠_东瑞_说明书.pdf', [], aliases))
        self.assertTrue(same_drug('注射用甲泼尼龙琥珀酸钠（国采）', '01_甲泼尼龙琥珀酸钠_辉瑞_说明书.pdf', [], aliases))
        self.assertFalse(same_drug('注射用头孢噻肟钠（国采）', '01_甲泼尼龙琥珀酸钠_辉瑞_说明书.pdf', [], aliases))
        self.assertFalse(same_drug('维生素C注射液（省集采）', '06_头孢噻肟钠_东瑞_说明书.pdf', [], aliases))

    def test_heading_glued_to_previous_field_is_still_a_heading_but_cross_reference_is_not(self):
        from app.services.material_blocks.label_sections import split_sections
        text = '【规格】按C计（1）1.0g （2）2.0g 【用法用量】成人每次1g。\n【注意事项】过敏者慎用，详见【禁忌】。\n【禁忌】对本品过敏者禁用。'
        names = [s['section_name'] for s in split_sections(text)]
        self.assertEqual(names, ['规格', '用法用量', '注意事项', '禁忌'])
