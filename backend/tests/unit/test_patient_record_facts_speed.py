"""M4 speed contracts; no remote models, isolated PostgreSQL only."""
from tests.support import test_env  # noqa: F401
import asyncio
import threading
import time
import unittest
import os
from dataclasses import replace
from unittest.mock import patch, AsyncMock
from app.core.config import get_settings, _get_settings_cached
from app.services import patient_record_facts as f, patient_record_facts_storage as s
from app.services.patient_record_fact_schema import Extraction
from tests.unit.test_patient_record_facts import unit, snapshot, META
from tests.unit import test_patient_record_facts_storage as storage_tests


class ExcerptTests(unittest.TestCase):
    def test_shortest_matches_exhaustive_original_intervals(self):
        from itertools import product
        for letters in product('ab ',repeat=5):
            text=''.join(letters)
            values=['a','b']
            candidates=[text[i:j] for i in range(len(text)) for j in range(i+1,len(text)+1)
                        if all(v in f.ws(text[i:j]) for v in values)]
            if candidates:
                expected=min(candidates,key=len)
                self.assertEqual(f.shortest_excerpt(text,values),expected)

    def test_shortest_original_span_with_repeats_overlap_and_whitespace(self):
        self.assertEqual(f.shortest_excerpt('甲   乙.......甲乙', ['甲', '乙']), '甲乙')
        self.assertEqual(f.shortest_excerpt('前白\n细胞 7.2后', ['白细胞', '7.2']), '白\n细胞 7.2')
        self.assertEqual(f.shortest_excerpt('ababa', ['aba', 'bab']), 'abab')
        with self.assertRaises(ValueError): f.shortest_excerpt('肺炎', ['肺癌'])

    def extract(self, fields, texts=('前诊断：肺炎后',), additional=None):
        units=[]
        for i,t in enumerate(texts):
            u=unit(t); u['unit_id']=str(i); units.append(u)
        work=f.build_work(snapshot(units))[0]
        item={'ref':'u1','dimension':'diagnosis','fields':fields}
        if additional: item['additional_sources']=additional
        data={'facts':[item],'no_fact':[],'needs_review':[],'failed':[]}
        return work,f.advance(work,{},'v',{},lambda *a:(data,META))

    def test_new_contract_gate_and_publish_revalidation(self):
        props=Extraction.model_json_schema()['$defs']
        self.assertNotIn('excerpt',props['CompactFact']['properties'])
        self.assertNotIn('excerpt',props['CompactSource']['properties'])
        work,result=self.extract({'name':'肺炎','code':'不存在'})
        fact=result['facts'][0]
        self.assertEqual(fact['fields'],{'name':'肺炎'})
        self.assertEqual(fact['quality'],'needs_review')
        self.assertEqual(fact['source']['excerpt'],'肺炎')
        self.assertEqual(f.revalidate_stored_fact(fact,{a['atom_id']:a for a in work['atoms']})['fact_id'],fact['fact_id'])
        self.assertEqual(self.extract({'name':'肺癌'})[1]['facts'],[])

    def test_multiple_sources(self):
        work,result=self.extract({'name':'肺炎','code':'J18'},('诊断肺炎。','编码 J18。'),[{'ref':'u2'}])
        fact=result['facts'][0]
        self.assertEqual([s['excerpt'] for s in fact['sources']],['肺炎','J18'])
        self.assertEqual(f.revalidate_stored_fact(fact,{a['atom_id']:a for a in work['atoms']})['fields'],fact['fields'])


class QueueTests(unittest.TestCase):
    def test_config_defaults_and_invalid_limits(self):
        names=['PATIENT_RECORD_FACT_MAX_JOBS','PATIENT_RECORD_FACT_CONCURRENCY','PATIENT_RECORD_FACT_RUN_SECONDS']
        with patch.dict(os.environ):
            for name in names: os.environ.pop(name,None)
            settings=_get_settings_cached.__wrapped__()
            self.assertEqual((settings.patient_record_fact_max_jobs,settings.patient_record_fact_concurrency,
                              settings.patient_record_fact_run_seconds),(2,4,840))
            for name in names:
                with patch.dict(os.environ,{name:'0'}),self.assertRaises(ValueError): _get_settings_cached.__wrapped__()
            with patch.dict(os.environ,{'PATIENT_RECORD_FACT_RUN_SECONDS':'841'}),self.assertRaises(ValueError):
                _get_settings_cached.__wrapped__()

    def test_separate_queues_and_unique_names(self):
        from app.patient_record_worker import PatientRecordWorkerSettings as old, PatientRecordFactsWorkerSettings as new
        from app.services import patient_record_processing as p
        self.assertEqual(old.max_jobs,1)
        self.assertEqual(new.max_jobs,get_settings().patient_record_fact_max_jobs)
        self.assertNotEqual(old.queue_name,new.queue_name)
        names=[fn.__name__ for cls in (old,new) for fn in cls.functions]
        names += [job.name for cls in (old,new) for job in cls.cron_jobs]
        self.assertEqual(len(names),len(set(names)))
        self.assertIn(p.run_batch,old.functions)
        self.assertNotIn(s.run_facts,old.functions)
        redis=AsyncMock()
        with patch.object(s,'pending',return_value=[{'generation_id':'g'}]):
            asyncio.run(s.dispatch({'redis':redis}))
        self.assertEqual(redis.enqueue_job.call_args.kwargs['_queue_name'],new.queue_name)
        with patch.object(p,'pending_batches',return_value=[{'batch_id':'b'}]):
            asyncio.run(p.dispatch_batches({'redis':redis}))
        self.assertEqual(redis.enqueue_job.call_args.kwargs['_queue_name'],old.queue_name)


class PipelineTests(storage_tests.FactStorageTests):
    def setUp(self):
        super().setUp()
        p=patch.object(f,'ROW_WINDOW',1); p.start(); self.addCleanup(p.stop)
        cfg=replace(get_settings(),patient_record_fact_concurrency=2)
        p=patch.object(s,'get_settings',return_value=cfg); p.start(); self.addCleanup(p.stop)

    def test_refill_before_slowest_and_all_results_persist(self):
        _,_,gid=self.create_facts()
        release=threading.Event(); refilled=threading.Event(); lock=threading.Lock()
        active=0; peak=0; starts=0
        def model(*args):
            nonlocal active,peak,starts
            with lock:
                active+=1; peak=max(peak,active); starts+=1; n=starts
            if n==1: release.wait(3)
            if n==3: refilled.set(); release.set()
            with lock: active-=1
            return storage_tests.recorded(*args)
        with patch.object(s,'call_model',side_effect=model): s.process_step(gid)
        self.assertTrue(refilled.is_set()); self.assertEqual(peak,2)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()['status'],'published')
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM encounter_fact_work_items WHERE generation_id=%s AND status='pending'",(gid,)).fetchone()['n'],0)

    def test_incremental_write_keeps_lease_and_expiry_fences_results(self):
        _,_,gid=self.create_facts(); job=s.claim(gid)
        with self.connection() as conn:
            rows=conn.execute('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(gid,)).fetchall()
        import json
        result=f.advance(json.loads(rows[0]['input_json']),{},job['version_id'],{},storage_tests.recorded)
        self.assertTrue(s.publish(job,[(0,result)],{},finalize=False))
        with self.connection() as conn:
            current=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            self.assertEqual(current['lease_token'],job['lease_token']); self.assertEqual(current['status'],'running')
            conn.execute('UPDATE encounter_fact_generations SET lease_until=0 WHERE generation_id=%s',(gid,))
        self.assertFalse(s.publish(job,[(1,result)],{},finalize=False))
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT attempts FROM encounter_fact_work_items WHERE generation_id=%s AND work_index=1',(gid,)).fetchone()['attempts'],0)

    def test_timeout_remaining_work_resumes(self):
        _,_,gid=self.create_facts(); release=threading.Event()
        cfg=replace(get_settings(),patient_record_fact_concurrency=1,patient_record_fact_run_seconds=.15)
        calls=0
        def model(*args):
            nonlocal calls
            calls+=1
            if calls==4: release.wait(3)  # First text work now completes three groups.
            return storage_tests.recorded(*args)
        try:
            with patch.object(s,'get_settings',return_value=cfg),patch.object(s,'call_model',side_effect=model):
                started=time.monotonic(); s.process_step(gid)
                self.assertLess(time.monotonic()-started,2)
            with self.connection() as conn:
                rows=conn.execute('SELECT status,attempts FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchall()
                self.assertTrue(any(r['status']=='pending' and r['attempts']==0 for r in rows))
                self.assertTrue(any(r['status']!='pending' for r in rows))
            self.assertEqual(self.drain_facts(gid)['status'],'published')
        finally: release.set()

    def test_lease_expires_during_validation_rolls_back_checkpoint(self):
        _,_,gid=self.create_facts(); job=s.claim(gid)
        original=s.manifest
        with patch.object(s.time,'time',return_value=job['lease_until']-1) as clock:
            def slow_manifest(*args,**kwargs):
                result=original(*args,**kwargs)
                clock.return_value=job['lease_until']+1
                return result
            with patch.object(s,'manifest',side_effect=slow_manifest):
                self.assertFalse(s.publish(job,cache={'marker':{}},finalize=False))
        with self.connection() as conn:
            row=conn.execute('SELECT state_json,lease_token FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            self.assertNotIn('marker',row['state_json'])
            self.assertEqual(row['lease_token'],job['lease_token'])

    def test_two_generations_overlap_and_publish_own_results(self):
        a=self.create_facts(); b=self.create_facts(); barrier=threading.Barrier(2)
        seen=set(); lock=threading.Lock()
        def model(task,context,schema,version,policy):
            with lock:
                first=version not in seen; seen.add(version)
            if first: barrier.wait(5)
            return storage_tests.recorded(task,context,schema,version,policy)
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(s,'call_model',side_effect=model),ThreadPoolExecutor(2) as pool:
            list(pool.map(s.process_step,[a[2],b[2]]))
        with self.connection() as conn:
            for v,_,gid in (a,b):
                self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],gid)
        self.assertEqual(seen,{a[0],b[0]})

for name in dir(storage_tests.FactStorageTests):
    if name.startswith('test_') and name not in PipelineTests.__dict__: setattr(PipelineTests,name,None)
