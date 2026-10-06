import copy
import unittest
from backend.tests.unit.test_eval_score_m4 import m4, gold, system
from app.services import patient_record_fact_layout as layout
from app.services import patient_record_facts as f


def block(uid,text,x,y,width):
    return {'unit_id':uid,'page_no':1,'unit_type':'paragraph','full_text':text,
            'coordinates':{'bbox':[x,y,x+width,y+10]},'source':{'method':'text_layer'},
            'quality':{},'usage_restrictions':[]}


def snapshot(dtype='检验报告'):
    units=[block(str(i),text,x,y,w) for i,(text,x,y,w) in enumerate([
        ('序代号',0,0,40),('项目名称',100,0,40),('检测结果',200,0,40),
        ('参考区间',300,0,40),('测量单位',400,0,40),('检测方法',500,0,40),
        ('1 AB-CD Alpha antibody',0,20,170),('12.00 ↑ 0.00--10.00',200,20,150),
        ('U/L',400,20,30),('比色法',500,20,40)])]
    return {'version_id':'test','units':units,'documents':[{'document_id':'doc','document_type':dtype,
        'unit_ids':[u['unit_id'] for u in units],'start_page':1,'end_page':1}],
        'selected_sources':{'1':'text_layer'},'roles':{}}


class LabLayoutTests(unittest.TestCase):
    def test_single_merged_report_row_is_read_without_model_and_revalidated(self):
        s=snapshot();work=f.build_work(s)
        tables=[w for w in work if w['kind']=='table']
        self.assertEqual(len(tables),1)
        def no_model(*args,**kwargs):self.fail('deterministic lab table called model')
        result=f.advance(tables[0],{},'test',{},no_model)
        self.assertEqual(len(result['facts']),1)
        fact=result['facts'][0]
        self.assertEqual(fact['fields']['name'],'Alpha antibody')
        self.assertEqual(fact['fields']['result'],'12.00')
        self.assertEqual(fact['fields']['reference_range'],'0.00--10.00')
        self.assertEqual(fact['fields']['unit'],'U/L')
        self.assertEqual(fact['quality'],'needs_review')
        lookup={a['atom_id']:a for a in tables[0]['atoms']}
        self.assertEqual(f.revalidate_stored_fact(fact,lookup),fact)
        raw={u['unit_id']:u for u in s['units']}
        for source in fact['sources']:
            for span in source['field_spans'].values():self.assertIn(span,raw[source['unit_id']]['full_text'])
        bad=copy.deepcopy(fact)
        src=next(x for x in bad['sources'] if 'result' in x['field_spans'])
        src['unit_id']='8'
        with self.assertRaises(ValueError):f.revalidate_stored_fact(bad,lookup)

    def test_minority_readable_rows_do_not_drop_ambiguous_neighbours(self):
        s=snapshot()
        # Four unknown physical rows must not prevent the explicit readable one.
        for i in range(4):
            u=block('unknown'+str(i),'不可归列的项目及结果',0,40+i*20,450)
            s['units'].append(u);s['documents'][0]['unit_ids'].append(u['unit_id'])
        work=f.build_work(s)
        self.assertTrue(any(w['kind']=='table' for w in work))
        ordinary={a['unit_id'] for w in work if w['kind']=='text' for a in w['atoms']}
        self.assertTrue({'unknown'+str(i) for i in range(4)}<=ordinary)
        owned=[uid for w in work for a in w['atoms'] for uid in a.get('owned_unit_ids',[a['unit_id']])]
        from collections import Counter
        self.assertEqual(Counter(owned),Counter(u['unit_id'] for u in s['units']))

    def test_missing_separator_fused_measurement_cannot_be_guessed(self):
        s=snapshot();s['units'][7]['full_text']='12.000.00--10.00'
        self.assertFalse(any(w['kind']=='table' for w in f.build_work(s)))
        # Numeric units need a boundary; a concatenated endpoint cannot be split.
        self.assertIsNone(layout.lab_parts('100--11010^9/L 方法',['参考区间','测量单位','检测方法']))

    def test_scope_source_and_ambiguity_remain_text(self):
        for change in ('type','source','overlap','missing_header','missing_reference_header','fused'):
            s=snapshot()
            if change=='type':s['documents'][0]['document_type']='入院记录'
            if change=='source':s['selected_sources']['1']='ocr'
            if change=='overlap':s['units'].append(block('extra','99',200,20,20));s['documents'][0]['unit_ids'].append('extra')
            if change=='missing_header':s['units'][2]['full_text']='未知标签'
            if change=='missing_reference_header':s['units'][3]['full_text']='未知标签'
            if change=='fused':s['units'][6]['full_text']='ABCDAlpha'
            self.assertFalse(any(w['kind']=='table' for w in f.build_work(s)),change)


class PolicyBTests(unittest.TestCase):
    def test_duplicate_unique_dates_values_and_units(self):
        report=gold(0,page=1,name='★钾',result='4.00',unit='mmol/L',report_time='2026-01-01')
        body=gold(0,page=2,name='钾',result='4.0',unit='mmol/L')
        types={1:'检验报告',2:'入院记录'}
        self.assertEqual(m4.lab_policy_b([report,body],types)[1]['original_already_present'],1)
        # Different date/unit/value and uncertain source cannot shrink the denominator.
        for fields in ({'report_time':'2026-01-02'},{'unit':'mg/L'},{'result':'5.0'}):
            other=copy.deepcopy(body);other['fields'].update(fields)
            self.assertEqual(len(m4.lab_policy_b([report,other],types)[0]),2)
        later=gold(1,page=1,name='钾',result='4.00',report_time='2026-01-02')
        self.assertEqual(len(m4.lab_policy_b([report,later,body],types)[0]),3)
        uncertain=copy.deepcopy(report);uncertain['source_index']=[1,2]
        uncertain['entry']=copy.deepcopy(report['entry']);uncertain['entry']['certainty']='uncertain'
        self.assertEqual(len(m4.lab_policy_b([report,uncertain,body],types)[0]),3)
        body['fields']['report_time']='2026-01-01'
        self.assertEqual(len(m4.lab_policy_b([report,later,body],types)[0]),2)
        self.assertEqual(len(m4.lab_policy_b([report,body],{1:'未识别',2:'入院记录'})[0]),2)

    def test_preserve_pairing_and_exclude_matched_duplicate_numerator(self):
        gs=[gold(0,page=1,name='钾',result='4'),gold(0,page=2,name='钾',result='4'),gold(1,page=2,name='钠',result='5')]
        ss=[system(0,page=2,name='钾',result='4')]
        kept,stats=m4.lab_policy_b(gs,{1:'检验报告',2:'麻醉记录'})
        b=m4.policy_b_metric(gs,ss,kept)
        self.assertEqual((b['recall_n'],b['recall_d']),(0,2))
        self.assertEqual(stats['body_only'],1)

    def test_mixed_body_page_and_uncertain_original_are_conservative(self):
        snap={'documents':[{'start_page':1,'end_page':1,'document_type':'入院记录'},
                           {'start_page':1,'end_page':1,'document_type':'查房记录'},
                           {'start_page':2,'end_page':2,'document_type':'检验报告'}]}
        self.assertEqual(m4.policy_b_page_types(snap)[1],'正文（混合文书）')
        report=gold(0,page=2,name='钾',result='4');report['entry']['certainty']='uncertain'
        body=gold(0,page=1,name='钾',result='4')
        kept,stats=m4.lab_policy_b([report,body],m4.policy_b_page_types(snap))
        self.assertEqual(len(kept),2)
        self.assertEqual(stats['original_already_present'],0)
        report['entry']['certainty']='clear'
        body['fields']['report_time']='2026-01-01'
        self.assertEqual(len(m4.lab_policy_b([report,body],m4.policy_b_page_types(snap))[0]),2)

