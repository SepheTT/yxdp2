import copy
import unittest
from unittest.mock import Mock
from tests.support.his_facts import detail,snapshot
from app.services import patient_record_facts as f
from app.services import patient_record_his_mapping as h
from app.services.patient_record_fact_schema import FactCandidate, SourceFragment
from tests.unit.test_patient_record_facts import META


class HisFactsTests(unittest.TestCase):
    def test_mapping_zero_model_calls_duplicates_and_date_precision(self):
        frozen=snapshot(detail('a'),detail('b'),detail('t',typ='TREATMENT'),mode='full'); works=f.build_work(frozen)
        call=Mock(side_effect=AssertionError('model forbidden'))
        results=[f.advance(w,{},'v',{},call) for w in works]
        self.assertEqual(call.call_count,0);self.assertEqual(sum(len(r['facts']) for r in results),3)
        for w,r in zip(works,results):
            self.assertEqual(len(f.revalidate_result(w,r)),1)
            if r['facts'][0]['dimension']=='medication_order':
                self.assertEqual(r['facts'][0]['fields']['start_time'],'2026-01-01')
            for s in r['facts'][0]['sources']:
                self.assertIsNone(s['page_no']);self.assertEqual(s['locator']['detail_id'],w['detail']['id'])
        self.assertEqual(f.coverage(works,results)['uncovered'],0)

    def test_missing_conflicting_json_only_duplicate_template_fields_keep_row(self):
        for change in ('missing','conflict','json_only','twice','invalid'):
            row=detail()
            if change=='missing':row['data_json']['dose']=None
            elif change=='conflict':row['data_content']=row['data_content'].replace('剂量: 1 mg','剂量: 2 mg')
            elif change=='json_only':row['data_content']=row['data_content'].replace('- 剂量: 1 mg','')
            elif change=='twice':row['data_content']+='\n- 剂量: 1 mg'
            else:row['data_json']='bad'
            w=f.build_work(snapshot(row))[0]; r=f.advance(w,{},'v',{},Mock(side_effect=AssertionError()))
            self.assertEqual(r['outcomes'][0]['status'],'needs_review')
            if r['facts']:self.assertNotIn('dose',r['facts'][0]['fields'])
            self.assertEqual(f.coverage([w],[r])['total'],1)

    def test_same_value_uses_own_label_span_unicode_and_event_not_execution(self):
        row=detail(source='TEMPORARY_ORDER',drug_name='甲😀药',dose='1 mg',frequency='1 mg')
        mapped=h.map_order(snapshot(row)['details'][0]);src=mapped['field_sources']
        self.assertNotEqual(src['dose']['detail_start'],src['frequency']['detail_start'])
        self.assertEqual(mapped['fields']['event_time_raw'],'2026-01-02')
        self.assertNotIn('stop_time',mapped['fields'])
        for key,s in src.items():self.assertEqual(row['data_content'][s['detail_start']:s['detail_end']],mapped['fields'][key])

    def test_treatment_is_planned_procedure_and_unknown_not_promoted(self):
        for typ,expected in (('操作',1),('unknown',0)):
            w=f.build_work(snapshot(detail(typ='TREATMENT',treatment_type=typ)))[0]
            r=f.advance(w,{},'v',{},Mock(side_effect=AssertionError()))
            self.assertEqual(len(r['facts']),expected)
            if expected:self.assertEqual(r['facts'][0]['fields']['assertion'],'计划');self.assertEqual(r['facts'][0]['dimension'],'procedure')

    def test_readable_only_narrative_deferred_and_full_existing_model_substitute(self):
        row=detail(typ='COURSE_INFO',source='COURSE_RECORD');row['data_content']='既往使用甲药';row['data_json']={}
        w=f.build_work(snapshot(row))[0];call=Mock(side_effect=AssertionError())
        r=f.advance(w,{},'v',{},call);self.assertEqual(r['outcomes'][0]['reason_code'],'NARRATIVE_DEFERRED');call.assert_not_called()
        w=f.build_work(snapshot(row,mode='full'))[0]
        def model(task,context,*args):
            return dict(facts=[],no_fact=[x['ref'] for x in context['units']],needs_review=[],failed=[]),META
        call=Mock(side_effect=model);r=f.advance(w,{},'v',{},call)
        self.assertGreater(call.call_count,0);self.assertEqual(r['status'],'complete')

    def test_cross_detail_no_page_and_forged_source_rejected(self):
        a=detail('a',typ='COURSE_INFO',source='COURSE_RECORD');b=detail('b',typ='COURSE_INFO',source='COURSE_RECORD')
        works=f.build_work(snapshot(a,b,mode='full'));aa=[w['atoms'][0] for w in works]
        c=dict(atom_id=aa[0]['atom_id'],unit_id=aa[0]['unit_id'],page_no=None,row_no=None,dimension='medication_order',
            excerpt=aa[0]['text'],fields={'name':'甲药'},field_spans={'name':'甲药'},additional_sources=[{
                **{k:aa[1][k] for k in ('atom_id','unit_id','page_no','row_no')},'excerpt':aa[1]['text'],'field_spans':{'name':'甲药'}}])
        with self.assertRaises(ValueError):f.validate_fact(c,aa[0],{a['atom_id']:a for a in aa})
        with self.assertRaises(ValueError):SourceFragment.model_validate({k:v for k,v in c.items() if k in ('atom_id','unit_id','page_no','row_no','excerpt','field_spans')})
        c['additional_sources']=[]; c['locator']={**aa[0]['locator'],'detail_id':'forged'}
        with self.assertRaises(ValueError):f.validate_fact(c,aa[0])

    def test_mapping_publication_rejects_stored_field_or_source_drift(self):
        w=f.build_work(snapshot(detail()))[0];r=f.advance(w,{},'v',{},Mock(side_effect=AssertionError()))
        for target in ('field','locator'):
            changed=copy.deepcopy(r)
            if target=='field':changed['facts'][0]['fields']['dose']='9 mg'
            else:changed['facts'][0]['sources'][0]['locator']['detail_id']='other'
            with self.assertRaises(ValueError):f.revalidate_result(w,changed)

    def test_validated_narrative_drug_keeps_reference_role_and_assertion(self):
        from tests.support.his_facts import CATALOG
        from app.services.patient_record_medication_service import compute_medication_list
        row=detail(typ='COURSE_INFO',source='COURSE_RECORD');row['data_content']='既往使用甲药';row['data_json']={}
        frozen=snapshot(row,mode='full');w=f.build_work(frozen)[0];a=w['atoms'][0]
        c={**{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},'dimension':'medication_order',
            'fields':{'name':'甲药'},'excerpt':a['text'],'field_spans':{'name':'甲药'}}
        fact=f.validate_fact(c,a);self.assertEqual(fact['sources'][0]['source_role'],'narrative_mention')
        corrupted=copy.deepcopy(fact);corrupted['sources'][0]['locator']['detail_id']='another'
        with self.assertRaises(ValueError):f.revalidate_stored_fact(corrupted,{a['atom_id']:a})
        frozen['facts']=[fact];result=compute_medication_list(frozen,CATALOG)
        self.assertEqual(result['coverage']['base_medication_count'],0)
        self.assertEqual(result['items'][0]['source_role'],'narrative_mention');self.assertTrue(result['items'][0]['reference_only'])

    def test_long_field_spans_cover_every_segment_within_same_detail(self):
        row=detail(drug_name='合成😀'+('长'*8100));frozen=snapshot(row);w=f.build_work(frozen)[0]
        r=f.advance(w,{},'v',{},Mock(side_effect=AssertionError()));fact=r['facts'][0]
        self.assertGreater(len(fact['sources']),2)
        self.assertEqual(''.join(s['field_spans'].get('name','') for s in fact['sources']),row['data_json']['drug_name'])
        self.assertEqual(len(f.revalidate_result(w,r)),1)
