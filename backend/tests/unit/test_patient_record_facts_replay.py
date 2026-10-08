"""Actual selected M2 units and frozen offline outputs, without patient identity fixtures."""
from tests.support.patient_record_real_fixture import resolve_real_fixture, LazyRealJSON
from tests.support.real_recording import require_real_recording
from tests.support import test_env  # noqa: F401
import json
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from app.services import patient_record_pages as pages
from app.services import patient_record_facts as f
from app.services import patient_record_structure as structure
from app.services.patient_record_processing import content_units
from app.services.patient_record_reading import page_reading_view
from tests.unit.test_patient_record_pages import sample, FIXTURES, policy
from tests.unit.test_patient_record_structure import semantic_double
from tests.unit.test_patient_record_facts import META

FIXED=LazyRealJSON('patient_record_facts/structured_outputs.json')

def no_fact(context):
    return {'facts':[],'no_fact':[u['ref'] for u in context['units']],
            'needs_review':[],'failed':[]},META

class FactReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples={}; cls.snapshots={}
        with patch('httpx.Client.post',side_effect=AssertionError('network forbidden')):
            for n in (1,2,3):
                with patch.object(pages,'parse_ocr_batch',side_effect=pages.ReplayOCR(require_real_recording(FIXTURES / f's{n}_mineru_table_first.json'))):
                    result=pages.parse_patient_record(sample(n),policy=policy())
                cls.samples[n]=result
                raw=[(asdict(p),content_units(p)) for p in result.pages]
                units,roles=structure.reading_input(raw)
                state=structure.initial_state(units,roles)
                while not state.get('complete'): state=structure.advance(state,units,'replay',{},semantic_double)
                docs=[{**doc,'document_id':'s:'+str(i)} for i,doc in enumerate(state['nodes'])]
                cls.snapshots[n]={'units':[u for transcript,us in raw for u in page_reading_view(transcript,us)['units']],
                                  'documents':docs,'failed_pages':[]}

    def test_all_three_samples_exact_unit_and_row_coverage(self):
        for n,snapshot in self.snapshots.items():
            with self.subTest(sample=n):
                work=f.build_work(snapshot)
                ids=[uid for w in work for a in w['atoms'] for uid in a.get('owned_unit_ids',[a['unit_id']])]
                self.assertEqual(set(ids),{u['unit_id'] for u in snapshot['units']})
                expected=sum(len(f.rows_for(u)) or 1 for u in snapshot['units'] if u['unit_type']=='table')
                actual=sum(a['row_no'] is not None for w in work for a in w['atoms'])
                self.assertGreater(actual,0)
                # Every nonempty raw table's original rows survive, including defective structures.
                for u in snapshot['units']:
                    rows=f.rows_for(u) if u['unit_type']=='table' else []
                    if rows:
                        atoms = [a for w in work for a in w['atoms'] if a['unit_id'] == u['unit_id']]
                        if any('cell_index' in a for a in atoms):
                            self.assertEqual([(a['row_no'], a['cell_index']) for a in atoms],
                                             [(r, c) for r, row in enumerate(rows) for c in range(len(row))])
                        else:
                            self.assertEqual([a['row_no'] for a in atoms], list(range(len(rows))))
                def recorded(task,context,*args):
                    return ({'series':[]},META) if task==f.FACT_MAP_TASK else no_fact(context)
                results=[f.advance(w,{},'v',{},recorded) for w in work]
                coverage=f.coverage(work,results)
                self.assertEqual(coverage['uncovered'],0)
                self.assertEqual(set(coverage['units']),set(ids))

    def test_scan_orders_40_46_and_electronic_orders_rule_values(self):
        resolve_real_fixture('patient_record_facts/structured_outputs.json')
        for n,numbers in ((1,[28]),(3,list(range(40,47)))):
            snapshot={**self.snapshots[n],'units':[u for u in self.snapshots[n]['units'] if u['page_no'] in numbers]}
            work=f.build_work(snapshot); cache={}; calls=[]; collected=[]
            def recorded(task,context,*args):
                if task!=f.FACT_MAP_TASK: return no_fact(context)
                calls.append(task)
                key='electronic_order' if n==1 else 'long_order' if any('停止' in h for h in context['header']) else 'temporary_order'
                return FIXED[key],META
            for w in work:
                result=f.advance(w,cache,'v',{},recorded); collected+=result['facts']
                if w['kind']=='table':
                    for fact in result['facts']:
                        a=next(a for a in w['atoms'] if a['atom_id']==fact['atom_id'])
                        raw_name=a['cells'][2 if n==1 else 1]
                        self.assertIn(fact['fields']['name'],raw_name)
                        self.assertIn(raw_name,fact['source']['excerpt'])
                        for key in ('dose','unit','route','frequency'):
                            if key in fact['fields']: self.assertIn(fact['fields'][key],a['text'])
            self.assertTrue(collected)
            self.assertEqual({x['source']['page_no'] for x in collected},set(numbers))
            self.assertLessEqual(len(calls),2)
            if n==3: self.assertTrue(any('氯化钾' in x['fields']['name'] for x in collected))

    def test_scan_lab_numeric_values_are_copied(self):
        resolve_real_fixture('patient_record_facts/structured_outputs.json')
        snapshot={**self.snapshots[3],'units':[u for u in self.snapshots[3]['units'] if u['page_no']==39]}
        work=f.build_work(snapshot)
        def recorded(task,context,*args): return (FIXED['lab_double'],META) if task==f.FACT_MAP_TASK else no_fact(context)
        # The same lab page also yields basic-info facts (name/value). Only
        # lab_result facts have the numeric result contract checked here.
        facts=[x for w in work for x in f.advance(w,{},'v',{},recorded)['facts']
               if x['dimension']=='lab_result']
        self.assertTrue(any(x['fields']['result']=='58.80' and x['fields']['unit']=='U/L' for x in facts))
        self.assertTrue(any(x['fields']['result']=='133.20' and x['fields'].get('abnormal_flag')=='↓' for x in facts))

    def test_electronic_lab_separate_blocks_keep_each_source(self):
        snap={**self.snapshots[1],'units':[u for u in self.snapshots[1]['units'] if u['page_no']==24]}
        work=f.build_work(snap)
        target=next(w for w in work if any(a['unit_id']=='24:blocks:30' for a in w['atoms']))
        atoms={a['unit_id']:a for a in target['atoms']}
        name=atoms['24:blocks:30']; result=atoms['24:blocks:33']
        self.assertEqual(name['text'],'★*白细胞计数'); self.assertEqual(result['text'],'7.86')
        candidate={'atom_id':name['atom_id'],'unit_id':name['unit_id'],'page_no':24,'row_no':None,
                   'dimension':'lab_result','excerpt':'★*白细胞计数','fields':{'name':'★*白细胞计数','result':'7.86'},
                   'field_spans':{'name':'★*白细胞计数'},'additional_sources':[{
                       'atom_id':result['atom_id'],'unit_id':result['unit_id'],'page_no':24,'row_no':None,
                       'excerpt':'7.86','field_spans':{'result':'7.86'}}], 'uncertain':True}
        checked=f.validate_fact(candidate,name,{a['atom_id']:a for a in target['atoms']})
        self.assertEqual(len(checked['sources']),2); self.assertEqual(checked['quality'],'needs_review')
        candidate['additional_sources'][0]['unit_id']='fake'
        with self.assertRaisesRegex(ValueError,'SOURCE_MEMBERSHIP_INVALID'): f.validate_fact(candidate,name,{a['atom_id']:a for a in target['atoms']})

    def test_pasted_lab_rows_are_separate_report_scopes(self):
        snap={**self.snapshots[3],'units':[u for u in self.snapshots[3]['units'] if u['page_no'] in (34,36,37)]}
        work=f.build_work(snap)
        for page in (34,36,37):
            atoms=[a for w in work for a in w['atoms'] if a['page_no']==page and a['row_no'] is not None]
            self.assertGreater(len({a['report_group'] for a in atoms}),1)
        self.assertTrue(any('培养无细菌生长' in a['text'] for w in work for a in w['atoms']))

    def test_first_page_identity_and_diagnosis_verbatim(self):
        for n in (1,3):
            snap={**self.snapshots[n],'units':[u for u in self.snapshots[n]['units'] if u['page_no']==1]}
            atoms=[a for w in f.build_work(snap) for a in w['atoms']]
            label,value=('性别','2') if n==1 else ('入院时间','2024年01月02日09时')
            identity=next(a for a in atoms if label in a['text'] and value in a['text'])
            c={'atom_id':identity['atom_id'],'unit_id':identity['unit_id'],'page_no':1,'row_no':identity['row_no'],
               'dimension':'basic_info','excerpt':identity['text'],'fields':{'name':label,'value':value},'field_spans':{'name':label,'value':value}}
            self.assertEqual(f.validate_fact(c,identity)['fields']['value'],value)
            diagnosis=next(a for a in atoms if '血管畸形' in a['text']) if n==1 else next(a for a in atoms if '肝恶性肿瘤' in a['text'])
            value='血管畸形' if n==1 else '肝恶性肿瘤'
            c.update(atom_id=diagnosis['atom_id'],unit_id=diagnosis['unit_id'],row_no=diagnosis['row_no'],dimension='diagnosis',excerpt=diagnosis['text'],fields={'name':value},field_spans={'name':value})
            self.assertEqual(f.validate_fact(c,diagnosis)['fields']['name'],value)
