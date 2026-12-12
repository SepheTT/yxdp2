"""Fenced structure tasks, atomic publication, version-bound API and replay."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
from unittest.mock import patch, AsyncMock
import fitz
from tests.unit import test_patient_record_api as api
from tests.unit.test_patient_record_structure import semantic_double
from app.services import patient_record_processing as parse
from app.services import patient_record_structure_storage as store


class StructureStorageTests(api.PatientRecordApiTests):
    def setUp(self):
        super().setUp()
        self.patches=[patch.object(parse,'get_conn',self.connection),patch.object(store,'get_conn',self.connection),
                      patch.object(store,'call_model',side_effect=semantic_double)]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)

    def create(self):
        with fitz.open() as doc:
            for i in range(4):
                doc.new_page().insert_text((50,50),'Independent document text '+str(i))
            response=self.upload(payload=doc.tobytes())
        self.assertEqual(response.status_code,200,response.text)
        v=response.json()['data']['version_id']
        with self.connection() as conn:
            run=conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['parse_run_id']
            batches=conn.execute('SELECT batch_id FROM patient_record_parse_batches WHERE parse_run_id=%s',(run,)).fetchall()
        for b in batches: parse.process_batch(b['batch_id'])
        with self.connection() as conn:
            task=conn.execute('SELECT * FROM patient_record_structures WHERE version_id=%s',(v,)).fetchone()
        self.assertIsNotNone(task)
        return v,run,task['structure_id']

    def drain(self,sid):
        for _ in range(100):
            store.process_step(sid)
            with self.connection() as conn:
                row=conn.execute('SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
            if row['status'] in ('complete','failed'): return row
        self.fail('structure queue did not converge')

    def test_auto_schedule_checkpoint_resume_and_read(self):
        v,run,sid=self.create()
        store.process_step(sid)
        with self.connection() as conn:
            first=conn.execute('SELECT state_json FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
        self.assertIsNotNone(json.loads(first['state_json'])['nodes'])  # no strong gaps: no boundary calls
        row=self.drain(sid); self.assertEqual(row['status'],'complete',row['error_code'])
        base=f'/api/v1/patient-records/versions/{v}'
        result=self.client().get(base+'/documents')
        self.assertEqual(result.status_code,200,result.text)
        data=result.json()['data']; self.assertEqual(data['coverage']['uncovered'],0)
        self.assertEqual(data['parse_run_id'],run)
        node=data['items'][0]
        response=self.client().get(base+'/documents/'+node['document_id'])
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['data']['units'])
        self.assertEqual(self.client().get(base+'/progress').json()['data']['document_structure']['status'],'complete')
        with patch.object(store,'call_model',side_effect=AssertionError('read/re-delivery must not call model')):
            store.process_step(sid)
            self.assertEqual(self.client().get(base+'/documents').status_code,200)

    def test_one_job_steps_until_complete_within_budget(self):
        _,_,sid=self.create()
        store.process_steps(sid,budget=0)  # an exhausted budget still runs exactly one checkpointed step
        with self.connection() as conn:
            row=conn.execute('SELECT status,state_json FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
        self.assertEqual(row['status'],'pending')
        self.assertIsNotNone(json.loads(row['state_json'])['nodes'])
        store.process_steps(sid)
        with self.connection() as conn:
            row=conn.execute('SELECT status,error_code FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
        self.assertEqual(row['status'],'complete',row['error_code'])

    def test_old_ruleset_pending_running_complete_are_replaced_on_dispatch(self):
        from app.services import patient_record_structure as structure
        for status in ('pending','running','complete'):
            with self.subTest(status=status):
                with patch.object(structure,'RULESET','patient_document_structure/1'):
                    v,run,sid=self.create()
                    if status=='complete': self.drain(sid)
                    elif status=='running': store.claim(sid)
                for row in store.pending_versions(): store.prepare_structure(row['version_id'])
                queued=store.pending()
                with self.connection() as conn:
                    old=conn.execute('SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
                    current=store.current_row(conn,v,run)
                self.assertEqual(old['status'],'complete' if status=='complete' else 'superseded')
                self.assertIsNone(old['lease_token'])
                self.assertNotEqual(current['structure_id'],sid)
                self.assertEqual(json.loads(current['state_json']),{'ruleset':structure.RULESET})
                self.assertIn(current['structure_id'],[j['structure_id'] for j in queued])
                self.assertEqual(self.drain(current['structure_id'])['status'],'complete')
                self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v}/documents/{sid}:0').status_code,404)

    def test_old_task_redelivery_rebuilds_before_any_model_call(self):
        from app.services import patient_record_structure as structure
        with patch.object(structure,'RULESET','patient_document_structure/1'):
            v,run,sid=self.create()
            store.process_step(sid)
        with patch.object(store,'call_model',side_effect=AssertionError('stale snapshot must not reach model')):
            store.process_step(sid)
        with self.connection() as conn:
            old=conn.execute('SELECT status FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
            current=store.current_row(conn,v,run)
        self.assertEqual(old['status'],'superseded')
        self.assertEqual(self.drain(current['structure_id'])['status'],'complete')

    def upgrade_from(self,old_ruleset):
        from app.services import patient_record_structure as structure
        with patch.object(structure,'RULESET',old_ruleset):
            v,run,sid=self.create(); old=self.drain(sid)
        self.assertEqual(old['status'],'complete',old['error_code'])
        store.prepare_structure(v)
        with self.connection() as conn: current=store.current_row(conn,v,run)
        self.assertNotEqual(current['structure_id'],sid)
        return sid,json.loads(old['state_json']),current['structure_id']

    def test_upgrade_reuses_previous_ruleset_answers_without_model_calls(self):
        sid,old_state,new_sid=self.upgrade_from('patient_document_structure/4')
        self.assertTrue(any(n['type_source']=='model' for n in old_state['nodes']))
        with patch.object(store,'call_model',side_effect=AssertionError('carried-over answers must not call the model')):
            row=self.drain(new_sid)
        self.assertEqual(row['status'],'complete',row['error_code'])
        state=json.loads(row['state_json'])
        self.assertEqual(state['inherited']['from_structure_id'],sid)
        self.assertEqual(state['inherited']['from_ruleset'],'patient_document_structure/4')
        self.assertEqual([(n['unit_ids'],n['document_type']) for n in state['nodes']],
                         [(n['unit_ids'],n['document_type']) for n in old_state['nodes']])

    def test_upgrade_from_an_undeclared_ruleset_asks_the_model_again(self):
        _,old_state,new_sid=self.upgrade_from('patient_document_structure/3')
        with patch.object(store,'call_model',side_effect=semantic_double) as model:
            row=self.drain(new_sid)
        self.assertEqual(row['status'],'complete',row['error_code'])
        self.assertTrue(model.called)
        self.assertNotIn('inherited',json.loads(row['state_json']))

    def all_pending_versions(self):
        # pending_versions() pages through a shared test DB; collect every page.
        found=[]; after=''
        while True:
            page=[r['version_id'] for r in store.pending_versions(after=after)]
            # scan() wraps to the first page after the last one; stop there.
            if not page or (after and page[0]<=after): return found
            found+=page; after=page[-1]

    def test_ruleset_upgrade_rollback_upgrade_revives_completed_rows_in_place(self):
        from app.services import patient_record_structure as structure
        ids={}; published={}
        for ruleset in ('patient_document_structure/3','patient_document_structure/4',
                        'patient_document_structure/3','patient_document_structure/4'):
            with self.subTest(ruleset=ruleset), patch.object(structure,'RULESET',ruleset):
                if not ids:
                    v,run,sid=self.create()
                else:
                    self.assertIn(v,self.all_pending_versions())
                    with patch.object(store,'call_model',side_effect=AssertionError('scheduling must not call model')):
                        store.prepare_structure(v)
                    with self.connection() as conn:
                        sid=store.current_row(conn,v,run)['structure_id']
                with self.connection() as conn:
                    rows=conn.execute('SELECT * FROM patient_record_structures WHERE version_id=%s',(v,)).fetchall()
                    usable=[r for r in rows if r['status']!='superseded']
                    target=next(r for r in usable if r['structure_id']==sid)
                    self.assertEqual(len(usable),2 if ids and ruleset not in ids else 1)
                    self.assertEqual(json.loads(target['state_json'])['ruleset'],ruleset)
                    self.assertIn(target['status'],('complete','pending'))
                    self.assertEqual(len(rows),len(set(ids)|{ruleset}))
                    if ruleset in ids:
                        self.assertEqual(sid,ids[ruleset])
                        self.assertEqual(target['status'],'complete')
                        for key in ('state_json','result_json','artifact_path','artifact_sha256','created_at'):
                            self.assertEqual(target[key],published[ruleset][key])
                        generation=conn.execute('SELECT structure_id FROM encounter_fact_generations WHERE version_id=%s AND structure_id=%s',
                                                (v,sid)).fetchone()
                        self.assertEqual(generation['structure_id'],sid)
                    version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
                    self.assertEqual(store.schedule(conn,version),sid)
                self.assertNotIn(v,self.all_pending_versions())
                ids[ruleset]=sid
                published[ruleset]=self.drain(sid)
                self.assertEqual(published[ruleset]['status'],'complete')
                data=self.client().get(f'/api/v1/patient-records/versions/{v}/documents').json()['data']
                self.assertTrue(data['items'])
                self.assertEqual(data['document_structure']['status'],'complete')

    def test_superseded_unfinished_or_invalid_publication_restarts_pending(self):
        from app.services import patient_record_structure as structure
        for prior in ('running','failed','missing_result','incomplete_result','missing_complete',
                      'wrong_ruleset','corrupt_artifact'):
            with self.subTest(prior=prior):
                v,run,sid=self.create()
                if prior not in ('running','failed'):
                    self.assertEqual(self.drain(sid)['status'],'complete')
                elif prior=='running':
                    store.process_step(sid)  # A saved, unfinished checkpoint.
                with self.connection() as conn:
                    row=conn.execute('SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
                    state=json.loads(row['state_json'])
                    if prior=='missing_complete': state.pop('complete')
                    if prior=='wrong_ruleset': state['ruleset']='patient_document_structure/old'
                    result=None if prior=='missing_result' else '{}' if prior=='incomplete_result' else row['result_json']
                    artifact='missing-structure-artifact.json' if prior=='corrupt_artifact' else row['artifact_path']
                    conn.execute("""UPDATE patient_record_structures SET status='superseded',attempts=3,
                        lease_token='expired-worker',lease_until=9999999999,error_code='STRUCTURE_STEP_FAILED',
                        state_json=%s,result_json=%s,artifact_path=%s WHERE structure_id=%s""",
                        (json.dumps(state),result,artifact,sid))
                self.assertIn(v,self.all_pending_versions())
                store.prepare_structure(v)
                with self.connection() as conn:
                    row=store.current_row(conn,v,run)
                    self.assertEqual(row['structure_id'],sid)
                    self.assertEqual((row['status'],row['attempts'],row['lease_until']),('pending',0,0))
                    self.assertEqual(json.loads(row['state_json']),{'ruleset':structure.RULESET})
                    for key in ('lease_token','error_code','result_json','artifact_path','artifact_sha256'):
                        self.assertIsNone(row[key],key)
                self.assertIn(sid,[r['structure_id'] for r in store.pending()])
                self.assertEqual(self.drain(sid)['status'],'complete')

    def test_ruleset_roundtrip_requeues_unfinished_row_and_fences_old_lease(self):
        from app.services import patient_record_structure as structure
        with patch.object(structure,'RULESET','patient_document_structure/3'):
            v,run,sid3=self.create()
            self.assertEqual(self.drain(sid3)['status'],'complete')
        with patch.object(structure,'RULESET','patient_document_structure/4'):
            store.prepare_structure(v)
            with self.connection() as conn: sid4=store.current_row(conn,v,run)['structure_id']
            old=store.claim(sid4)
        with patch.object(structure,'RULESET','patient_document_structure/3'):
            store.prepare_structure(v)
        with patch.object(structure,'RULESET','patient_document_structure/4'):
            self.assertIn(v,self.all_pending_versions())
            store.prepare_structure(v)
            with self.connection() as conn:
                current=store.current_row(conn,v,run)
                usable=conn.execute("SELECT structure_id FROM patient_record_structures WHERE version_id=%s AND status IN ('complete','pending')",(v,)).fetchall()
            self.assertEqual({r['structure_id'] for r in usable},{sid3,sid4})
            self.assertEqual((current['status'],current['attempts'],current['lease_until']),('pending',0,0))
            self.assertIsNone(current['lease_token'])
            self.assertFalse(store.publish(old,{},None))
            self.assertEqual(self.drain(sid4)['status'],'complete')

    def assert_readable_publication(self,v,run,sid,*,rebuilding):
        base=f'/api/v1/patient-records/versions/{v}'
        response=self.client().get(base+'/documents')
        self.assertEqual(response.status_code,200,response.text)
        data=response.json()['data']
        self.assertEqual(data['structure_id'],sid)
        self.assertEqual(data['document_structure']['status'],'complete')
        self.assertEqual(data['document_structure']['rebuilding'],rebuilding)
        self.assertTrue(data['items'])
        self.assertTrue(all(n['document_id'].startswith(sid+':') for n in data['items']))
        node=data['items'][0]
        content=self.client().get(base+'/documents/'+node['document_id'])
        self.assertEqual(content.status_code,200,content.text)
        self.assertEqual(content.json()['data']['document']['document_id'],node['document_id'])
        self.assertTrue(content.json()['data']['units'])
        # The API search and its completeness gate share this same fallback directory.
        search=self.client().get(base+'/search',params={'q':'Independent'}).json()['data']
        self.assertTrue(search['completeness']['directory_complete'])
        self.assertTrue(search['items'])
        self.assertTrue(all(n['document']['document_id'].startswith(sid+':') for n in search['items']))
        from app.services import patient_record_facts_storage as facts,patient_record_versions as versions
        with self.connection() as conn,patch.object(facts,'facts_enabled',return_value=False):
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            bound=parse.bound_run(conn,version)
            self.assertTrue(facts.run_ready(conn,version,bound))
            self.assertTrue(versions.list_processing_view(conn,version)['classification']['run_ready'])
            self.assertEqual(store.readable_row(conn,v,run)['structure_id'],sid)
        return data

    def test_upgrade_pending_running_failed_keep_old_ids_then_publish_switches(self):
        from app.services import patient_record_structure as structure,patient_record_facts_storage as facts
        with patch.object(structure,'RULESET','patient_document_structure/old'):
            v,run,old=self.create()
            self.assertEqual(self.drain(old)['status'],'complete')
            with self.connection() as conn:
                generation=conn.execute("UPDATE encounter_fact_generations SET status='published' WHERE structure_id=%s RETURNING generation_id",(old,)).fetchone()
                conn.execute('UPDATE encounter_versions SET current_fact_generation_id=%s WHERE version_id=%s',
                             (generation['generation_id'],v))
        # Even before dispatch schedules the replacement, the prior publication is readable.
        self.assert_readable_publication(v,run,old,rebuilding=True)
        store.prepare_structure(v)
        with self.connection() as conn:
            new=store.current_row(conn,v,run)['structure_id']
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            generation=facts.current_for_run(conn,version,parse.bound_run(conn,version))
            self.assertEqual(generation['structure_id'],old)
        self.assert_readable_publication(v,run,old,rebuilding=True)
        store.claim(new)
        self.assert_readable_publication(v,run,old,rebuilding=True)
        with self.connection() as conn:
            conn.execute("UPDATE patient_record_structures SET status='failed',lease_token=NULL,error_code='STRUCTURE_STEP_FAILED' WHERE structure_id=%s",(new,))
        self.assert_readable_publication(v,run,old,rebuilding=True)
        with self.connection() as conn: store.retry_structure(conn,new)
        self.assertEqual(self.drain(new)['status'],'complete')
        self.assert_readable_publication(v,run,new,rebuilding=False)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM patient_record_structures WHERE structure_id=%s',(old,)).fetchone()['status'],'superseded')
            self.assertTrue(conn.execute('SELECT 1 FROM encounter_fact_generations WHERE structure_id=%s',(old,)).fetchone())
        self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v}/documents/{old}:0').status_code,404)

    def test_changed_page_manifest_keeps_completed_directory_until_publish(self):
        v,run,old=self.create(); self.drain(old)
        with self.connection() as conn:
            conn.execute("UPDATE document_parse_pages SET status='retry_pending' WHERE parse_run_id=%s AND page_no=1",(run,))
        self.assert_readable_publication(v,run,old,rebuilding=True)
        with self.connection() as conn:
            conn.execute("UPDATE document_parse_pages SET status='low_confidence' WHERE parse_run_id=%s AND page_no=1",(run,))
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            new=store.schedule(conn,version)
        self.assertNotEqual(new,old)
        self.assert_readable_publication(v,run,old,rebuilding=True)
        self.assertEqual(self.drain(new)['status'],'complete')
        self.assert_readable_publication(v,run,new,rebuilding=False)

    def test_retirement_failure_rolls_back_new_publication_and_preserves_old(self):
        from app.services import patient_record_structure as structure
        with patch.object(structure,'RULESET','patient_document_structure/old'):
            v,run,old=self.create(); self.drain(old)
        store.prepare_structure(v)
        with self.connection() as conn: new=store.current_row(conn,v,run)['structure_id']
        retire=store.supersede_others
        def fail(conn,*args):
            # New complete is still invisible to independent readers until retirement commits.
            self.assert_readable_publication(v,run,old,rebuilding=True)
            retire(conn,*args)
            raise RuntimeError('injected retirement failure')
        with patch.object(store,'supersede_others',side_effect=fail):
            self.assertEqual(self.drain(new)['status'],'failed')
        self.assert_readable_publication(v,run,old,rebuilding=True)
        with self.connection() as conn: store.retry_structure(conn,new)
        self.assertEqual(self.drain(new)['status'],'complete')

    def test_permissions_version_binding_void_and_history(self):
        v,run,sid=self.create(); self.drain(sid)
        base=f'/api/v1/patient-records/versions/{v}'
        node=self.client().get(base+'/documents').json()['data']['items'][0]['document_id']
        v2,_,sid2=self.create(); self.drain(sid2)
        self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v2}/documents/{node}').status_code,404)
        for who,role,profile,status in ((self.other,'member','standard',404),(self.other,'admin','standard',200),
                (self.owner,'viewer','standard',200),(self.owner,'admin','chat_first',403)):
            for path in ('/documents','/documents/'+node):
                self.assertEqual(self.client(who,role,profile).get(base+path).status_code,status)
        self.assertEqual(self.client().get(base+'/documents',params={'parse_run_id':'wrong'}).status_code,404)
        self.client().post(base+'/void',json={'revision':1})
        self.assertTrue(self.client().get(base+'/documents').json()['data']['voided'])
        self.assertEqual(self.client().get(base+'/documents/'+node).status_code,200)

    def test_failure_retains_readable_second_layer_and_retry(self):
        v,run,sid=self.create()
        with patch.object(store,'call_model',side_effect=ValueError('MODEL_MOCK_REJECTED')):
            self.drain(sid)
        base=f'/api/v1/patient-records/versions/{v}'
        data=self.client().get(base+'/progress').json()['data']
        self.assertEqual(data['recognition_status'],'complete')
        self.assertEqual(data['document_structure']['status'],'failed')
        self.assertEqual(data['document_structure']['error_code'],'MODEL_MOCK_REJECTED')
        self.assertEqual(self.client().get(base+'/pages/1/content').status_code,200)
        with self.connection() as conn: store.retry_structure(conn,sid)
        self.assertEqual(self.drain(sid)['status'],'complete')

    def test_expired_lease_stale_publish_and_dispatch(self):
        _,_,sid=self.create()
        old=store.claim(sid)
        self.assertIsNone(store.claim(sid))
        with self.connection() as conn:
            conn.execute('UPDATE patient_record_structures SET lease_until=0 WHERE structure_id=%s',(sid,))
        store.pending()
        newer=store.claim(sid)
        self.assertNotEqual(newer['lease_token'],old['lease_token'])
        self.assertFalse(store.publish(old,{},None))
        with self.connection() as conn:
            conn.execute('UPDATE patient_record_structures SET lease_until=0 WHERE structure_id=%s',(sid,))
        redis=AsyncMock()
        asyncio.run(store.dispatch({'redis':redis}))
        self.assertTrue(redis.enqueue_job.called)
        self.assertEqual(redis.enqueue_job.call_args.kwargs['_queue_name'],parse.QUEUE)
        self.assertEqual(self.drain(sid)['status'],'complete')

    def test_old_document_survives_new_input_only_until_replacement_completes(self):
        v,run,sid=self.create(); self.drain(sid)
        base=f'/api/v1/patient-records/versions/{v}'
        before=self.client().get(base+'/documents').json()['data']
        node=before['items'][0]['document_id']
        old=self.client().get(base+'/documents/'+node).json()['data']['units']
        with self.connection() as conn:
            conn.execute("UPDATE document_parse_pages SET status='failed' WHERE parse_run_id=%s AND page_no=4",(run,))
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            new_id=store.schedule(conn,version)
        self.assertNotEqual(new_id,sid)
        fallback=self.client().get(base+'/documents').json()['data']
        self.assertEqual(fallback['items'],before['items'])
        self.assertTrue(fallback['document_structure']['rebuilding'])
        self.assertEqual(self.client().get(base+'/documents/'+node).json()['data']['units'],old)
        self.drain(new_id)
        self.assertEqual(self.client().get(base+'/documents/'+node).status_code,404)
        current=self.client().get(base+'/documents').json()['data']
        self.assertNotEqual(current['items'][0]['document_id'],node)
        self.assertEqual(current['failed_pages'],[4])

    def test_real_registry_routes_and_missing_model_without_remote(self):
        from app.services import patient_record_models as models
        from app.services import llm_registry_service as registry
        with self.connection() as conn:
            with self.assertRaisesRegex(ValueError,'DEFAULT_CHAT_MODEL_NOT_REGISTERED'):
                models.ensure_patient_record_task_routes(conn)
            conn.execute("""INSERT INTO llm_provider(provider_id,provider_name,display_name,api_base,api_key_cipher,api_key_kid)
                VALUES('prp-provider','prp-provider','test','http://127.0.0.1:19999','test-cipher','test-kid')""")
            conn.execute("""INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,is_default_chat)
                VALUES('other','prp-provider','other','other','test default',true),
                ('qwen','prp-provider','qwen','qwen3.8-27b','test qwen',false)""")
            models.ensure_patient_record_task_routes(conn)
            models.ensure_patient_record_task_routes(conn)
            routes=conn.execute('SELECT task_name,model_id FROM llm_task_routing').fetchall()
            self.assertEqual({r['task_name']:r['model_id'] for r in routes},{t:'other' for t in models.TASKS})
            self.assertEqual(conn.execute('SELECT model_id FROM llm_model_registry WHERE is_default_chat').fetchone()['model_id'],'other')
            # Dedicated worker resolves exactly, independently of global registry rollout mode.
            with patch.object(registry,'_resolved_from_row',return_value=type('Target',(),{
                'model_name':'qwen3.8-27b','api_base':'http://127.0.0.1:19999'})()):
                self.assertEqual(models.resolve_model(conn,models.IDENTITY_TASK).model_name,'qwen3.8-27b')
            conn.execute('DELETE FROM llm_task_routing')
            conn.execute('DELETE FROM llm_model_registry')
            conn.execute('DELETE FROM llm_provider')

    def test_publication_rollback_and_corrupt_artifact(self):
        v,_,sid=self.create()
        original=store.execute
        def fail(conn,sql,args=()):
            if 'result_json=' in sql: raise RuntimeError('injected publication failure')
            return original(conn,sql,args)
        with patch.object(store,'execute',side_effect=fail):
            self.drain(sid)
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
            self.assertIsNone(row['result_json'])
            store.retry_structure(conn,sid)
        self.assertEqual(self.drain(sid)['status'],'complete')
        from pathlib import Path
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
        path=Path(row['artifact_path']); before=path.read_bytes()
        try:
            path.write_text('{}')
            self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v}/documents').status_code,409)
        finally: path.write_bytes(before)

    def create_unreadable(self):
        # Every delivery fails, including both automatic retries: recognition ends with no usable page.
        with patch.object(parse,'parse_batch',side_effect=ValueError('injected recognition failure')):
            with fitz.open() as doc:
                for i in range(3): doc.new_page().insert_text((50,50),'Unreadable page '+str(i))
                response=self.upload(payload=doc.tobytes())
            v=response.json()['data']['version_id']
            for _ in range(parse.MAX_RETRIES+1):
                with self.connection() as conn:
                    run=conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()['parse_run_id']
                    conn.execute('UPDATE patient_record_parse_batches SET available_at=0 WHERE parse_run_id=%s',(run,))
                    batches=conn.execute("SELECT batch_id FROM patient_record_parse_batches WHERE parse_run_id=%s AND status='pending'",(run,)).fetchall()
                for b in batches: parse.process_batch(b['batch_id'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT parse_status FROM document_parse_runs WHERE parse_run_id=%s',(run,)).fetchone()['parse_status'],'failed')
            task=conn.execute('SELECT * FROM patient_record_structures WHERE version_id=%s',(v,)).fetchone()
        return v,run,task

    def test_unreadable_recognition_settles_structure_and_retried_pages_rebuild_it(self):
        v,run,task=self.create_unreadable()
        self.assertEqual((task['status'],task['error_code']),('failed','STRUCTURE_NO_READABLE_PAGES'))
        self.assertNotIn(task['structure_id'],[j['structure_id'] for j in store.pending()])
        base=f'/api/v1/patient-records/versions/{v}'
        data=self.client().get(base+'/progress').json()['data']
        self.assertEqual(data['recognition_status'],'complete')
        self.assertEqual((data['document_structure']['status'],data['document_structure']['error_code']),
                         ('failed','STRUCTURE_NO_READABLE_PAGES'))
        retried=self.client().post(base+'/retry',json={'page_numbers':[1,2,3]})
        self.assertEqual(retried.json()['data']['scheduled_pages'],[1,2,3])
        with self.connection() as conn:
            batches=conn.execute("SELECT batch_id FROM patient_record_parse_batches WHERE parse_run_id=%s AND status='pending'",(run,)).fetchall()
        for b in batches: parse.process_batch(b['batch_id'])
        with self.connection() as conn:
            current=store.current_row(conn,v,run)
        self.assertNotEqual(current['structure_id'],task['structure_id'])
        self.assertEqual(self.drain(current['structure_id'])['status'],'complete')
        self.assertEqual(self.client().get(base+'/documents').json()['data']['failed_pages'],[])

    def test_already_stuck_unreadable_structure_heals_through_dispatch_even_when_voided(self):
        for void in (False,True):
            with self.subTest(voided=void):
                v,_,task=self.create_unreadable(); sid=task['structure_id']
                with self.connection() as conn:
                    # Shape left by the old schedule(): queued as work, never claimed.
                    conn.execute("UPDATE patient_record_structures SET status='pending',error_code=NULL,attempts=0 WHERE structure_id=%s",(sid,))
                if void:
                    self.assertEqual(self.client().post(f'/api/v1/patient-records/versions/{v}/void',json={'revision':1}).status_code,200)
                self.assertIn(sid,[j['structure_id'] for j in store.pending()])
                with patch.object(store,'call_model',side_effect=AssertionError('nothing to structure')):
                    store.process_step(sid)
                with self.connection() as conn:
                    row=conn.execute('SELECT * FROM patient_record_structures WHERE structure_id=%s',(sid,)).fetchone()
                self.assertEqual((row['status'],row['error_code']),('failed','STRUCTURE_NO_READABLE_PAGES'))
                self.assertNotIn(sid,[j['structure_id'] for j in store.pending()])


for name in dir(api.PatientRecordApiTests):
    if name.startswith('test_'): setattr(StructureStorageTests,name,None)
