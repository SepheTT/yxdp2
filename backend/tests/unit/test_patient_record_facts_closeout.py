"""M4 closeout: context-only headings and administration suffixes remain literal."""
import copy
import unittest
from app.services import patient_record_facts as f
from tests.unit.test_patient_record_facts import META, unit, snapshot


class CloseoutTests(unittest.TestCase):
    def extract(self, facts, status='no_fact', heading='初步诊断'):
        units=[unit(heading), {**unit('肺炎'), 'unit_id':'other','order_index':1}]
        work=f.build_work(snapshot(units))[0]
        def call(*args):
            return {'facts':copy.deepcopy(facts), 'no_fact':['u1'] if status=='no_fact' else [],
                    'failed':['u1'] if status=='failed' else [],'needs_review':[]},META
        return f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[0][0]),work

    def test_classification_heading_is_context_not_evidence(self):
        result,work=self.extract([{'ref':'u2','dimension':'diagnosis','fields':{'name':'肺炎','category':'入院'},
                                  'additional_sources':[{'ref':'u1'}]}])
        self.assertEqual(len(result['facts']),1)
        fact=result['facts'][0]
        self.assertEqual(fact['fields']['category'],'入院')
        self.assertEqual({s['unit_id'] for s in fact['sources']},{'other'})
        f.revalidate_stored_fact(fact,{a['atom_id']:a for a in work['atoms']})

    def test_actual_value_source_conflict_still_fails(self):
        result,_=self.extract([{'ref':'u2','dimension':'diagnosis','fields':{'name':'肺炎','code':'J18'},
                               'additional_sources':[{'ref':'u1'}]}],heading='J18')
        self.assertFalse(result['facts'])

    def test_primary_no_fact_and_failed_context_still_fail(self):
        for facts,status in [([{'ref':'u1','dimension':'diagnosis','fields':{'name':'初步诊断'}}],'no_fact'),
                              ([{'ref':'u2','dimension':'diagnosis','fields':{'name':'肺炎','category':'入院'},
                                 'additional_sources':[{'ref':'u1'}]}],'failed')]:
            result,_=self.extract(facts,status)
            self.assertFalse(result['facts'])

    def test_dose_frequency_route_and_combination_in_one_order_cell(self):
        for name,expected in [
            ('治疗甲 qd',{'name':'治疗甲','frequency':'qd'}),
            ('药物甲 50 ml ┓',{'name':'药物甲','dose':'50','unit':'ml','combination':'┓'}),
            ('药物甲 0.25 g iv\n┛\ndrip qd',{'name':'药物甲','dose':'0.25','unit':'g','frequency':'qd','combination':'┛'}),
            ('药物甲 20 mg iv drip qd ┛',{'name':'药物甲','dose':'20','unit':'mg','route':'iv drip','frequency':'qd','combination':'┛'}),
            ('药物甲 0.125 mg 穴位注\n射 qd',{'name':'药物甲','dose':'0.125','unit':'mg','route':'穴位注\n射','frequency':'qd'}),
            ('药物甲 0.5 ml 涂患处 tid',{'name':'药物甲','dose':'0.5','unit':'ml','route':'涂患处','frequency':'tid'}),
        ]:
            with self.subTest(name=name):
                fields={'name':name}; f.enrich_cells('medication_order',fields)
                for key,value in expected.items():
                    self.assertEqual(f.ws(fields.get(key)),f.ws(value))

    def test_neighbour_dose_strength_and_unknown_suffix_are_not_borrowed(self):
        for name in ('普通饮食','药物甲(50 mg/片)','药物甲 50 mg 未知用法','药物甲 50 mg\n药物乙 10 mg'):
            fields={'name':name};f.enrich_cells('medication_order',fields)
            self.assertNotIn('dose',fields)
            self.assertEqual(fields['name'],name)

    def test_table_source_revalidation_keeps_dose_on_same_row(self):
        rows=[['年月日时分','医嘱内容'],['2026-01-01 12:00','药物甲 20 mg iv drip qd ┛'],
              ['2026-01-02 12:00','普通饮食']]
        u=unit();u.update(unit_type='table',table_rows=[[{'text':x,'col_span':1,'row_span':1} for x in row] for row in rows],
                        full_text='\n'.join(' '.join(row) for row in rows))
        work=f.build_work(snapshot([u]))[0]
        result=f.advance(work,{},'v',{},lambda *args: ({'facts':[],'no_fact':[],'needs_review':[],'failed':[]},META))
        meds=result['facts'];self.assertEqual(len(meds),2)
        self.assertEqual(meds[0]['fields'].get('dose'),'20');self.assertNotIn('dose',meds[1]['fields'])
        for fact in meds:f.revalidate_stored_fact(fact,{a['atom_id']:a for a in work['atoms']})
