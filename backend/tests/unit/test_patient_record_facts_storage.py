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

    def test_quota_pauses_generation_keeps_work_pending_and_resumes_same_generation(self):
        from app.llm.provider_quota import ProviderQuotaExhausted, CODE
        v,run,gid=self.create_facts()
        settings=store.get_settings()
        from dataclasses import replace
        with patch.object(store,'get_settings',return_value=replace(settings,patient_record_fact_concurrency=1)), \
             patch.object(store,'call_model',side_effect=ProviderQuotaExhausted('Arrearage',400)) as model:
            store.process_step(gid)
        self.assertEqual(model.call_count,1)
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            self.assertEqual(row['status'],'failed');self.assertEqual(row['error_code'],CODE)
            items=conn.execute('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchall()
            self.assertTrue(items);self.assertTrue(all(r['status']=='pending' for r in items))
        self.assertNotIn(gid,[j['generation_id'] for j in store.pending()])
        response=self.client().post(f'/api/v1/patient-records/versions/{v}/facts/resume')
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['data']['resumed'])
        self.assertEqual(self.drain_facts(gid)['status'],'published')

    def test_auto_schedule_publish_and_version_permissions(self):
        v,run,gid=self.create_facts()
        row=self.drain_facts(gid); self.assertEqual(row['status'],'published',row['error_code'])
        self.assertEqual(json.loads(row['coverage_json'])['uncovered'],0)
        url=f'/api/v1/patient-records/versions/{v}/facts'
        response=self.client().get(url+'/summary')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.headers['cache-control'],'private, no-store')
        self.assertTrue(response.json()['data']['has_published'])
        page = self.client().get(url, params={'page_size': 1}).json()['data']
        with self.connection() as conn:
            qualities = conn.execute('SELECT quality FROM encounter_facts WHERE generation_id=%s', (gid,)).fetchall()
        self.assertEqual(page['total'], len(qualities))
        self.assertEqual(page['needs_review_total'], sum(row['quality'] == 'needs_review' for row in qualities))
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
            job=store.claim(new)
            with patch.object(store,'execute',side_effect=RuntimeError('transaction failure')):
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
            versions=store.pending_versions(); self.assertTrue(versions)
            for row in versions: store.prepare_facts(row['version_id'])
            self.assertTrue(store.pending())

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
        for row in store.pending_versions(): store.prepare_facts(row['version_id'])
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
        self.assertIsNone(self.client().get(f'/api/v1/patient-records/versions/{v2}/facts').json()['data']['total'])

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
        for row in store.pending_versions(): store.prepare_facts(row['version_id'])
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
        from tests.unit.test_patient_record_facts_fix2 import lab_model
        from tests.unit.test_patient_record_facts import snapshot as make_snapshot, unit
        # Fully synthetic native blocks keep physical names, result cells and
        # geometry separate; no opt-in patient archive is needed in CI.
        units = []
        rows = [('header', ['项目', '结果', '单位', '参考范围']),
                ('lab', ['合成检验甲', '5.25', 'g/L', '1-9']),
                ('colour', ['大便颜色', '棕色', '/', '/'])]
        for row_index, (row_name, cells) in enumerate(rows):
            for column, text in enumerate(cells):
                u = unit(text)
                u.update(unit_id=f'synthetic:{row_name}:{column}', page_no=24,
                         order_index=len(units),
                         coordinates={'bbox': [10 + column * 140, 10 + row_index * 20,
                                               100 + column * 140, 20 + row_index * 20],
                                      'can_highlight': True})
                units.append(u)
        snapshot = make_snapshot(units)
        snapshot['selected_sources'] = {'24': 'text_layer'}
        snapshot['documents'][0]['document_type'] = '检验报告'
        with patch.object(store,'load_input',return_value=snapshot), patch.object(store,'call_model',side_effect=lab_model):
            v,run,gid=self.create_facts()
            row=self.drain_facts(gid)
        self.assertEqual(row['status'],'published',row['error_code'])
        coverage=json.loads(row['coverage_json'])
        self.assertEqual(set(coverage['units']),{u['unit_id'] for u in snapshot['units']})
        data=self.client().get(f'/api/v1/patient-records/versions/{v}/facts',params={'page_size':100}).json()['data']
        fact=next(x for x in data['items'] if x['fields']['name']=='合成检验甲')
        self.assertEqual(fact['fields']['result'],'5.25')
        self.assertEqual({s['unit_id'] for s in fact['sources'] if set(s['field_spans'])&{'name','result'}},
                         {'synthetic:lab:0','synthetic:lab:1'})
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

    def test_duplicate_with_forged_source_is_isolated_before_merge(self):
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
        valid_sources={(s['unit_id'],s['page_no']) for f in all_facts[:-1] for s in f['sources']}
        rejected_unit=all_facts[-1]['source']['unit_id']
        all_facts[-1]['sources'][0]['unit_id']='forged'
        self.assertTrue(store.publish(job,results,{}))
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_facts WHERE generation_id=%s',(gid,)).fetchone()['n'],1)
            self.assertEqual(conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['current_fact_generation_id'],gid)
            sources=conn.execute('SELECT unit_id,page_no FROM encounter_fact_sources WHERE generation_id=%s',(gid,)).fetchall()
            self.assertEqual({(s['unit_id'],s['page_no']) for s in sources},valid_sources)
            generation=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            self.assertEqual(generation['status'],'published')
            self.assertEqual(json.loads(generation['coverage_json'])['units'][rejected_unit],'needs_review')
            self.assertTrue(any(x['reason_code']=='SOURCE_MEMBERSHIP_INVALID' for x in json.loads(generation['failures_json'])))

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(IdentityMergePublicationTests,name,None)


class HorizontalPublicationTests(FactStorageTests):
    def test_synthetic_horizontal_pages_publish_without_model_and_revalidate(self):
        from tests.unit.test_patient_record_facts_fix6 import measured_table, forbidden
        from copy import deepcopy
        complete = measured_table()
        html = complete['units'][0]['table_ref']['raw_structure']['html']
        # Eight literal cells with explicit alignment, plus a truncated table
        # containing headers only. Neither fixture may request a model.
        start = html.index('<tr><td>出量(ml)')
        end = html.index('</tr>', start) + len('</tr>')
        complete['units'][0]['table_ref']['raw_structure']['html'] = html[:start] + html[end:]
        truncated = deepcopy(complete)
        truncated['units'][0]['table_ref']['raw_structure']['html'] = html[:html.index('<tr><td>呼吸')] + '</table>'
        for sample, snapshot, count in [('complete', complete, 8), ('truncated', truncated, 0)]:
            with self.subTest(sample=sample), patch.object(store, 'load_input', return_value=snapshot), patch.object(store, 'call_model', side_effect=forbidden) as model:
                v, run, gid = self.create_facts()
                row = self.drain_facts(gid)
                self.assertEqual(row['status'], 'published', row['error_code'])
                self.assertEqual(json.loads(row['coverage_json'])['uncovered'], 0)
                with self.connection() as conn:
                    stored = conn.execute('SELECT payload_json FROM encounter_facts WHERE generation_id=%s', (gid,)).fetchall()
                self.assertEqual(len(stored), count)
                model.assert_not_called()

for name in dir(FactStorageTests):
    if name.startswith('test_'): setattr(HorizontalPublicationTests, name, None)


class VocabularyS3Storage(FactStorageTests):
    def pinned_generation(self,concept='bid'):
        import uuid
        from app.services import terminology_store as vocabulary
        from tests.support.vocabulary_s3 import orders
        v,run,sid=self.create()
        self.encounter([v])
        actor='s3-admin-'+uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'synthetic','admin','now','now')",(actor,actor))
            hospital=vocabulary.create_hospital_scope(conn,hospital_name='S3合成医院'+uuid.uuid4().hex,approval_basis='合成原件确认',user_id=actor)
            hospital=vocabulary.save_draft(conn,hospital['scope_id'],expected_revision=hospital['revision'],
                draft={**hospital['draft_json'],'aliases':[dict(text='院频',dimension='frequency',concept_id=concept,reason='合成人工批准')]},user_id=actor)
            release=vocabulary.publish(conn,hospital['scope_id'],expected_revision=hospital['revision'],user_id=actor)
            conn.execute("""INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,confirmed_values_json,
                modification_basis,config_version,match_result_json,confirmed_by,confirmed_at)
                VALUES(%s,%s,'[]',%s,'合成原件确认','synthetic','{}',%s,'now')""",
                (uuid.uuid4().hex,v,json.dumps([{'field':'hospital','value':hospital['hospital_name_raw'],'manual':True}]),actor))
        frozen=orders([['09:00','甲药 20mg 院频 ivgtt']],pinned=False)
        frozen['units'][0]['table_ref']['raw_structure']['rows']=[
            ['年月日时分','医师签名','医嘱内容','医师签名','执行时间','护士签名'],
            ['09:00','','甲药 20mg 院频 ivgtt','','','']]
        p=patch.object(store,'load_input',return_value=frozen);p.start();self.addCleanup(p.stop)
        self.assertEqual(self.drain(sid)['status'],'complete')
        with self.connection() as conn:
            g=conn.execute('SELECT * FROM encounter_fact_generations WHERE version_id=%s',(v,)).fetchone()
        return v,run,g,actor,hospital,release

    def publish_v2(self,actor,hospital):
        from app.services import terminology_store as vocabulary
        with self.connection() as conn:
            scope=vocabulary.get_scope(conn,hospital['scope_id'])
            scope=vocabulary.save_draft(conn,scope['scope_id'],expected_revision=scope['revision'],
                draft={**scope['draft_json'],'aliases':[dict(text='院频',dimension='frequency',concept_id='tid',reason='合成V2人工批准')]},user_id=actor)
            return vocabulary.publish(conn,scope['scope_id'],expected_revision=scope['revision'],user_id=actor)

    def list_generation(self,v,run,g):
        from app.services.patient_record_medication_service import medication_list_for_scope
        from app.services.patient_record_medication_contract import MedicationScope
        from app.services.patient_record_medication_projection import catalog_from_text
        with self.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute('SET LOCAL default_transaction_read_only=on')
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            scope=MedicationScope(encounter_id=version['encounter_id'],version_id=v,parse_run_id=run,
                generation_id=g['generation_id'],structure_id=g['structure_id'],file_sha256=version['file_sha256'],expected_page_count=4)
            return medication_list_for_scope(conn,scope,catalog_from_text('甲药\n',''),computed_at='fixed')

    def test_pending_retry_publication_and_pagination_keep_v1_new_generation_v2(self):
        from app.services.patient_record_medication_tool import slim_list,MedicationInput
        v,run,g,actor,hospital,v1=self.pinned_generation()
        self.assertEqual(json.loads(g['snapshot_json'])['terminology_context']['ref'],v1.ref)
        v2=self.publish_v2(actor,hospital);old=store.claim(g['generation_id'])
        with self.connection() as conn:conn.execute('UPDATE encounter_fact_generations SET lease_until=0 WHERE generation_id=%s',(g['generation_id'],))
        self.assertIn(g['generation_id'],[x['generation_id'] for x in store.pending()])
        self.assertFalse(store.publish(old))
        self.assertEqual(self.drain_facts(g['generation_id'])['status'],'published')
        before=self.list_generation(v,run,g)
        self.assertEqual(before['terminology_ref'],v1.ref)
        self.assertEqual(before['items'][0]['terminology']['frequency']['concept_id'],'bid')
        first=slim_list(before,MedicationInput(page_size=1))
        with self.connection() as conn:
            new=store.schedule_version(conn,v)
            newjob=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(new,)).fetchone()
        self.assertNotEqual(new,g['generation_id'])
        self.assertEqual(json.loads(newjob['snapshot_json'])['terminology_context']['ref'],v2.ref)
        self.assertEqual(self.drain_facts(new)['status'],'published')
        after=self.list_generation(v,run,g)
        self.assertEqual(after,before)
        self.assertEqual(slim_list(after,MedicationInput(page_size=1))['list_id'],first['list_id'])
        current=self.list_generation(v,run,newjob)
        self.assertEqual(current['items'][0]['terminology']['frequency']['concept_id'],'tid')
        self.assertNotEqual(current['list_id'],before['list_id'])

    def test_running_checkpoint_and_publish_revalidation_keep_release(self):
        from tests.support.vocabulary_s3 import forbidden
        v,run,g,actor,hospital,v1=self.pinned_generation();job=store.claim(g['generation_id'])
        with self.connection() as conn:
            works=conn.execute('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(g['generation_id'],)).fetchall()
        results=[(w['work_index'],facts.advance(json.loads(w['input_json']),{},v,{},forbidden)) for w in works]
        self.assertTrue(store.publish(job,results,{},finalize=False))
        self.publish_v2(actor,hospital)
        self.assertTrue(store.publish(job))
        self.assertEqual(self.list_generation(v,run,g)['terminology_ref'],v1.ref)

    def test_content_drift_still_fences_pinned_publication(self):
        v,run,g,actor,hospital,_=self.pinned_generation();job=store.claim(g['generation_id'])
        self.publish_v2(actor,hospital)
        original=store.load_input
        with patch.object(store,'load_input',return_value={**original.return_value,'failed_pages':[4]}):
            self.assertFalse(store.publish(job))
        with self.connection() as conn:
            version=conn.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            self.assertIsNone(version['current_fact_generation_id'])

    def test_source_unknown_selects_public_and_historical_manifest_does_not_upgrade(self):
        v,run,g,actor,hospital,v1=self.pinned_generation()
        with self.connection() as conn:
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            conn.execute('DELETE FROM encounter_identity_confirmations WHERE version_id=%s',(v,))
            _,_,new=store.manifest(conn,version)
            self.assertEqual(new['terminology_context']['ref']['scope_id'],'public')
            _,_,restored=store.manifest(conn,version,pinned=json.loads(g['snapshot_json']))
            self.assertEqual(restored['terminology_context']['ref'],v1.ref)
            legacy={k:value for k,value in restored.items() if k!='terminology_context'}
            _,h1,_=store.manifest(conn,version,pinned=legacy)
        self.publish_v2(actor,hospital)
        with self.connection() as conn:
            _,h2,replayed=store.manifest(conn,version,pinned=legacy)
        self.assertEqual(h1,h2);self.assertNotIn('terminology_context',replayed)

    def test_two_upload_sources_same_alias_stay_isolated(self):
        va,ra,ga,actor,scope,_=self.pinned_generation()
        vb,rb,gb,_,_,_=self.pinned_generation('qid')
        self.publish_v2(actor,scope)
        self.assertEqual(self.drain_facts(ga['generation_id'])['status'],'published')
        self.assertEqual(self.drain_facts(gb['generation_id'])['status'],'published')
        self.assertEqual(self.list_generation(va,ra,ga)['items'][0]['terminology']['frequency']['concept_id'],'bid')
        self.assertEqual(self.list_generation(vb,rb,gb)['items'][0]['terminology']['frequency']['concept_id'],'qid')

for name in dir(FactStorageTests):
    if name.startswith('test_'):setattr(VocabularyS3Storage,name,None)
