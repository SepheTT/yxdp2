"""Fictional nursing grids: direct ownership and unchanged evidence gates."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from unittest.mock import patch
from app.services import patient_record_facts as f
from app.services.patient_record_fact_table_rules import literal_mapping, temperature_header
from tests.unit.test_patient_record_facts import unit, snapshot, no_fact, META


class NursingTemperatureTests(unittest.TestCase):
    def work(self, header, body, *, doc='护理记录', html=None, page=1, uid='table'):
        rows=[header]+body
        u=unit('\n'.join(' '.join(r) for r in rows))
        u.update(unit_id=uid,page_no=page,unit_type='table',table_ref={'raw_structure':
            {'html':html} if html else {'rows':rows}})
        s=snapshot([u]);s['documents'][0]['document_type']=doc
        return f.build_work(s)

    def run_work(self, work, call=None):
        calls=[]
        def model(task, context, *args):
            calls.append(task)
            if call: return call(task,context,*args)
            self.assertNotEqual(task,f.FACT_MAP_TASK)
            return no_fact(context)
        cache={};results=[f.advance(w,cache,'v',{},model) for w in work]
        for w,r in zip(work,results):
            before=copy.deepcopy(r['facts'])
            entries=f.revalidate_result(w,r)
            self.assertEqual(len(entries),len(before))
            for (_,checked),original in zip(entries,before):
                self.assertEqual(checked,original)
        self.assertEqual(f.coverage(work,results)['uncovered'],0)
        return [x for r in results for x in r['facts']],results,calls

    def temperatures(self,facts):
        return [x for x in facts if x['dimension']=='vital_sign' and x['fields']['name']=='体温']

    def test_finite_composite_and_plain_headers_preserve_precision_and_columns(self):
        for header in ('体温','生命体征 体温','体温 T (℃)','体温（°C）','体温℉','体温T（°F）'):
            with self.subTest(header=header):
                work=self.work(['时间',header],[['2020-01-01 08:00','036.80']])
                facts,results,calls=self.run_work(work)
                self.assertEqual(len(facts),1)
                self.assertEqual(calls,[])
                fact=facts[0]
                self.assertEqual(fact['fields']['value'],'036.80')
                self.assertEqual(fact['fields']['time'],'2020-01-01 08:00')
                self.assertEqual(fact['field_columns']['value'],[1])
                self.assertEqual(fact['field_columns']['time'],[0])
                self.assertEqual(fact['field_columns']['name'],[1])
                self.assertEqual(fact['source']['row_no'],1)
                self.assertEqual(fact['quality'],'confirmed' if temperature_header(header) else 'needs_review')

    def test_cell_unit_and_reordered_columns(self):
        facts,_,calls=self.run_work(self.work(['体温','时间'],[['36.80 ℃','2020-01-01']]))
        self.assertEqual(calls,[])
        self.assertEqual(facts[0]['fields'],{'name':'体温','value':'36.80','time':'2020-01-01','unit':'℃'})
        self.assertEqual(facts[0]['field_columns']['value'],[0])
        self.assertEqual(facts[0]['field_columns']['time'],[1])
        self.assertEqual(facts[0]['field_columns']['unit'],[0])

    def test_no_units_from_adjacent_column_previous_row_or_common_knowledge(self):
        work=self.work(['时间','体温','其他'],[['2020-01-01','36.80℃',''],['2020-01-02','36.80','℃']])
        facts,results,_=self.run_work(work)
        temps=self.temperatures(facts)
        self.assertEqual(len(temps),2)
        self.assertEqual(temps[0]['fields']['unit'],'℃')
        self.assertNotIn('unit',temps[1]['fields'])
        self.assertEqual(temps[1]['quality'],'needs_review')
        self.assertEqual(results[0]['outcomes'][2]['status'],'needs_review')

    def test_missing_and_partial_time_never_fills_year_or_confirms(self):
        for time in ('','/','01-02 08:00'):
            facts,results,_=self.run_work(self.work(['时间','体温℃'],[[time,'36.80']]))
            self.assertEqual(facts[0]['quality'],'needs_review')
            self.assertEqual(facts[0]['fields'].get('time'),time if time=='01-02 08:00' else None)
            self.assertNotIn('time',facts[0]['normalized'])
            self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')

    def test_ambiguous_or_unknown_axes_not_eligible(self):
        for header in (['时间','体温','体温℃'],['时间','体温','腋温'],['时间','体温','T'],
                       ['时间','T℃'],['时间','体温未知'],['时间','腋温'],
                       ['时间','体温','日期时间'],['日期','体温'],['时间','体温口温肛温']):
            self.assertIsNone(literal_mapping(header,'护理记录'),header)
        self.assertIsNone(literal_mapping(['时间','生命体征体温'],'麻醉记录'))

    def test_empty_and_placeholder_cells_are_explicit_no_fact(self):
        facts,results,calls=self.run_work(self.work(['时间','体温℃'],[['2020-01-01',v] for v in ('','/','—')]))
        self.assertEqual(facts,[])
        self.assertEqual(calls,[])
        self.assertTrue(all(o['status']=='no_fact' for o in results[0]['outcomes']))

    def test_nonempty_unreadable_or_conflicting_units_keep_review_receipts(self):
        for value in ('36.8 37.0','约36.8','未测','36.8℉'):
            facts,results,calls=self.run_work(self.work(['时间','体温℃'],[['2020-01-01',value]]))
            self.assertEqual(self.temperatures(facts),[])
            self.assertTrue(calls)
            self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')

    def test_multilevel_label_expands_only_header(self):
        html='<table><tr><th rowspan="2">时间</th><th rowspan="2">心率</th><th colspan="1">生命体征</th></tr><tr><th>体温℃</th></tr><tr><td>2020-01-01</td><td>80</td><td>36.80</td></tr></table>'
        facts,_,_=self.run_work(self.work([],[],html=html))
        temp=self.temperatures(facts)[0]
        self.assertEqual(temp['source']['row_no'],2)
        self.assertEqual(temp['field_columns']['value'],[2])
        self.assertEqual(temp['fields']['unit'],'℃')

    def test_row_and_column_merged_measurements_never_copy(self):
        for span in ('rowspan="2"','colspan="2"'):
            html='<table><tr><th>时间</th><th>体温℃</th><th>其他</th></tr><tr><td>2020-01-01</td><td '+span+'>36.8</td>'+('' if 'colspan' in span else '<td></td>')+'</tr><tr><td>2020-01-02</td>'+('' if 'rowspan' in span else '<td>37.0</td>')+'<td></td></tr></table>'
            facts,results,_=self.run_work(self.work([],[],html=html))
            self.assertFalse(any(x['source']['row_no']==1 for x in self.temperatures(facts)))
            self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')

    def test_same_value_different_times_and_pages_remain_distinct(self):
        works=self.work(['时间','体温℃'],[['2020-01-01','36.80'],['2020-01-02','36.80']])
        works+=self.work(['时间','体温℃'],[['2020-01-01','36.80']],page=2,uid='table2')
        for i,w in enumerate(works): w['work_index']=i
        facts,_,_=self.run_work(works)
        self.assertEqual(len(facts),3)
        self.assertEqual(len({x['fact_id'] for x in facts}),3)

    def test_ocr_reference_never_replaces_selected_values(self):
        work=self.work(['时间','体温℃'],[['2020-01-01','36.80']])
        # This source contains only a reference grid, not authoritative rows.
        u=unit('selected unreadable text');u.update(unit_type='table',table_rows=[
            [{'text':x,'row_span':1,'col_span':1} for x in r] for r in [['时间','体温℃'],['2020-01-01','99.99']]],
            table_ref={'ocr_structure_reference':{'rows':[['时间','体温℃'],['2020-01-01','99.99']]}})
        s=snapshot([u]);s['documents'][0]['document_type']='护理记录'
        work=f.build_work(s)
        self.assertTrue(all(w['kind']=='text' for w in work))
        def model(task,context,*args): return no_fact(context)
        facts,_,_=self.run_work(work,model)
        self.assertEqual(self.temperatures(facts),[])

    def test_model_duplicate_or_overwrite_cannot_own_direct_series(self):
        for name,value in (('体温','36.80'),('体温','39.00'),('体温(℃)','36.80')):
            def model(task,context,*args):
                u=context['units'][0]
                return {'facts':[{'ref':u['ref'],'dimension':'vital_sign','fields':
                    {'name':name,'value':value,'unit':'℃','time':'2020-01-01'}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META
            # All duplicate fields appear in unknown columns, defeating a
            # substring-only supplement filter. Ownership must still reject it.
            work=self.work(['时间','体温','其他'],[['2020-01-01','36.80',name+' '+value+' ℃ 2020-01-01']])
            facts,results,_=self.run_work(work,model)
            self.assertEqual(len(facts),1)
            self.assertEqual(facts[0]['fields']['value'],'36.80')
            self.assertNotIn('unit',facts[0]['fields'])
            self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')

    def test_unreadable_temperature_keeps_other_direct_fact_and_semantic_input(self):
        seen=[]
        def model(task,context,*args):
            seen.extend(u['text'] for u in context['units'])
            return no_fact(context)
        facts,results,_=self.run_work(self.work(['时间','体温','心率'],[['2020-01-01','待核对','80']]),model)
        self.assertEqual([x['fields']['name'] for x in facts],['心率'])
        self.assertIn('待核对',seen)
        self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')

    def test_field_not_in_excerpt_and_publication_still_reject_forgery(self):
        work=self.work(['时间','体温'],[['2020-01-01','36.80']])
        facts,results,_=self.run_work(work)
        bad=copy.deepcopy(facts[0]);bad['fields']['unit']='℃'
        bad['source']['field_spans']['unit']='℃';bad['sources'][0]['field_spans']['unit']='℃'
        with self.assertRaisesRegex(ValueError,'FIELD_NOT_IN_EXCERPT'):
            f.revalidate_stored_fact(bad,{a['atom_id']:a for a in work[0]['atoms']})
        bad=copy.deepcopy(facts[0]);bad['source']['page_no']=2;bad['sources'][0]['page_no']=2
        self.assertEqual(f.revalidate_result(work[0],{**results[0],'facts':[bad]}),[])

    def test_semantic_failure_cannot_discard_direct_temperature(self):
        def model(*args): raise ValueError('REPLAY_MISSING')
        facts,results,_=self.run_work(self.work(['时间','体温','其他'],[['2020-01-01','36.80','未识别观察']]),model)
        self.assertEqual(len(facts),1)
        self.assertEqual(facts[0]['fields']['value'],'36.80')
        self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')

    def test_recovery_cannot_duplicate_or_overwrite_direct_temperature(self):
        calls=[]
        def model(task,context,*args):
            calls.append(task)
            u=context['units'][0]
            fields=({'name':'不可核实诊断'} if len(calls)==1 else {'name':'体温','value':'39.00'})
            return {'facts':[{'ref':u['ref'],'dimension':'diagnosis' if len(calls)==1 else 'vital_sign',
                'fields':fields}], 'no_fact':[],'needs_review':[],'failed':[]},META
        # Inject a candidate after supplement filtering to trigger the normal
        # source-gate recovery. The later model still cannot own the series.
        work=self.work(['时间','体温','其他'],[['2020-01-01','36.80','39.00']])
        original=f._table
        def table(*args,**kwargs):
            data=original(*args,**kwargs);a=work[0]['atoms'][1]
            data['facts'].append(dict(atom_id=a['atom_id'],unit_id=a['unit_id'],page_no=a['page_no'],row_no=1,
                dimension='diagnosis',fields={'name':'不可核实诊断'},field_spans={'name':'不可核实诊断'},excerpt=a['text']))
            return data
        with patch.object(f,'_table',table):
            facts,results,_=self.run_work(work,model)
        self.assertGreaterEqual(len(calls),2)
        self.assertEqual(len(self.temperatures(facts)),1)
        self.assertEqual(self.temperatures(facts)[0]['fields']['value'],'36.80')

    def test_model_mapping_cannot_authorize_ambiguous_temperature_axis(self):
        def model(task,context,*args):
            if task==f.FACT_MAP_TASK:
                return {'series':[{'dimension':'vital_sign','columns':{'time':0,'value':1},
                    'constants':{'name':'体温','unit':'℃'}}], 'ignored_columns':[], 'semantic_columns':[2]},META
            return no_fact(context)
        facts,results,calls=self.run_work(self.work(['时间','体温℃','体温℃'],[['2020-01-01','36.80','37.00']]),model)
        self.assertEqual(facts,[])
        self.assertEqual(calls[0],f.FACT_MAP_TASK)
        self.assertEqual(results[0]['outcomes'][1]['status'],'needs_review')
