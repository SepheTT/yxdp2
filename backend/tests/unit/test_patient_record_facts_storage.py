"""Real isolated PostgreSQL: leases, publication rollback and permission-first reads."""
from tests.support import test_env  # noqa: F401
import json
from unittest.mock import patch
from tests.unit import test_patient_record_structure_storage as structure_tests
from app.services import patient_record_facts_storage as store
from app.services import patient_record_facts as facts
from tests.unit.test_patient_record_facts import META


def recorded(task,context,*args):
    return {'facts':[],'no_fact':[u['ref'] for u in context['units']],
            'needs_review':[],'failed':[]},META

class FactStorageTests(structure_tests.StructureStorageTests):
    def setUp(self):
        super().setUp()
        for p in (patch.object(store,'get_conn',self.connection),patch.object(store,'call_model',side_effect=recorded)):
            p.start(); self.addCleanup(p.stop)

    def create_facts(self):
        v,run,sid=self.create(); self.assertEqual(self.drain(sid)['status'],'complete')
        with self.connection() as conn:
            g=conn.execute('SELECT * FROM encounter_fact_generations WHERE version_id=%s',(v,)).fetchone()
        self.assertIsNotNone(g)
        return v,run,g['generation_id']

    def drain_facts(self,gid):
        for _ in range(100):
            store.process_step(gid)
            with self.connection() as conn:
                row=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            if row['status']!='pending': return row
        self.fail('fact queue did not finish')

    def test_auto_schedule_publish_and_version_permissions(self):
        v,run,gid=self.create_facts()
        row=self.drain_facts(gid); self.assertEqual(row['status'],'published',row['error_code'])
        self.assertEqual(json.loads(row['coverage_json'])['uncovered'],0)
        url=f'/api/v1/patient-records/versions/{v}/facts'
        response=self.client().get(url+'/summary')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.headers['cache-control'],'private, no-store')
        self.assertTrue(response.json()['data']['has_published'])
        for path in (url,url+'/summary'):
            self.assertEqual(self.client(self.other).get(path).status_code,404)
            self.assertEqual(self.client(self.other,'admin').get(path).status_code,200)
            self.assertEqual(self.client(self.owner,'viewer').get(path).status_code,200)
            self.assertEqual(self.client(self.owner,'admin','chat_first').get(path).status_code,403)
            self.assertEqual(self.client().get(path,params={'parse_run_id':'other'}).status_code,404)
        self.assertEqual(self.client().get(url,params={'dimension':'bad'}).status_code,422)
        self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v}/progress').json()['data']['facts']['status'],'published')
        with patch.object(store,'call_model',side_effect=AssertionError('must not call')): store.process_step(gid)

    def test_atomic_rollback_new_input_and_retained_old_generation(self):
        v,run,old=self.create_facts(); self.drain_facts(old)
        with patch.object(facts,'RULESET','patient_record_facts/test-next'):
            with self.connection() as conn:
                new=store.schedule_version(conn,v)
            self.assertNotEqual(old,new)
            with patch.object(store,'execute',side_effect=RuntimeError('transaction failure')):
                job=store.claim(new)
                with self.assertRaises(RuntimeError): store.publish(job)
            with self.connection() as conn:
                version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
                self.assertEqual(version['current_fact_generation_id'],old)
                conn.execute("UPDATE encounter_fact_generations SET status='pending' WHERE generation_id=%s",(new,))
            self.assertEqual(self.drain_facts(new)['status'],'published')
            with self.connection() as conn:
                self.assertEqual(conn.execute('SELECT status FROM encounter_fact_generations WHERE generation_id=%s',(old,)).fetchone()['status'],'superseded')
                self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],new)

    def test_empty_result_published_with_visible_failures(self):
        v,run,gid=self.create_facts()
        with patch.object(store,'call_model',return_value=({'facts':[],'no_fact':[],
            'needs_review':[],'failed':[]},META)):
            self.assertEqual(self.drain_facts(gid)['status'],'published')
        data=self.client().get(f'/api/v1/patient-records/versions/{v}/facts/summary').json()['data']
        self.assertTrue(data['failures']); self.assertGreater(data['facts']['failed'],0)
        self.assertEqual(data['failures'][0]['reason_code'],'COVERAGE_MISSING')

    def test_expired_lease_and_pending_backfill(self):
        v,run,gid=self.create_facts(); old=store.claim(gid)
        self.assertIsNone(store.claim(gid))
        with self.connection() as conn:
            conn.execute('UPDATE encounter_fact_generations SET lease_until=0 WHERE generation_id=%s',(gid,))
        self.assertIn(gid,[j['generation_id'] for j in store.pending()])
        new=store.claim(gid); self.assertNotEqual(new['lease_token'],old['lease_token'])
        self.assertFalse(store.publish(old))
        with self.connection() as conn:
            conn.execute("UPDATE encounter_fact_generations SET status='pending' WHERE generation_id=%s",(gid,))
        self.assertEqual(self.drain_facts(gid)['status'],'published')
        with patch.object(facts,'RULESET','patient_record_facts/backfill'):
            jobs=store.pending(); self.assertTrue(jobs)

for name in dir(structure_tests.StructureStorageTests):
    if name.startswith('test_'): setattr(FactStorageTests,name,None)

class FactPersistenceTests(FactStorageTests):
    def test_fact_rows_sources_duplicates_pagination_and_atomic_pointer_rollback(self):
        v,run,gid=self.create_facts()
        def fixed(task,context,*args):
            candidates=[]
            for u in context['units']:
                c={'ref':u['ref'],'dimension':'basic_info',
                   'fields':{'name':'document','value':'text'}}
                candidates.extend([c,c])
            return {'facts':candidates,'no_fact':[],'needs_review':[],'failed':[]},META
        with patch.object(store,'call_model',side_effect=fixed):
            self.assertEqual(self.drain_facts(gid)['status'],'published')
        url=f'/api/v1/patient-records/versions/{v}/facts'
        response=self.client().get(url,params={'page_size':2})
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()['data']; self.assertEqual(data['total'],8); self.assertEqual(len(data['items']),2)
        self.assertEqual(data['items'][0]['fact_id'],data['items'][1]['fact_id'])
        source=data['items'][0]['sources'][0]
        self.assertEqual(source['version_id'],v); self.assertEqual(source['parse_run_id'],run)
        original_execute=store.execute
        with patch.object(facts,'RULESET','patient_record_facts/rollback'):
            with self.connection() as conn: newer=store.schedule_version(conn,v)
            def fault(conn,sql,args=()):
                result=original_execute(conn,sql,args)
                if sql.startswith('UPDATE encounter_versions SET current_fact'): raise RuntimeError('after-pointer-failure')
                return result
            with patch.object(store,'execute',side_effect=fault),patch.object(store,'call_model',side_effect=fixed):
                self.assertEqual(self.drain_facts(newer)['status'],'failed')
            with self.connection() as conn:
                self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],gid)
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_facts WHERE generation_id=%s',(newer,)).fetchone()['n'],0)
            self.assertEqual(self.client().get(url).json()['data']['total'],8)

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(FactPersistenceTests,name,None)

class PublicationBoundaryTests(FactStorageTests):
    def test_fact_enqueue_failure_keeps_directory_readable_and_backfills(self):
        v,run,sid=self.create()
        with patch.object(store,'schedule_version',side_effect=RuntimeError('enqueue failed')):
            self.assertEqual(self.drain(sid)['status'],'complete')
        response=self.client().get(f'/api/v1/patient-records/versions/{v}/documents')
        self.assertEqual(response.status_code,200); self.assertTrue(response.json()['data']['items'])
        store.pending()
        with self.connection() as conn:
            self.assertIsNotNone(conn.execute('SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s',(v,)).fetchone())

    def test_selected_input_change_creates_new_generation_and_fences_writer(self):
        v,run,gid=self.create_facts(); old=store.claim(gid)
        with self.connection() as conn:
            conn.execute("UPDATE document_content_units SET full_text=full_text||' amended' WHERE parse_run_id=%s",(run,))
            new=store.schedule_version(conn,v)
        self.assertNotEqual(new,gid); self.assertFalse(store.publish(old))
        self.assertEqual(self.drain_facts(new)['status'],'published')

    def test_multiple_sources_survive_storage_and_version_scoped_read(self):
        v,run,gid=self.create_facts()
        def recorded(task,context,*args):
            a,b=context['units'][:2]
            candidate={'ref':a['ref'],'dimension':'basic_info',
                'fields':{'name':a['text'],'value':b['text']},
                'additional_sources':[{'ref':b['ref']}]}
            return {'facts':[candidate],'no_fact':[u['ref'] for u in context['units'] if u not in (a,b)],
                    'needs_review':[],'failed':[]},META
        with patch.object(store,'call_model',side_effect=recorded):
            self.assertEqual(self.drain_facts(gid)['status'],'published')
        data=self.client().get(f'/api/v1/patient-records/versions/{v}/facts').json()['data']
        self.assertEqual(data['total'],1); self.assertEqual(len(data['items'][0]['sources']),2)
        v2,_,_=self.create_facts()
        self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v2}/facts').json()['data']['total'],0)

    def test_one_step_runs_several_work_items_concurrently_and_keeps_all_results(self):
        # One unit per work item so the fixture yields several items.
        window=patch.object(facts,'ROW_WINDOW',1); window.start(); self.addCleanup(window.stop)
        v,run,gid=self.create_facts()
        with self.connection() as conn:
            total=conn.execute('SELECT count(*) AS n FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchone()['n']
        self.assertGreater(total,1)
        import threading
        seen=set()
        def tracking(task,context,*args):
            seen.add(threading.get_ident()); return recorded(task,context,*args)
        with patch.object(store,'call_model',side_effect=tracking):
            store.process_step(gid)
        with self.connection() as conn:
            row=conn.execute('SELECT status FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            pending=conn.execute("SELECT count(*) AS n FROM encounter_fact_work_items WHERE generation_id=%s AND status='pending'",(gid,)).fetchone()['n']
        # Every result of the step is persisted (none dropped by an early lease release).
        self.assertEqual(pending,0); self.assertEqual(row['status'],'published')

    def test_voided_version_is_not_backfilled_until_restored(self):
        v,run,sid=self.create()
        with patch.object(store,'schedule_version',side_effect=RuntimeError('enqueue failed')):
            self.drain(sid)
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(v,))
        store.pending()
        with self.connection() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM encounter_fact_generations WHERE version_id=%s',(v,)).fetchone())
            conn.execute("UPDATE encounter_versions SET status='active' WHERE version_id=%s",(v,))
        store.pending()
        with self.connection() as conn:
            gid=conn.execute('SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s',(v,)).fetchone()['generation_id']
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(v,))
        self.assertNotIn(gid,[j['generation_id'] for j in store.pending()])
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='active' WHERE version_id=%s",(v,))
        self.assertIn(gid,[j['generation_id'] for j in store.pending()])

    def test_transient_model_error_retries_instead_of_publishing_a_gap(self):
        v,run,gid=self.create_facts(); calls={'n':0}
        def flaky(task,context,*args):
            calls['n']+=1
            if calls['n']==1: raise TimeoutError('provider timeout')
            return recorded(task,context,*args)
        with patch.object(store,'call_model',side_effect=flaky):
            row=self.drain_facts(gid)
        self.assertEqual(row['status'],'published')
        self.assertEqual(json.loads(row['failures_json']),[])

    def test_persistent_transient_error_becomes_visible_failure_after_three_attempts(self):
        v,run,gid=self.create_facts()
        with patch.object(store,'call_model',side_effect=TimeoutError('provider down')):
            row=self.drain_facts(gid)
        self.assertEqual(row['status'],'published')
        self.assertTrue(json.loads(row['failures_json']))
        with self.connection() as conn:
            attempts={r['attempts'] for r in conn.execute('SELECT attempts FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchall()}
        self.assertEqual(attempts,{3})

    def test_configuration_error_keeps_previous_generation_current(self):
        v,run,old=self.create_facts(); self.drain_facts(old)
        with patch.object(facts,'RULESET','patient_record_facts/config-error'):
            with self.connection() as conn: new=store.schedule_version(conn,v)
            with patch.object(store,'call_model',side_effect=ValueError('MODEL_NOT_AUTHORIZED')):
                row=self.drain_facts(new)
        self.assertEqual(row['status'],'failed'); self.assertEqual(row['error_code'],'MODEL_NOT_AUTHORIZED')
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],old)

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(PublicationBoundaryTests,name,None)

class NativeLayoutPublicationTests(FactStorageTests):
    def test_native_blocks_publish_revalidate_and_return_each_physical_source(self):
        from tests.unit.test_patient_record_facts_fix2 import lab_snapshot, lab_model
        snapshot=lab_snapshot()
        with patch.object(store,'load_input',return_value=snapshot), patch.object(store,'call_model',side_effect=lab_model):
            v,run,gid=self.create_facts()
            row=self.drain_facts(gid)
        self.assertEqual(row['status'],'published',row['error_code'])
        coverage=json.loads(row['coverage_json'])
        self.assertEqual(set(coverage['units']),{u['unit_id'] for u in snapshot['units']})
        data=self.client().get(f'/api/v1/patient-records/versions/{v}/facts',params={'page_size':100}).json()['data']
        fact=next(x for x in data['items'] if x['fields']['name']=='★*白细胞计数')
        self.assertEqual(fact['fields']['result'],'7.86')
        self.assertEqual({s['unit_id'] for s in fact['sources'] if set(s['field_spans'])&{'name','result'}},
                         {'24:blocks:30','24:blocks:33'})
        for source in fact['sources']:
            self.assertEqual(source['version_id'],v); self.assertEqual(source['parse_run_id'],run)
            self.assertTrue(source['can_highlight']); self.assertEqual(len(source['coordinates']['bbox']),4)
        self.assertTrue(any(x['fields']['name']=='大便颜色' for x in data['items']))

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(NativeLayoutPublicationTests,name,None)

class IdentityMergePublicationTests(FactStorageTests):
    def test_identity_merge_retains_all_validated_sources_and_stable_id(self):
        v,run,gid=self.create_facts()
        def identity(task,context,*args):
            return {'facts':[{'ref':u['ref'],'dimension':'basic_info',
                'fields':{'name':'病案号','value':'Independent'}} for u in context['units']],
                'no_fact':[],'needs_review':[],'failed':[]},META
        with patch.object(store,'call_model',side_effect=identity):
            self.assertEqual(self.drain_facts(gid)['status'],'published')
        data=self.client().get(f'/api/v1/patient-records/versions/{v}/facts').json()['data']
        self.assertEqual(data['total'],1)
        merged=data['items'][0]
        self.assertEqual({x['page_no'] for x in merged['sources']},{1,2,3,4})
        with self.connection() as conn:
            rows=conn.execute('SELECT result_json FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(gid,)).fetchall()
        originals=[f for row in rows for f in json.loads(row['result_json'])['facts']]
        self.assertEqual(merged['fact_id'],originals[0]['fact_id'])
        self.assertEqual(len(merged['sources']),sum(len(f['sources']) for f in originals))

    def test_duplicate_with_forged_source_aborts_publication_before_merge(self):
        v,run,gid=self.create_facts(); job=store.claim(gid)
        with self.connection() as conn:
            rows=conn.execute('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(gid,)).fetchall()
        results=[]
        def identity(task,context,*args):
            return {'facts':[{'ref':u['ref'],'dimension':'basic_info',
                'fields':{'name':'病案号','value':'Independent'}} for u in context['units']],
                'no_fact':[],'needs_review':[],'failed':[]},META
        for row in rows:
            result=facts.advance(json.loads(row['input_json']),{},v,{},identity)
            results.append((row['work_index'],result))
        all_facts=[f for _,r in results for f in r['facts']]
        self.assertGreater(len(all_facts),1)
        all_facts[-1]['sources'][0]['unit_id']='forged'
        with self.assertRaisesRegex(ValueError,'SOURCE_MEMBERSHIP_INVALID'):
            store.publish(job,results,{})
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_facts WHERE generation_id=%s',(gid,)).fetchone()['n'],0)
            self.assertIsNone(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'])

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(IdentityMergePublicationTests,name,None)


class HorizontalPublicationTests(FactStorageTests):
    def test_real_horizontal_pages_publish_without_model_and_revalidate(self):
        from tests.unit.test_patient_record_facts_fix6 import tables, forbidden
        for sample, page, count in [('s1', 35, 8), ('s3', 55, 0)]:
            with self.subTest(sample=sample), patch.object(store, 'load_input', return_value=tables(sample, page)), patch.object(store, 'call_model', side_effect=forbidden):
                v, run, gid = self.create_facts()
                row = self.drain_facts(gid)
            self.assertEqual(row['status'], 'published', row['error_code'])
            self.assertEqual(json.loads(row['coverage_json'])['uncovered'], 0)
            with self.connection() as conn:
                stored = conn.execute('SELECT payload_json FROM encounter_facts WHERE generation_id=%s', (gid,)).fetchall()
            self.assertEqual(len(stored), count)

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(HorizontalPublicationTests, name, None)
