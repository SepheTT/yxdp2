"""Fictional prose candidates; full gate, conflict, ownership and publication."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from app.services import patient_record_facts as f
from app.services.patient_record_fact_prose_labs import binding
from tests.unit.test_patient_record_facts_round2 import atom, response
from tests.unit.test_patient_record_facts import META


class ProseLabTests(unittest.TestCase):
    def run_candidate(self, text, fields=None, *, change=None, status='needs_review', retry=None):
        a=atom(text,0)
        if change:a.update(change)
        fields=fields or {'name':'WBC','result':'06.20','unit':'×10^9/L'}
        answer=response([dict(ref='u1',dimension='lab_result',fields=fields)])
        answer[status]=['u1']
        calls=[]
        def call(*args):
            calls.append(args[0])
            return copy.deepcopy(retry if len(calls)>1 and retry is not None else answer),META
        work={'kind':'text','work_index':0,'atoms':[a]}
        r=f.advance(work,{},'v',{},call,_task=f.FACT_EXTRACT_TASK)
        entries=f.revalidate_result(work,r)
        return a,r,entries

    def test_delivered_numeric_conflict_retains_precision_and_review_gap(self):
        a,r,entries=self.run_candidate('血常规：WBC06.20×10^9/L，钾4.00mmol/L。')
        self.assertEqual(len(entries),1)
        fact=entries[0][1]
        self.assertEqual(fact['fields'],{'name':'WBC','result':'06.20','unit':'×10^9/L'})
        self.assertEqual(fact['quality'],'needs_review')
        self.assertEqual(r['outcomes'][0]['reason_code'],'COVERAGE_INVALID')
        self.assertEqual(r['outcomes'][0]['status'],'needs_review')
        for k,s in fact['prose_lab_binding'].items():
            self.assertEqual(a['text'][s['start']:s['end']],fact['fields'][k])
        self.assertFalse(any(x['fields']['name']=='钾' for x in r['facts']))

    def test_whitespace_and_comparator_are_kept_as_source_slices(self):
        _,r,_=self.run_candidate('化验：WBC\n< 0.50\ng/L。',
            {'name':'WBC','result':'<0.50','unit':'g/L'})
        self.assertEqual(r['facts'][0]['fields']['result'],'< 0.50')
        self.assertEqual(r['facts'][0]['quality'],'needs_review')

    def test_no_unit_does_not_invent_unit(self):
        _,r,_=self.run_candidate('化验：WBC06.20。',{'name':'WBC','result':'06.20'})
        self.assertEqual(r['facts'][0]['fields'],{'name':'WBC','result':'06.20'})

    def test_reference_plan_history_and_arbitrary_numeric_context_declined(self):
        for text in ('参考血常规：WBC06.20×10^9/L。','计划查血常规：WBC06.20×10^9/L。',
                     '既往血常规：WBC06.20×10^9/L。','外院血常规：WBC06.20×10^9/L。',
                     '血常规：WBC06.20×10^9/L为目标值。','血常规：WBC06.20×10^9/L参考范围。',
                     '剂量：WBC06.20×10^9/L。','血常规：WBC06.20-08.00×10^9/L。',
                     '血常规：WBC06.20×10^9/L，WBC06.20×10^9/L。',
                     '血常规：WBC06.20mmol/L。'):
            with self.subTest(text=text):
                _,r,_=self.run_candidate(text)
                self.assertFalse(r['facts'])
                self.assertFalse(any(x['quality']=='confirmed' for x in r['facts']))

    def test_failed_no_fact_and_non_native_are_not_promoted(self):
        for status in ('failed','no_fact'):
            _,r,_=self.run_candidate('血常规：WBC06.20×10^9/L。',status=status)
            self.assertFalse(r['facts'])
        for change in ({'method':'ocr'},{'structure_defect':True},{'document_type':'检验报告'},
                       {'row_no':1},{'table_id':'table'},{'quality':{'page_grade':'识别失败'}}):
            _,r,_=self.run_candidate('血常规：WBC06.20×10^9/L。',change=change)
            self.assertFalse(r['facts'])

    def test_retry_cannot_override_host_raw_value_or_clear_conflict(self):
        retry=response([dict(ref='u1',dimension='lab_result',fields={'name':'WBC','result':'4.00','unit':'mmol/L'})])
        _,r,_=self.run_candidate('血常规：WBC06.20×10^9/L，钾4.00mmol/L。',retry=retry)
        self.assertEqual(len(r['facts']),1)
        self.assertEqual(r['facts'][0]['fields']['result'],'06.20')
        self.assertEqual(r['outcomes'][0]['reason_code'],'COVERAGE_INVALID')
        _,r,_=self.run_candidate('血常规：WBC06.20×10^9/L。',retry=response(no_fact=['u1']))
        self.assertEqual(len(r['facts']),1)
        self.assertEqual(r['outcomes'][0]['status'],'needs_review')

    def test_other_valid_retry_candidate_survives_as_review(self):
        retry=response([dict(ref='u1',dimension='lab_result',fields={'name':'钾','result':'4.00','unit':'mmol/L'})])
        _,r,_=self.run_candidate('血常规：WBC06.20×10^9/L，钾4.00mmol/L。',retry=retry)
        self.assertCountEqual([x['fields']['name'] for x in r['facts']],['WBC','钾'])
        # The sibling follows the pre-existing retry semantics, not host qualification.
        self.assertEqual(next(x for x in r['facts'] if x['fields']['name']=='WBC')['quality'],'needs_review')

    def test_explicit_list_date_only_and_new_event_terminates_sharing(self):
        fields={'name':'WBC','result':'06.20','unit':'×10^9/L','report_time':'2020-01-02'}
        _,r,_=self.run_candidate('2020-01-02血常规：WBC06.20×10^9/L。',fields)
        self.assertEqual(r['facts'][0]['fields']['report_time'],'2020-01-02')
        for text in ('2020-01-02入院，血常规：WBC06.20×10^9/L。',
                     '2020-01-02血常规正常。复查血常规：WBC06.20×10^9/L。',
                     '2020-01-02血常规正常，2020-01-03复查血常规：WBC06.20×10^9/L。'):
            _,r,_=self.run_candidate(text,fields)
            self.assertNotIn('report_time',r['facts'][0]['fields'])
            self.assertEqual(r['facts'][0]['quality'],'needs_review')

    def test_publication_rejects_binding_or_value_tampering(self):
        a,r,_=self.run_candidate('血常规：WBC06.20×10^9/L，钾4.00mmol/L。')
        for key in ('binding','value','source','quality'):
            bad=copy.deepcopy(r['facts'][0])
            if key=='binding':bad['prose_lab_binding']['result']['start']+=1
            if key=='value':bad['fields']['result']='4.00';bad['sources'][0]['field_spans']['result']='4.00'
            if key=='source':bad['sources'][0]['unit_id']='other'
            if key=='quality':bad['quality']='confirmed'
            with self.assertRaises(ValueError):f.revalidate_stored_fact(bad,{a['atom_id']:a})

    def test_numeric_substring_and_foreign_name_are_not_bound(self):
        for text in ('血常规：XWBC06.20×10^9/L。','血常规：WBC106.20×10^9/L。'):
            self.assertIsNone(binding({'name':'WBC','result':'06.20','unit':'×10^9/L'},atom(text,0)))
        a=atom('血常规：WBC06.20×10^9/L。',0)
        for fields in ({'name':'WBC','result':None},{'name':None,'result':'06.20'},
                       {'name':'WBC','result':'06.20','unit':3}):
            self.assertIsNone(binding(fields,a))

    def test_printed_count_unit_and_flag_have_local_physical_owner(self):
        a=atom('淋巴细胞亚群：项目甲8个/μl↑，\n项目乙9个/μl↑。',0)
        a['joined_sources']=[{'unit_id':'b0','full_text':'淋巴细胞亚群：项目甲8个/μl↑，',
                             'source':{'method':'text_layer'},'coordinates':{'bbox':[10,10,500,20]}},
                            {'unit_id':'b1','full_text':'项目乙9个/μl↑。',
                             'source':{'method':'text_layer'},'coordinates':{'bbox':[10,24,500,34]}}]
        answer=response([dict(ref='u1',dimension='lab_result',fields={'name':'项目乙','result':'9','unit':'个/μl'})])
        answer['needs_review']=['u1']
        work={'kind':'text','work_index':0,'atoms':[a]}
        r=f.advance(work,{},'v',{},lambda *args:(copy.deepcopy(answer),META),_task=f.FACT_EXTRACT_TASK)
        entries=f.revalidate_result(work,r)
        self.assertEqual(len(entries),1)
        fact=entries[0][1]
        self.assertEqual([s['unit_id'] for s in fact['sources']],['b1'])
        self.assertEqual(fact['fields'],{'name':'项目乙','result':'9','unit':'个/μl','abnormal_flag':'↑'})
        self.assertEqual(fact['quality'],'needs_review')
        bad=copy.deepcopy(fact)
        bad['sources'][0]['unit_id']='b0';bad['source']['unit_id']='b0'
        with self.assertRaises(ValueError):f.revalidate_stored_fact(bad,{a['atom_id']:a})

    def test_grouped_observation_conflict_stays_a_dimension_gap(self):
        a=atom('血常规：WBC06.20×10^9/L。',0)
        answer=response([dict(ref='u1',dimension='lab_result',fields={'name':'WBC','result':'06.20','unit':'×10^9/L'})])
        answer['needs_review']=['u1']
        def call(task,*args):
            dims=dict(f.FACT_GROUPS).get(task,())
            return copy.deepcopy(answer if 'lab_result' in dims else response(no_fact=['u1'])),META
        r=f.advance({'kind':'text','work_index':0,'atoms':[a]},{},'v',{},call)
        self.assertEqual(len(r['facts']),1)
        self.assertTrue(any('lab_result' in g['dimensions'] and g['reason_code']=='COVERAGE_INVALID'
                            for g in r['outcomes'][0]['dimension_gaps']))

    def test_duplicate_optional_field_proposals_have_one_occurrence_owner(self):
        a=atom('血常规：WBC06.20×10^9/L。',0)
        partial={'name':'WBC','result':'06.20'}
        full={**partial,'unit':'×10^9/L'}
        for fields in ([partial,full],[full,partial]):
            answer=response([dict(ref='u1',dimension='lab_result',fields=x) for x in fields])
            answer['needs_review']=['u1']
            r=f.advance({'kind':'text','work_index':0,'atoms':[a]},{},'v',{},
                        lambda *args:(copy.deepcopy(answer),META),_task=f.FACT_EXTRACT_TASK)
            self.assertEqual(len(r['facts']),1)
            self.assertEqual(r['facts'][0]['fields'],full)

    def test_conflicting_qualitative_sibling_does_not_get_promoted(self):
        a=atom('血常规：WBC06.20×10^9/L，项目乙阴性。',0)
        answer=response([dict(ref='u1',dimension='lab_result',fields={'name':'WBC','result':'06.20','unit':'×10^9/L'}),
                         dict(ref='u1',dimension='lab_result',fields={'name':'项目乙','result':'阴性'})])
        answer['needs_review']=['u1']
        r=f.advance({'kind':'text','work_index':0,'atoms':[a]},{},'v',{},
                    lambda *args:(copy.deepcopy(answer),META),_task=f.FACT_EXTRACT_TASK)
        self.assertEqual([x['fields']['name'] for x in r['facts']],['WBC'])


if __name__=='__main__':unittest.main()
