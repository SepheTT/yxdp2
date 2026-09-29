"""Source-backed aggregate expansion. No model, database, or sample-specific runtime rule."""
from tests.support.patient_record_real_fixture import resolve_real_fixture, LazyRealJSON
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from pathlib import Path
from app.services import patient_record_facts as f
from tests.unit.test_patient_record_facts import META
from tests.unit.test_patient_record_facts_fix11 import atom

FIXTURE=LazyRealJSON('patient_record_facts/fix12/aggregates.json')

class Fix12Tests(unittest.TestCase):
    def run_fact(self,a,dim,fields,**extra):
        calls=[]
        def call(task,ctx,*args):
            calls.append(task)
            return {'facts':[{'ref':'u1','dimension':dim,'fields':copy.deepcopy(fields),**extra.get('item',{})}],
                    'no_fact':extra.get('no_fact',[]),'needs_review':extra.get('needs_review',[]),'failed':extra.get('failed',[])},META
        result=f.advance({'work_index':0,'kind':'text','atoms':[a]},{},'v',{},call,_task=f.FACT_GROUPS[2 if dim=='basic_info' else 1][0])
        for fact in result['facts']:
            self.assertEqual(f.revalidate_stored_fact(fact,{a['atom_id']:a})['fact_id'],fact['fact_id'])
        return result['facts'],calls

    def matrix(self):
        row=FIXTURE['matrix'];a=atom(' '.join(row['cells']));a.update(row_no=1,table_id='t',
            cells=copy.deepcopy(row['cells']),header_columns=copy.deepcopy(row['header']),header_text=' '.join(row['header']),
            source_text=' '.join(row['header'])+'\n'+' '.join(row['cells']),structure_defect=True)
        return a,copy.deepcopy(row['fields'])

    def test_real_matrix_has_four_exact_cells_and_keeps_parent(self):
        a,fields=self.matrix();facts,calls=self.run_fact(a,'basic_info',fields)
        self.assertEqual(len(facts),5);self.assertEqual(len(calls),1)
        self.assertEqual(facts[0]['fields'],fields)
        children=facts[1:]
        self.assertEqual({tuple(x['field_columns']['value']) for x in children},{(1,),(3,),(4,),(5,)})
        self.assertEqual({x['fields']['name'] for x in children},{'纱布（手术开始前）','纱布（关闭体腔前）','纱布（关闭体腔后）','纱布（缝合皮肤后）'})
        self.assertTrue(all(x['fields']['value']=='5' and x['quality']=='needs_review' and x['source']['row_no']==1 for x in children))

    def test_matrix_not_bound_to_item_names_pages_or_column_group(self):
        a,_=self.matrix();a['cells']=['']*6+['其他材料','7','','8','8','8'];a['page_no']=9
        a['text']=' '.join(a['cells']);a['source_text']=a['header_text']+'\n'+a['text']
        facts,_=self.run_fact(a,'basic_info',{'name':'其他材料','value':'7  8 8 8'})
        self.assertEqual(len(facts),5)
        self.assertEqual({tuple(x['field_columns']['value']) for x in facts[1:]},{(7,),(9,),(10,),(11,)})

    def test_matrix_wrong_aggregate_or_ambiguous_header_does_not_expand(self):
        for change in ['value','header','duplicate_name','noninteger']:
            a,fields=self.matrix()
            if change=='value':fields['value']='5 5'
            if change=='header':a['header_columns'][4]=a['header_columns'][3]
            if change=='duplicate_name':a['cells'][6]='纱布'
            if change=='noninteger':a['cells'][3]='疑似5'
            facts,_=self.run_fact(a,'basic_info',fields)
            self.assertLessEqual(len(facts),1)

    def test_matrix_publication_rejects_wrong_phase_column_even_equal_values(self):
        a,fields=self.matrix();facts,_=self.run_fact(a,'basic_info',fields)
        self.assertGreater(len(facts),1)
        child=copy.deepcopy(facts[1]);child['field_columns']['value']=[3]
        with self.assertRaises(ValueError):f.revalidate_stored_fact(child,{a['atom_id']:a})
        child=copy.deepcopy(facts[1]);child['fields']['name']='纱布（不存在的时点）'
        with self.assertRaises(ValueError):f.revalidate_stored_fact(child,{a['atom_id']:a})

    def test_real_shared_result_lists_expand_and_keep_parent(self):
        for row in FIXTURE['labs']:
            with self.subTest(row=row['fields']['name']):
                facts,calls=self.run_fact(atom(row['text']),'lab_result',row['fields'])
                self.assertEqual(len(facts),row['count']+1);self.assertEqual(len(calls),1)
                self.assertEqual(facts[0]['fields'],row['fields'])
                self.assertEqual({x['fields']['name'] for x in facts[1:]},set(row['fields']['name'].split('、')))
                self.assertTrue(all(x['fields']['result']=='正常' for x in facts[1:]))

    def test_shared_negative_result_stays_negative_and_quality_stays_review(self):
        facts,_=self.run_fact(atom('甲项、乙项：均阴性。'),'lab_result',{'name':'甲项、乙项','result':'均阴性'},item={'uncertain':True})
        self.assertEqual(len(facts),3)
        self.assertTrue(all(x['fields']['result']=='阴性' and x['quality']=='needs_review' for x in facts[1:]))

    def test_not_all_and_uncertain_scope_never_become_shared_assertion(self):
        for text,result in [('甲项、乙项：不均正常。','正常'),('甲项、乙项：分别正常、异常。','正常'),
                            ('甲项、乙项：部分正常。','正常'),('考虑甲项、乙项：均正常。','均正常'),
                            ('未证实甲项、乙项：均正常。','均正常'),('甲项、乙项：均可能正常。','正常')]:
            with self.subTest(text=text):
                facts,_=self.run_fact(atom(text),'lab_result',{'name':'甲项、乙项','result':result})
                self.assertLessEqual(len(facts),1)

    def test_failed_or_conflicting_model_receipt_cannot_be_repaired(self):
        row=FIXTURE['labs'][0]
        for status in ['failed','no_fact','needs_review']:
            facts,_=self.run_fact(atom(row['text']),'lab_result',row['fields'],**{status:['u1']})
            self.assertEqual(facts,[])

    def test_nonliteral_parent_never_seeds_children(self):
        facts,_=self.run_fact(atom('甲项、乙项：均正常。'),'lab_result',{'name':'甲项、乙项','result':'阳性'})
        self.assertEqual(facts,[])

    def test_shared_result_does_not_distribute_units_or_reference_ranges(self):
        a=atom('甲项、乙项：均正常。单位：mg/L；参考范围：0-5。')
        facts,_=self.run_fact(a,'lab_result',{'name':'甲项、乙项','result':'均正常','unit':'mg/L','reference_range':'0-5'})
        self.assertEqual(len(facts),3)
        self.assertTrue(all(set(x['fields'])=={'name','result'} for x in facts[1:]))

    def test_shared_metadata_is_bound_to_existing_sources(self):
        a=atom('2020-01-02 检验：甲项、乙项：均正常。')
        facts,_=self.run_fact(a,'lab_result',{'name':'甲项、乙项','result':'均正常','report_time':'2020-01-02'})
        self.assertEqual(len(facts),3)
        self.assertTrue(all(x['fields']['report_time']=='2020-01-02' for x in facts[1:]))

    def test_duplicate_names_or_repeated_conflicting_lists_are_not_expanded(self):
        for text,name in [('甲项、甲项：均正常。','甲项、甲项'),('甲项、乙项：均正常。复查甲项、乙项：均阳性。','甲项、乙项')]:
            facts,_=self.run_fact(atom(text),'lab_result',{'name':name,'result':'均正常'})
            self.assertEqual(len(facts),1)

    def test_wrapped_shared_list_keeps_exact_result_location_and_uncertainty(self):
        # Native PDF line wraps from the same real list; a previous normal
        # result must not become the evidence for this later list.
        pieces=['其他项目：正常；血生化、血', '沉、PCT、支原体抗体：均正常。']
        a=atom('\n'.join(pieces));a['joined_sources']=[dict(unit_id='b'+str(i),full_text=t,coordinates={},quality={}) for i,t in enumerate(pieces)]
        facts,_=self.run_fact(a,'lab_result',{'name':'血生化、血沉、PCT、支原体抗体','result':'均正常'},item={'combination_unclear':True})
        self.assertEqual(len(facts),5)
        for child in facts[1:]:
            self.assertTrue(child['combination_unclear'])
            self.assertEqual(child['quality'],'needs_review')
            self.assertEqual([s['unit_id'] for s in child['sources'] if 'result' in s['field_spans']],['b1'])
        blood=next(x for x in facts[1:] if x['fields']['name']=='血沉')
        self.assertEqual([s['field_spans']['name'] for s in blood['sources'] if 'name' in s['field_spans']],['血','沉'])
