"""Failure isolation and bounded recovery, seeded by a sanitized s4 failed line."""
from tests.support.patient_record_real_fixture import resolve_real_fixture
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from pathlib import Path
from app.services import patient_record_facts as f
from tests.unit.test_patient_record_facts import META

class Fix10Tests(unittest.TestCase):
    def work(self,count=2):
        atom=json.loads(resolve_real_fixture('patient_record_facts/fix10/failed-line.json').read_text())['atom']
        atoms=[{**copy.deepcopy(atom),'atom_id':f'a{i}','unit_id':f'u{i}'} for i in range(count)]
        return {'kind':'text','work_index':8,'atoms':atoms}

    def response(self,ctx,bad=False):
        return {'facts':[{'ref':u['ref'],'dimension':'lab_result','fields':{'name':'白细胞计数(WBC)','result':'999' if bad else '18.49'}} for u in ctx['units']], 'no_fact':[],'needs_review':[],'failed':[]},META

    def test_failed_evidence_retries_smaller_and_still_passes_publication_gate(self):
        work=self.work(20);sizes=[]
        def call(task,ctx,*args):
            sizes.append(len(ctx['units']));return self.response(ctx,bad=len(ctx['units'])>10)
        r=f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(r['facts']),20)
        self.assertEqual(sizes,[20,10,10])
        for fact in r['facts']:f.revalidate_stored_fact(fact,{a['atom_id']:a for a in work['atoms']})

    def test_missing_recording_on_recovery_keeps_previously_valid_facts(self):
        work=self.work();calls=[]
        def call(task,ctx,*args):
            calls.append(1)
            if len(calls)>1:raise ValueError('REPLAY_MISSING')
            d,m=self.response(ctx);d['facts'][1]['fields']['result']='999';return d,m
        r=f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(r['facts']),1)
        self.assertTrue(any(o['reason_code']=='REPLAY_MISSING' for o in r['outcomes']))
        self.assertTrue(r['recovery_attempts'])

    def test_missing_coverage_followup_cannot_erase_good_sibling(self):
        work=self.work();calls=[]
        def call(task,ctx,*args):
            calls.append(1)
            if len(calls)>1:raise ValueError('REPLAY_MISSING')
            d,m=self.response(ctx);d['facts']=d['facts'][:1];return d,m
        r=f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(r['facts']),1)
        self.assertEqual(r['outcomes'][1]['reason_code'],'REPLAY_MISSING')

    def test_retry_never_accepts_nonliteral_field_or_fabricates_no_fact(self):
        for nofact in (False,True):
            calls=[]
            def call(task,ctx,*args):
                calls.append(1)
                if nofact and len(calls)>1:return {'facts':[],'no_fact':[u['ref'] for u in ctx['units']],'needs_review':[],'failed':[]},META
                return self.response(ctx,bad=True)
            r=f.advance(self.work(),{},'v',{},call,_task=f.FACT_GROUPS[1][0])
            self.assertFalse(r['facts']);self.assertEqual(r['status'],'failed');self.assertLessEqual(len(calls),2)

    def test_declared_unreadable_is_not_retried_or_promoted(self):
        calls=[]
        def call(task,ctx,*args):
            calls.append(1);return {'facts':[],'no_fact':[],'needs_review':[],'failed':[u['ref'] for u in ctx['units']]},META
        r=f.advance(self.work(),{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(calls),1);self.assertEqual(r['status'],'failed')

    def test_schema_failure_recovers_only_with_complete_literal_fields(self):
        calls=[]
        def call(task,ctx,*args):
            calls.append(1);d,m=self.response(ctx)
            if len(calls)==1:
                for x in d['facts']:x['fields'].pop('name')
            return d,m
        r=f.advance(self.work(),{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(r['facts']),2)

    def test_coverage_conflict_can_only_recover_via_new_consistent_output(self):
        calls=[]
        def call(task,ctx,*args):
            calls.append(1);d,m=self.response(ctx)
            if len(calls)==1:d['no_fact']=[u['ref'] for u in ctx['units']]
            return d,m
        r=f.advance(self.work(),{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(r['facts']),2)

    def test_real_optional_empty_conclusion_does_not_discard_literal_report(self):
        work=self.work(1)
        def call(task,ctx,*args):
            return {'facts':[{'ref':'u1','dimension':'exam_report','fields':{
                'name':'血常规','time':'2020年01月07日',
                'findings':'白细胞计数(WBC):18.49×109/L，血红蛋白(HBG): ',
                'conclusion':''}}],'no_fact':[],'needs_review':[],'failed':[]},META
        r=f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[0][0])
        self.assertEqual(len(r['facts']),1)
        self.assertNotIn('conclusion',r['facts'][0]['fields'])
        f.revalidate_stored_fact(r['facts'][0],{a['atom_id']:a for a in work['atoms']})

    def test_required_empty_and_unknown_empty_fields_still_fail(self):
        for fields in ({'name':'','result':'18.49'}, {'name':'白细胞计数(WBC)','result':'18.49','invented':''}):
            def call(task,ctx,*args):
                return {'facts':[{'ref':'u1','dimension':'lab_result','fields':fields.copy()}], 'no_fact':[],'needs_review':[],'failed':[]},META
            r=f.advance(self.work(1),{},'v',{},call,_task=f.FACT_GROUPS[1][0])
            self.assertEqual(r['facts'],[])
            self.assertEqual(r['outcomes'][0]['reason_code'],'FACT_SCHEMA_INVALID')

    def test_truncation_split_missing_sibling_keeps_completed_half(self):
        work=self.work();calls=[]
        def call(task,ctx,*args):
            calls.append(1)
            if len(calls)==1:raise ValueError('MODEL_OUTPUT_TRUNCATED')
            if len(calls)==3:raise ValueError('REPLAY_MISSING')
            return self.response(ctx)
        r=f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertEqual(len(r['facts']),1)
        self.assertEqual(r['outcomes'][1]['reason_code'],'REPLAY_MISSING')
        self.assertEqual(len(calls),3)

    def test_real_nursing_row_invented_unit_is_rejected_then_literal_retry_recovers(self):
        work=json.loads(resolve_real_fixture('patient_record_facts/fix10/failed-table-row.json').read_text())['work']
        calls=[]
        def call(task,ctx,*args):
            if task==f.FACT_MAP_TASK:
                return {'series':[],'ignored_columns':list(range(len(ctx['header']))),'semantic_columns':[]},META
            calls.append(1)
            fields={'name':'体温','time':'2020-01-29 11:29','value':'36.5'}
            if len(calls)==1:fields['unit']='℃'  # Absent in actual source/header.
            return {'facts':[{'ref':'u1','dimension':'vital_sign','fields':fields}], 'no_fact':[],'needs_review':[],'failed':[]},META
        # Exercise the semantic fallback's original unit gate explicitly;
        # eligible nursing columns now use host ownership before this path.
        from unittest.mock import patch
        with patch('app.services.patient_record_fact_table_rules.literal_mapping',return_value=None):
            r=f.advance(work,{},'v',{},call)
        self.assertEqual(len(calls),2)
        self.assertEqual(len(r['facts']),1)
        self.assertNotIn('unit',r['facts'][0]['fields'])
        f.revalidate_stored_fact(r['facts'][0],{a['atom_id']:a for a in work['atoms']})
