"""Host priority and different-form fallback; synthetic data, no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from app.services.material_blocks import label_sections as labels,medication_lookup as lookup,runtime
from app.services.material_blocks.run_budget import RunBudget,estimate_tokens
from app.services.patient_record_output_budget import encoded
from app.services.knowledge_source_projection_service import HostReceiptRegistry


def packet(i,hits):
    return dict(tool='search_skill_kb',entry_ids=[str(i)],payload=dict(ok=True,results=hits),reason_codes=[],matched_doc_ids=[])


def hit(i,section='用法用量',content='儿童每日5 mg。'):
    return dict(source_ref=str(i),doc_id='label',section_name=section,content=content,section_complete=True)


class LabelPriority(unittest.TestCase):
    def reader(self, reason=None, primary='【用法用量】儿童每日5 mg。\n【儿童用药】核对体重。'):
        reader=labels.LabelReader(None,'run','actor',HostReceiptRegistry(request_id='test',run_id='run'))
        def doc(key,title,text,reason=None):
            chunks=[dict(text=text,chunk_id=key,page_no=1,source_unit_id=key,source_ref=dict(char_start=0,char_end=len(text)))]
            text,spans=labels.assemble(chunks)
            return dict(doc_id=key,title=title,sections=labels.split_sections(text),spans=spans,identity=dict(doc_id=key,active_parse_run_id='parse',active_projection_id='projection',retrieval_tier='canonical'),reason=reason)
        reader.documents=[doc('oral','测试药口服溶液说明书',primary,reason),doc('iv','测试药注射用浓溶液说明书','【用法用量】儿童每日5 mg/kg。\n【儿童用药】核对年龄。\n【禁忌】过敏。'),doc('other','别的药注射用浓溶液说明书','【用法用量】其他。')]
        return reader

    def test_failed_preferred_label_falls_back_only_to_same_drug_primary_sections(self):
        for reason in ('label_order_unreliable','label_sections_missing'):
            with self.subTest(reason=reason):
                found=self.reader(reason)(dict(name='测试药口服溶液',route='口服'))
                self.assertEqual(found['matched_doc_ids'],['oral','iv'])
                self.assertEqual({h['doc_id'] for h in found['results']},{'iv'})
                self.assertEqual({h['section_name'] for h in found['results']},{'用法用量','儿童用药'})
                self.assertTrue(all(h['formulation_mismatch'] for h in found['results']))
                self.assertTrue(all('注射用浓溶液' in h['applicability_note'] and '口服溶液' in h['applicability_note'] and '剂型相关内容不适用' in h['applicability_note'] for h in found['results']))
                self.assertIn(reason,found['reason_codes'])

    def test_valid_preferred_label_does_not_use_other_form(self):
        found=self.reader()(dict(name='测试药口服溶液',route='口服'))
        self.assertEqual(found['matched_doc_ids'],['oral'])
        self.assertFalse(any(h.get('formulation_mismatch') for h in found['results']))

    def test_missing_children_keeps_preferred_dose_and_supplements_only_children(self):
        found=self.reader(primary='【用法用量】儿童每日5 mg。')(dict(name='测试药口服溶液',route='口服'))
        self.assertEqual([(h['doc_id'],h['section_name']) for h in found['results']],[('oral','用法用量'),('iv','儿童用药')])

    def test_duplicates_removed_but_distinct_sections_in_same_chunk_survive(self):
        dose=hit('same');child=hit('same','儿童用药','儿童须核对体重。')
        selected,_=lookup.fit([packet(1,[dose,deepcopy(dose),child])],dict(messages=[]),RunBudget())
        self.assertEqual(len(selected[0]['payload']['results']),2)

    def test_fair_allocation_does_not_depend_on_fragment_count(self):
        packets=[packet(0,[hit(f'a{i}',content='儿童每日5 mg。'*10) for i in range(26)]),packet(1,[hit('b',content='儿童每日5 mg。'*1000)])]
        selected,_=lookup.fit(packets,dict(messages=[]),RunBudget(dict(max_prompt_tokens=2500)))
        self.assertTrue(all(p['payload']['results'] for p in selected))
        self.assertTrue(any(h.get('truncated') for h in selected[1]['payload']['results']))

    def test_english_sentence_boundary_preserves_decimals_and_marks_truncation(self):
        self.assertEqual(lookup.sentence_ends('Give 1.5 mg. Next dose.',12),[12])
        packets=[packet(0,[hit('en','DOSAGE AND ADMINISTRATION','Give 1.5 mg. '*1000)])]
        selected,_=lookup.fit(packets,dict(messages=[]),RunBudget(dict(max_prompt_tokens=2000)))
        delivered=selected[0]['payload']['results'][0]
        self.assertTrue(delivered['truncated'])
        self.assertFalse(delivered['section_complete'])

    def test_required_label_displaces_optional_material_and_preserves_basic_fact(self):
        def material(block,items,required=()):
            return dict(block_id=block,items=items,required_fact_ids=list(required),originals=[],source_refs=[],status='ready',has_more=False,gaps=[],coverage=dict(delivered_count=len(items),pending_count=0),delivery=dict(payload_hash='0'*64,chars=0,material_id=block))
        materials=[material('record.basics',[dict(fact_id='weight',fields=dict(name='体重',value='20 kg'))]),material('record.diagnoses',[dict(fact_id='dx',fields=dict(value='扩展材料。'*3000))])]
        packets=[packet(i,[hit(f'd{i}',content='儿童每日5 mg。'*300),hit(f'p{i}','儿童用药','儿童须核对体重。'*100)]) for i in range(2)]
        budget=RunBudget(dict(max_prompt_tokens=5000))
        selected,sent,_=runtime.select_medication_materials(materials,packets,'报告','合成',[],budget)
        self.assertEqual(selected[0]['items'][0]['fact_id'],'weight')
        self.assertEqual(selected[1]['items'],[])
        self.assertTrue(all({'用法用量','儿童用药'} <= {h['section_name'] for h in p['payload']['results']} for p in sent))
        payload=dict(messages=runtime.first_messages('报告','合成',selected)+[dict(role='user',content=encoded({'looked_up_guidelines':sent}))],tools=[])
        self.assertLessEqual(estimate_tokens(payload),budget.limits['max_prompt_tokens'])

    def test_optional_sections_cannot_displace_admitted_primary_slices(self):
        packets=[packet(i,[hit(f'd{i}'),hit(f'x{i}','禁忌','过敏禁用。'*10000)]) for i in range(2)]
        admitted=[packet(i,[hit(f'd{i}')]) for i in range(2)]
        sent,_=lookup.fit(packets,dict(messages=[]),RunBudget(dict(max_prompt_tokens=2000)),admitted=admitted)
        self.assertEqual([p['payload']['results'][0]['source_ref'] for p in sent],['d0','d1'])
        self.assertTrue(all(len(p['payload']['results'])==1 for p in sent))

    def test_mismatch_warning_is_delivered_once_per_document(self):
        hits=[{**hit(str(i)), 'formulation_mismatch':True,'applicability_note':'剂型不同，请说明适用性。'} for i in range(10)]
        selected,_=lookup.fit([packet(1,hits)],dict(messages=[]),RunBudget())
        self.assertEqual(selected[0]['payload']['label_applicability'],{'label':'剂型不同，请说明适用性。'})
        self.assertTrue(all(h['formulation_mismatch'] and 'applicability_note' not in h for h in selected[0]['payload']['results']))

    def test_no_later_dose_fragment_after_uncuttable_prefix(self):
        hits=[hit('long',content='剂量单位尚未写完'*1000),hit('tail',content='随后剂量10 mg。'),hit('child','儿童用药','核对年龄。')]
        selected,_=lookup.fit([packet(1,hits)],dict(messages=[]),RunBudget(dict(max_prompt_tokens=2000)))
        self.assertEqual([h['source_ref'] for h in selected[0]['payload']['results']],['child'])

    def test_fair_share_does_not_drop_first_complete_sentence_when_spare_budget_fits(self):
        packets=[packet(0,[hit('long',content='核对剂量'*375+'。')]),packet(1,[hit('short')])]
        selected,_=lookup.fit(packets,dict(messages=[]),RunBudget(dict(max_prompt_tokens=2500)))
        self.assertEqual([p['payload']['results'][0]['source_ref'] for p in selected],['long','short'])
