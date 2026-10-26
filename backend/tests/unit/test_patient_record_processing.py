"""M2-B durable transcription; only the dedicated test database and OCR replays."""
from tests.support.real_recording import require_real_recording
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import json
import fitz
from pathlib import Path
from unittest.mock import patch, AsyncMock

from tests.unit import test_patient_record_api as api_tests
from tests.unit.test_patient_record_pages import sample, policy, FIXTURES
from app.services import patient_record_pages as pages
from app.services import patient_record_processing as service


class PatientRecordProcessingTests(api_tests.PatientRecordApiTests):
    # Reuse M1's isolated schema/client helpers without duplicating inherited tests.
    def setUp(self):
        super().setUp()
        with self.connection() as conn:
            conn.execute('DELETE FROM patient_record_parse_batches')
        self.patches = [patch.object(service, 'get_conn', self.connection),
                        patch.object(service, 'processing_policy', return_value=policy()),
                        patch('app.parsing.vlm_ocr_parser._post_layout_parsing_with_retries', side_effect=AssertionError('real OCR forbidden'))]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def create(self, n=2):
        response = self.upload(payload=sample(n).read_bytes())
        self.assertEqual(response.status_code, 200, response.text)
        self.version = response.json()['data']['version_id']
        self.base = f'/api/v1/patient-records/versions/{self.version}'
        with self.connection() as conn:
            return conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s', (self.version,)).fetchone()['parse_run_id']

    def drain(self, limit=100):
        for _ in range(limit):
            with self.connection() as conn:
                conn.execute("UPDATE patient_record_parse_batches SET available_at=0 WHERE status='pending'")
            pending = service.pending_batches()
            if not pending:
                return
            for row in pending:
                service.process_batch(row['batch_id'])
        self.fail('queue did not converge')

    def progress(self):
        response = self.client().get(self.base + '/progress')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_long_record_resume_duplicate_and_complete_units(self):
        run = self.create(3)
        replay = pages.ReplayOCR(require_real_recording(FIXTURES / 's3_mineru_table_first.json'))
        with patch.object(pages, 'parse_ocr_batch', side_effect=replay) as calls:
            jobs = service.pending_batches()
            for job in jobs[:3]:
                service.process_batch(job['batch_id'])
            completed = self.progress()['processed_pages']
            self.assertGreater(completed, 0)
            before = calls.call_count
            for job in jobs[:3]:
                service.process_batch(job['batch_id'])
            self.assertEqual(calls.call_count, before)
            self.drain()
            called_pages = [n for c in calls.call_args_list for n in c.kwargs['physical_pages']]
            self.assertEqual(len(called_pages), len(set(called_pages)))
        with patch.object(pages, 'parse_ocr_batch', side_effect=replay):
            expected = pages.parse_patient_record(sample(3), policy=policy())
        with self.connection() as conn:
            stored = conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no', (run,)).fetchall()
            self.assertEqual([p['page_no'] for p in stored], list(range(1,120)))
            units = conn.execute('SELECT * FROM document_content_units WHERE parse_run_id=%s', (run,)).fetchall()
            self.assertEqual(len(units), sum(len(p.blocks)+len(p.tables)+len(p.image_regions)+len(p.unrecognized_regions) for p in expected.pages))
            for actual, wanted in zip(stored, expected.pages):
                payload = json.loads(Path(actual['artifact_path']).read_text())
                self.assertEqual(payload['selected_text'], wanted.selected_text)
                self.assertEqual(payload['quality_signals'], pages.asdict(wanted)['quality_signals'])
                self.assertEqual(service.file_hash(Path(actual['artifact_path'])), actual['artifact_sha256'])
                self.assertTrue(Path(actual['raw_response_path']).is_file())
                self.assertEqual(service.file_hash(Path(actual['raw_response_path'])),actual['raw_response_sha256'])
                raw=json.loads(Path(actual['raw_response_path']).read_text())
                self.assertEqual(pages._hash(raw['payload']),actual['raw_response_hash'])
                self.assertTrue(any(actual['page_no'] in mapping for mapping in raw['batch_mappings']))
                for unit in (u for u in units if u['page_no']==wanted.page_no):
                    source=json.loads(unit['source_json'])
                    original=json.loads(json.dumps(pages.asdict(getattr(wanted,source['collection'])[source['index']])))
                    content=json.loads(unit['content_json'])
                    if source['collection']=='blocks':
                        self.assertEqual(unit['full_text'],original['text'])
                    original.pop('raw_response_ref',None)
                    content.pop('raw_response_ref',None)
                    self.assertEqual(content,original)

        progress = self.progress()
        self.assertEqual((progress['total_pages'], progress['processed_pages'], progress['pending_pages']), (119,119,0))
        self.assertEqual(progress['low_confidence_pages'], 6)
        self.assertEqual(progress['needs_review_pages'], 59)  # existing 58 + coverage p55

    def test_empty_page_singleton_retry_and_exhaustion(self):
        for always in (False, True):
            run = self.create()
            replay = pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
            seen = []
            def empty(path, *, physical_pages):
                seen.append(physical_pages)
                parsed = replay(path, physical_pages=physical_pages)
                if 3 in physical_pages and (always or len(physical_pages)>1):
                    parsed.pages[physical_pages.index(3)]['text'] = ''
                return parsed
            with patch.object(pages, 'parse_ocr_batch', side_effect=empty):
                self.drain()
            self.assertEqual(seen[1:], [[3], [3]] if always else [[3]])
            progress = self.progress()
            self.assertEqual(progress['failed_pages'], int(always))
            with self.connection() as conn:
                page = conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s AND page_no=3', (run,)).fetchone()
            self.assertEqual(page['attempts'], 3 if always else 2)
            if always:
                self.assertEqual(page['quality_grade'], '识别失败')
                self.assertIn('空正文', page['failure_reason'])

    def test_manual_retry_scope_and_permissions(self):
        run = self.create()
        replay = pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        with patch.object(pages, 'parse_ocr_batch', side_effect=RuntimeError('secret provider error')):
            self.drain()
        for user, role, profile, read, write in [(self.owner,'member','standard',200,200),
                (self.other,'member','standard',404,404), (self.other,'admin','standard',200,200),
                (self.owner,'viewer','standard',200,403), (self.owner,'admin','chat_first',403,403)]:
            client = self.client(user, role, profile)
            for suffix in ('/progress','/pages','/pages/3/content'):
                self.assertEqual(client.get(self.base+suffix).status_code, read)
            self.assertEqual(client.post(self.base+'/retry', json={'page_numbers':[3]}).status_code, write)
        with patch.object(pages, 'parse_ocr_batch', side_effect=replay) as calls:
            self.drain()
            self.assertEqual([c.kwargs['physical_pages'] for c in calls.call_args_list], [[3]])
        self.client().post(self.base+'/retry', json={'page_numbers':[3]})
        self.assertEqual(self.progress()['failed_pages'], 16)
        self.assertEqual(self.progress()['pending_pages'], 0)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT attempts FROM document_parse_pages WHERE parse_run_id=%s AND page_no=3',(run,)).fetchone()['attempts'], 4)
        self.assertEqual(self.client().get(self.base+'/pages', params={'filter':'failed'}).json()['data']['total'],16)

    def test_expired_lease_fences_old_writer_and_recovers(self):
        run = self.create()
        job = service.pending_batches()[0]
        claim = service.claim_batch(job['batch_id'])
        self.assertIsNotNone(claim)
        self.assertIsNone(service.claim_batch(job['batch_id']))
        with self.connection() as conn:
            conn.execute('UPDATE patient_record_parse_batches SET lease_until=0 WHERE batch_id=%s',(job['batch_id'],))
        service.pending_batches()
        new = service.claim_batch(job['batch_id'])
        self.assertNotEqual(new['lease_token'], claim['lease_token'])
        self.assertFalse(service.publish_batch(claim, []))
        with self.connection() as conn:
            conn.execute('UPDATE patient_record_parse_batches SET lease_until=0 WHERE batch_id=%s',(job['batch_id'],))
        with patch.object(pages, 'parse_ocr_batch', side_effect=pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))):
            self.drain()
        self.assertEqual(self.progress()['success_pages'],17)

    def test_dispatch_queue_and_worker_isolation(self):
        self.create()
        redis = AsyncMock()
        asyncio.run(service.dispatch_batches({'redis':redis}))
        self.assertTrue(redis.enqueue_job.called)
        from app.patient_record_worker import PatientRecordWorkerSettings as worker
        self.assertEqual(worker.queue_name, service.QUEUE)
        self.assertNotEqual(worker.queue_name, 'arq:kb_ingest')
        self.assertEqual(worker.max_jobs,1)
        self.assertLess(worker.job_timeout, service.LEASE_SECONDS)
        # arq registers jobs by name: a duplicate silently drops one dispatcher.
        names=[f.__name__ for f in worker.functions]+[c.name for c in worker.cron_jobs]
        self.assertEqual(len(names),len(set(names)),names)
        self.assertEqual({c.name for c in worker.cron_jobs}, {
            'cron:dispatch_batches', 'cron:dispatch_structure', 'cron:dispatch_snapshots',
        })
        for call in redis.enqueue_job.call_args_list:
            self.assertEqual(call.kwargs['_queue_name'], service.QUEUE)

    def test_nul_transcription_commits_clean_units_and_preserves_raw_response(self):
        from tests.unit.test_record_processing_nul_readiness import page_result
        response = self.upload(payload=api_tests._pdf())
        self.assertEqual(response.status_code, 200)
        version = response.json()['data']['version_id']
        with self.connection() as conn:
            run = conn.execute('SELECT * FROM document_parse_runs WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)',(version,)).fetchone()
            batch = conn.execute('SELECT batch_id FROM patient_record_parse_batches WHERE parse_run_id=%s',(run['parse_run_id'],)).fetchone()
        page = page_result(); page.file_hash = run['source_file_sha256']
        result = pages.DocumentResult(page.file_hash,1,[page],{page.raw_response_hash:{'payload':page.ocr_raw}})
        with patch.object(service,'parse_batch',return_value=result):
            service.process_batch(batch['batch_id'])
        with self.connection() as conn:
            state = conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s',(run['parse_run_id'],)).fetchone()
            units = conn.execute('SELECT full_text FROM document_content_units WHERE parse_run_id=%s',(run['parse_run_id'],)).fetchall()
        self.assertEqual(state['status'],'success')
        self.assertTrue(bool(units) and all('\x00' not in u['full_text'] for u in units))
        transcript = json.loads(Path(state['artifact_path']).read_text())
        self.assertEqual(transcript['selected_text'],page.selected_text.replace('\x00',''))
        self.assertIn('\x00',json.loads(Path(state['raw_response_path']).read_text())['payload'])

    def test_transaction_failure_does_not_publish_partial_progress(self):
        from tests.unit.test_record_processing_nul_readiness import page_result
        with fitz.open() as pdf:
            pdf.new_page(); pdf.new_page()
            response = self.upload(payload=pdf.tobytes())
        self.assertEqual(response.status_code,200)
        version = response.json()['data']['version_id']
        with self.connection() as conn:
            run = conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(version,)).fetchone()['parse_run_id']
            job = conn.execute('SELECT batch_id FROM patient_record_parse_batches WHERE parse_run_id=%s',(run,)).fetchone()
        def parsed(path,numbers,digest,policy):
            result=[]
            for number in numbers:
                page=page_result(); page.page_no=number; page.file_hash=digest; page.raw_response_hash=pages._hash('original')
                result.append(page)
            return pages.DocumentResult(digest,len(numbers),result,{pages._hash('original'):{'payload':'original'}})
        original = service.execute
        def broken(conn, sql, args=()):
            if 'INSERT INTO document_content_units' in sql:
                raise RuntimeError('injected DB publication failure')
            return original(conn, sql, args)
        with patch.object(service, 'parse_batch', side_effect=parsed):
            with patch.object(service, 'execute', side_effect=broken):
                service.process_batch(job['batch_id'])
            with self.connection() as conn:
                states = conn.execute('SELECT status FROM document_parse_pages WHERE parse_run_id=%s',(run,)).fetchall()
                self.assertTrue(all(row['status'] == 'retry_pending' for row in states))
                batch = conn.execute('SELECT status FROM patient_record_parse_batches WHERE batch_id=%s',(job['batch_id'],)).fetchone()
                self.assertEqual(batch['status'],'done')
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM document_content_units WHERE parse_run_id=%s',(run,)).fetchone()['n'],0)
            self.drain()
        with self.connection() as conn:
            states = conn.execute('SELECT status FROM document_parse_pages WHERE parse_run_id=%s',(run,)).fetchall()
        self.assertTrue(all(row['status']=='success' for row in states))

    def test_concurrent_delivery_has_one_owner(self):
        from concurrent.futures import ThreadPoolExecutor
        self.create()
        batch = service.pending_batches()[0]['batch_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(service.claim_batch,[batch,batch]))
        self.assertEqual(sum(r is not None for r in results),1)

    def test_backoff_and_transport_failure_are_bounded(self):
        run = self.create()
        with patch.object(pages,'parse_ocr_batch',side_effect=TimeoutError('secret')) as calls:
            service.process_batch(service.pending_batches()[0]['batch_id'])
            self.assertEqual(service.pending_batches(),[])
            self.assertEqual(self.progress()['pending_pages'],17)
            with self.connection() as conn:
                rows = conn.execute("SELECT pages_json,available_at FROM patient_record_parse_batches WHERE status='pending'").fetchall()
            self.assertEqual(len(rows),17)
            self.assertTrue(all(len(json.loads(r['pages_json']))==1 for r in rows))
            self.drain()
            self.assertEqual(calls.call_count,35)  # original batch plus two singleton attempts per page
        self.assertEqual(self.progress()['failed_pages'],17)
        self.assertNotIn('secret',json.dumps(self.progress()))

    def test_version_binding_void_restore_and_artifact_integrity(self):
        run = self.create()
        with patch.object(pages,'parse_ocr_batch',side_effect=pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))):
            self.drain()
        client = self.client()
        for suffix in ('/progress','/pages','/pages/1/content'):
            self.assertEqual(client.get(self.base+suffix,params={'parse_run_id':'another-run'}).status_code,404)
            response = client.get(self.base+suffix)
            self.assertEqual(response.headers['cache-control'],'private, no-store')
        self.assertEqual(client.post(self.base+'/retry',json={'page_numbers':[1],'parse_run_id':'another-run'}).status_code,404)
        client.post(self.base+'/void',json={'revision':1})
        self.assertTrue(client.get(self.base+'/pages/1/content').json()['data']['voided'])
        client.post(self.base+'/restore',json={'revision':2})
        self.assertEqual(self.progress()['success_pages'],17)
        with self.connection() as conn:
            row = conn.execute('SELECT artifact_path FROM document_parse_pages WHERE parse_run_id=%s AND page_no=1',(run,)).fetchone()
        path = Path(row['artifact_path'])
        original = path.read_bytes()
        try:
            path.write_text('{}')
            self.assertEqual(client.get(self.base+'/pages/1/content').status_code,409)
        finally:
            path.write_bytes(original)

    def test_repeated_worker_exit_is_visible_failure_and_manual_recoverable(self):
        self.create()
        job = service.pending_batches()[0]
        for _ in range(3):
            self.assertIsNotNone(service.claim_batch(job['batch_id']))
            with self.connection() as conn:
                conn.execute('UPDATE patient_record_parse_batches SET lease_until=0 WHERE batch_id=%s',(job['batch_id'],))
            service.pending_batches()
        self.assertIsNone(service.claim_batch(job['batch_id']))
        self.assertEqual(self.progress()['failed_pages'],17)
        self.assertEqual(self.progress()['pending_pages'],0)
        self.assertIn('中断',self.client().get(self.base+'/pages').json()['data']['items'][0]['failure_reason'])
        self.client().post(self.base+'/retry',json={'page_numbers':[1]})
        with patch.object(pages,'parse_ocr_batch',side_effect=pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))):
            self.drain()
        self.assertEqual(self.progress()['success_pages'],1)

    def test_worker_cancellation_terminates_child(self):
        from unittest.mock import MagicMock
        process = MagicMock()
        process.is_alive.side_effect = [True, True, False, False]
        context = MagicMock()
        context.Process.return_value = process
        async def cancel():
            task = asyncio.create_task(service.run_batch({},'unused'))
            await asyncio.sleep(.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        with patch.object(service.jobs.multiprocessing,'get_context',return_value=context):
            asyncio.run(cancel())
        process.terminate.assert_called_once()
        process.join.assert_called_once()
        process.close.assert_called_once()

    def test_native_short_text_blank_and_source_hash_guard(self):
        import fitz
        with fitz.open() as pdf:
            pdf.new_page().insert_text((40,40),'5 mg')
            pdf.new_page()
            data = pdf.tobytes()
        response = self.upload(payload=data)
        self.version = response.json()['data']['version_id']
        self.base = f'/api/v1/patient-records/versions/{self.version}'
        with patch.object(pages,'parse_ocr_batch',side_effect=AssertionError('native must stay offline')) as calls:
            self.drain()
        calls.assert_not_called()
        self.assertEqual(self.progress()['suspected_blank_pages'],1)
        result = self.client().get(self.base+'/pages/1/content').json()['data']
        self.assertIn('5 mg',result['transcript']['selected_text'])
        self.assertTrue(any('5 mg' in u['full_text'] for u in result['units']))
        self.create()
        with self.connection() as conn:
            conn.execute("UPDATE document_parse_runs SET source_file_sha256='wrong' WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",(self.version,))
        with patch.object(pages,'parse_ocr_batch') as calls:
            self.drain()
        calls.assert_not_called()
        with self.connection() as conn:
            row = conn.execute("SELECT count(*) AS n FROM document_parse_pages WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s) AND status='failed'",(self.version,)).fetchone()
        self.assertEqual(row['n'],17)

    def test_byte_limit_split_keeps_physical_page_mapping(self):
        self.create()
        replay = pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        with patch.object(pages,'BATCH_MAX_SIZE_MB',.001), patch.object(pages,'parse_ocr_batch',side_effect=replay) as calls:
            self.drain()
        self.assertEqual([c.kwargs['physical_pages'] for c in calls.call_args_list],[[i] for i in range(1,18)])
        self.assertEqual(self.progress()['success_pages'],17)

    def test_page_text_without_layout_is_still_a_full_text_unit(self):
        self.create()
        replay = pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        def no_blocks(path, *, physical_pages):
            result = replay(path,physical_pages=physical_pages)
            for p in result.metadata['structured_content']['pages']:
                p['items']=[]
            result.metadata['structured_content']['tables']=[]
            return result
        with patch.object(pages,'parse_ocr_batch',side_effect=no_blocks):
            self.drain()
        data = self.client().get(self.base+'/pages/1/content').json()['data']
        self.assertTrue(any(u['full_text']==data['transcript']['selected_text'] for u in data['units']))

    def test_uploads_without_parse_run_are_backfilled_active_only(self):
        # Simulate uploads accepted before complete transcription existed.
        legacy = self.create(2)
        legacy_version = self.version
        voided = self.create(2)
        with self.connection() as conn:
            for run in (legacy, voided):
                conn.execute('DELETE FROM patient_record_parse_batches WHERE parse_run_id=%s', (run,))
                conn.execute('DELETE FROM document_parse_pages WHERE parse_run_id=%s', (run,))
                conn.execute('UPDATE encounter_versions SET parse_run_id=NULL WHERE parse_run_id=%s', (run,))
                conn.execute('DELETE FROM document_parse_runs WHERE parse_run_id=%s', (run,))
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.version,))
        replay = pages.ReplayOCR(require_real_recording(FIXTURES / 's2_mineru_table_first.json'))
        with patch.object(pages,'parse_ocr_batch',side_effect=replay):
            self.drain()
        with self.connection() as conn:
            rows = conn.execute('SELECT version_id,status,parse_run_id FROM encounter_versions WHERE version_id=ANY(%s)',
                                ([legacy_version, self.version],)).fetchall()
        by_status = {r['status']: r['parse_run_id'] for r in rows}
        self.assertIsNotNone(by_status['active'])
        self.assertIsNone(by_status['voided'])
        response = self.client().get(f'/api/v1/patient-records/versions/{legacy_version}/progress')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['data']['success_pages'], 17)


# unittest discovers inherited test methods: remove their inheritance while keeping helpers.
for name in dir(api_tests.PatientRecordApiTests):
    if name.startswith('test_'):
        setattr(PatientRecordProcessingTests, name, None)
