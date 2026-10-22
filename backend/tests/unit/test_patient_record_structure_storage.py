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
                self.assertEqual(old['status'],'superseded')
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

    def test_old_document_survives_new_input_generation_without_latest_fallback(self):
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
        self.assertEqual(self.client().get(base+'/documents').json()['data']['items'],[])
        self.drain(new_id)
        self.assertEqual(self.client().get(base+'/documents/'+node).json()['data']['units'],old)
        current=self.client().get(base+'/documents').json()['data']
        self.assertNotEqual(current['items'][0]['document_id'],node)
        self.assertEqual(current['failed_pages'],[4])

    def test_real_registry_routes_and_missing_model_without_remote(self):
        from app.services import patient_record_models as models
        from app.services import llm_registry_service as registry
        with self.connection() as conn:
            with self.assertRaisesRegex(ValueError,'QWEN_NOT_REGISTERED'):
                models.ensure_patient_record_task_routes(conn)
            conn.execute("""INSERT INTO llm_provider(provider_id,provider_name,display_name,api_base,api_key_cipher,api_key_kid)
                VALUES('prp-provider','prp-provider','test','http://127.0.0.1:19999','test-cipher','test-kid')""")
            conn.execute("""INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,is_default_chat)
                VALUES('other','prp-provider','other','other','test default',true),
                ('qwen','prp-provider','qwen','qwen3.8-27b','test qwen',false)""")
            models.ensure_patient_record_task_routes(conn)
            models.ensure_patient_record_task_routes(conn)
            routes=conn.execute('SELECT task_name,model_id FROM llm_task_routing').fetchall()
            self.assertEqual({r['task_name']:r['model_id'] for r in routes},{t:'qwen' for t in models.TASKS})
            self.assertEqual(conn.execute('SELECT model_id FROM llm_model_registry WHERE is_default_chat').fetchone()['model_id'],'other')
            # Dedicated worker resolves exactly, independently of global registry rollout mode.
            with patch.object(registry,'_resolved_from_row',return_value=type('Target',(),{
                'model_name':models.MODEL,'api_base':'http://127.0.0.1:19999'})()):
                self.assertEqual(models.resolve_model(conn,models.IDENTITY_TASK).model_name,models.MODEL)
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
