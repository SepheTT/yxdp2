"""Full-source admission and isolated publication; synthetic sources only."""
from tests.support import test_env  # noqa: F401
import copy
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from app.services import patient_record_facts as f
from app.services.patient_record_fact_items import review_failures
from tests.unit.test_patient_record_facts_round2 import atom, response, result


def fixture():
    aa=[atom('测试病',0,y=10),atom('症',1,y=24),atom('夹行',2,y=17),atom('独立病',3,y=60)]
    subset=[aa[0],aa[1],aa[3]]
    r=result(subset,response([
        dict(ref='u1',dimension='diagnosis',fields={'name':'测试病症'},additional_sources=[{'ref':'u2'}]),
        dict(ref='u3',dimension='diagnosis',fields={'name':'独立病'})]))
    bad=next(x for x in r['facts'] if x['fields']['name']=='测试病症')
    good=next(x for x in r['facts'] if x['fields']['name']=='独立病')
    bad['item_id']='item-bad';good['item_id']='item-good'
    r['item_outcomes']=[dict(item_id='item-'+label,status='extracted',reason_code=None,fact_id=c['fact_id'],
        fact_ids=[c['fact_id']],dimension=c['dimension'],fields=c['fields'],source=c['source'],sources=c['sources'],
        start=0,end=3,excerpt='合成',response_status='filled') for label,c in [('bad',bad),('good',good)]]
    r['outcomes'].append(dict(atom_id='a2',unit_id='b2',page_no=1,row_no=None,status='no_fact',reason_code=None))
    return aa,r,bad,good


class RevalidationTests(unittest.TestCase):
    def test_subset_passes_but_full_source_rejects_intervening_line(self):
        aa,r,bad,_=fixture()
        f.revalidate_stored_fact(bad,{a['atom_id']:a for a in aa if a['atom_id']!='a2'})
        with self.assertRaisesRegex(ValueError,'^SOURCE_MEMBERSHIP_INVALID$'):
            f.revalidate_stored_fact(bad,{a['atom_id']:a for a in aa})

    def test_recovery_uses_original_sources_without_expanding_model_input(self):
        aa,_,bad,_=fixture()
        # The intervening physical line is outside the first recovery window.
        full=aa[:2]+[atom('背景',i,y=100+i*14) for i in range(4,22)]+[aa[2]]
        candidate={k:bad[k] for k in ('dimension','fields','normalized','combination_unclear')}
        candidate.update({k:bad['source'][k] for k in ('atom_id','unit_id','page_no','row_no','excerpt','field_spans')})
        candidate.update(uncertain=False,field_columns={},additional_sources=[
            {k:s[k] for k in ('atom_id','unit_id','page_no','row_no','excerpt','field_spans')} for s in bad['sources'][1:]])
        sizes=[]
        def extracted(atoms,*args,**kwargs):
            sizes.append(len(atoms));c=copy.deepcopy(candidate)
            if len(atoms)==len(full):c['fields']['name']='不存在'
            used={'a0','a1'}
            return dict(facts=[c],outcomes=[dict(atom_id=a['atom_id'],status='extracted' if a['atom_id'] in used else 'no_fact') for a in atoms])
        with patch.object(f,'_extract_adaptive',side_effect=extracted):
            r=f.advance(dict(kind='text',work_index=0,atoms=full),{},'v',{},None,_task=f.FACT_EXTRACT_TASK)
        self.assertEqual(sizes,[21,10])
        self.assertFalse(r['facts'])
        self.assertTrue(any(o['reason_code']=='SOURCE_MEMBERSHIP_INVALID' for o in r['recovery_attempts'][0]['outcomes']))

    def test_single_revalidation_failure_keeps_sibling_and_marks_sources_and_item(self):
        aa,r,bad,good=fixture()
        entries=f.revalidate_result(dict(atoms=aa,work_index=0),r)
        self.assertEqual([c['fact_id'] for _,c in entries],[good['fact_id']])
        self.assertEqual([c['fact_id'] for c in r['facts']],[good['fact_id']])
        for aid in ('a0','a1'):
            outcome=next(o for o in r['outcomes'] if o['atom_id']==aid)
            self.assertEqual((outcome['status'],outcome['reason_code']),('needs_review','SOURCE_MEMBERSHIP_INVALID'))
        receipts={i['item_id']:i for i in r['item_outcomes']}
        self.assertEqual(receipts['item-bad']['status'],'needs_review')
        self.assertEqual(receipts['item-bad']['reason_code'],'SOURCE_MEMBERSHIP_INVALID')
        self.assertEqual(receipts['item-good']['status'],'extracted')
        self.assertEqual(f.coverage([dict(atoms=aa)],[r])['units']['b0'],'needs_review')
        self.assertTrue(all(x['reason_code']=='SOURCE_MEMBERSHIP_INVALID' for x in review_failures([r])))
        self.assertEqual(len(r['revalidation_failures']),1)

    def test_same_fact_id_on_another_source_is_not_downgraded(self):
        aa,r,bad,good=fixture()
        r['item_outcomes'][1]['fact_id']=bad['fact_id']
        r['item_outcomes'][1]['fact_ids']=[bad['fact_id']]
        f.revalidate_result(dict(atoms=aa,work_index=0),r)
        self.assertEqual(r['item_outcomes'][1]['status'],'extracted')

    def test_duplicate_item_on_same_source_is_not_downgraded(self):
        aa,r,bad,_=fixture()
        aa=[a for a in aa if a['atom_id'] in {'a0','a1'}]
        sibling=copy.deepcopy(bad);sibling['item_id']='item-sibling'
        receipt=copy.deepcopy(r['item_outcomes'][0]);receipt['item_id']='item-sibling'
        r['facts']=[bad,sibling];r['item_outcomes']=[r['item_outcomes'][0],receipt]
        r['outcomes']=[o for o in r['outcomes'] if o['atom_id'] in {'a0','a1'}]
        bad['source']['page_no']=999
        entries=f.revalidate_result(dict(atoms=aa,work_index=0),r)
        self.assertEqual(len(entries),1)
        self.assertEqual(r['item_outcomes'][1]['status'],'extracted')
        self.assertEqual(entries[0][1]['quality'],'confirmed')

    def test_historical_fact_without_item_id_updates_matching_receipt(self):
        aa,r,bad,_=fixture();bad.pop('item_id')
        f.revalidate_result(dict(atoms=aa,work_index=0),r)
        self.assertEqual(r['item_outcomes'][0]['status'],'needs_review')

    def test_replay_and_real_extractor_share_isolation(self):
        aa,r,_,good=fixture();work=dict(atoms=aa,work_index=0,kind='text')
        from app.services.patient_record_facts_replay import replay
        base=Path(__file__).resolve().parents[3]/'tasks/patient-record-platform/evaluation'
        sys.path.insert(0,str(base))
        try:
            spec=importlib.util.spec_from_file_location('m4_real_isolation',base/'run_m4_real.py')
            real=importlib.util.module_from_spec(spec);spec.loader.exec_module(real)
            with patch.object(f,'build_work',return_value=[work]),patch.object(f,'advance',side_effect=lambda *a,**k:copy.deepcopy(r)):
                with patch('app.services.patient_record_facts_replay.Replay') as engine:
                    engine.return_value.missing=[];engine.return_value.used=0;engine.return_value.contract_drift=[]
                    output=replay({'version_id':'v'},'unused')
                facts,results,coverage=real.extract({'version_id':'v'},lambda i:None,{})
        finally:sys.path.remove(str(base))
        self.assertEqual([c['fact_id'] for c in output['facts']],[good['fact_id']])
        self.assertEqual(output['facts'],facts)
        self.assertEqual(output['stats']['coverage'],coverage)
        self.assertEqual(output['results'],results)


# Real PostgreSQL publication verifies transaction/pointer and persisted receipts.
from tests.unit import test_patient_record_facts_storage as storage_tests
from app.services import patient_record_facts_storage as store
from tests.unit.test_patient_record_facts import META
import json


class IsolatedPublicationTests(storage_tests.FactStorageTests):
    def test_synthetic_intervening_line_publishes_only_valid_sibling(self):
        aa,r,bad,good=fixture()
        v,run,gid=self.create_facts();job=store.claim(gid)
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index LIMIT 1',(gid,)).fetchone()
            index=row['work_index'];work=dict(kind='text',work_index=index,atoms=aa)
            conn.execute('DELETE FROM encounter_fact_work_items WHERE generation_id=%s AND work_index<>%s',(gid,index))
            conn.execute('UPDATE encounter_fact_work_items SET input_json=%s WHERE generation_id=%s AND work_index=%s',(f.encode(work),gid,index))
        with patch.object(f,'build_work',return_value=[work]):
            self.assertTrue(store.publish(job,[(index,r)]))
        with self.connection() as conn:
            ids=conn.execute('SELECT fact_id FROM encounter_facts WHERE generation_id=%s',(gid,)).fetchall()
            generation=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            persisted=json.loads(conn.execute('SELECT result_json FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchone()['result_json'])
            self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],gid)
        self.assertEqual([row['fact_id'] for row in ids],[good['fact_id']])
        self.assertEqual(generation['status'],'published')
        self.assertEqual(persisted['revalidation_failures'][0]['fact_id'],bad['fact_id'])
        self.assertEqual(persisted['revalidation_failures'][0]['reason_code'],'SOURCE_MEMBERSHIP_INVALID')
        self.assertEqual(json.loads(generation['coverage_json'])['units']['b0'],'needs_review')
        self.assertTrue(any(x['reason_code']=='SOURCE_MEMBERSHIP_INVALID' for x in json.loads(generation['failures_json'])))

    def test_ruleset_change_retains_published_facts_until_replacement(self):
        with patch.object(f,'RULESET','patient_record_facts/27'):
            v,run,old=self.create_facts()
            self.assertEqual(self.drain_facts(old)['status'],'published')
        self.assertEqual(f.RULESET,'patient_record_facts/34')
        with self.connection() as conn:
            before=[dict(row) for row in conn.execute('SELECT * FROM encounter_facts WHERE generation_id=%s',(old,)).fetchall()]
            new=store.schedule_version(conn,v)
            self.assertNotEqual(new,old)
            self.assertEqual(store.schedule_version(conn,v),new)
            self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],old)
            self.assertEqual(conn.execute('SELECT ruleset FROM encounter_fact_generations WHERE generation_id=%s',(old,)).fetchone()['ruleset'],'patient_record_facts/27')
            self.assertEqual([dict(row) for row in conn.execute('SELECT * FROM encounter_facts WHERE generation_id=%s',(old,)).fetchall()],before)
        self.assertEqual(self.drain_facts(new)['status'],'published')
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],new)
            self.assertEqual([dict(row) for row in conn.execute('SELECT * FROM encounter_facts WHERE generation_id=%s',(old,)).fetchall()],before)

    def test_bad_persisted_fact_does_not_abort_generation(self):
        v,run,gid=self.create_facts();original=f.advance;corrupted=[];original_count=[]
        def model(task,context,*args):
            return response([dict(ref=u['ref'],dimension='basic_info',fields={'name':'document','value':'text'})
                             for u in context['units']]),META
        def advance(*args,**kwargs):
            r=original(*args,**kwargs)
            if kwargs.get('_task') is None and r['facts'] and not corrupted:
                original_count.append(len(r['facts']))
                c=r['facts'][0];corrupted.append(c['atom_id'])
                c['source']['page_no']=999
            return r
        with patch.object(store,'call_model',side_effect=model),patch.object(f,'advance',side_effect=advance):
            generation=self.drain_facts(gid)
        self.assertEqual(generation['status'],'published',generation['error_code'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_facts WHERE generation_id=%s',(gid,)).fetchone()['n'],original_count[0]-1)
            self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],gid)
            rows=conn.execute('SELECT result_json FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchall()
        results=[json.loads(row['result_json']) for row in rows]
        self.assertEqual(sum(len(r.get('revalidation_failures',[])) for r in results),1)
        o=next(o for r in results for o in r['outcomes'] if o['atom_id']==corrupted[0])
        self.assertEqual((o['status'],o['reason_code']),('needs_review','SOURCE_MEMBERSHIP_INVALID'))
        self.assertIn('needs_review',json.loads(generation['coverage_json'])['units'].values())
        self.assertTrue(any(x['reason_code']=='SOURCE_MEMBERSHIP_INVALID' for x in json.loads(generation['failures_json'])))


for name in dir(storage_tests.FactStorageTests):
    if name.startswith('test_'):setattr(IsolatedPublicationTests,name,None)


if __name__=='__main__':unittest.main()
