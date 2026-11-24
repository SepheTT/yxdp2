"""Offline index lifecycle tests: no database, Redis, embeddings or model calls."""
import asyncio
from contextlib import ExitStack
from datetime import datetime, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from psycopg.errors import UndefinedTable
from fastapi import HTTPException
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_sourceqa_jobs as jobs
from app.services import patient_record_sourceqa_service as service
from app.services import patient_record_structure_storage as structures
from app.core import database_pg as db

CONTEXT=dict(version_id='v',version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
VERSION=dict(version_id='v',status='active',uploaded_by='u')
PROJECTION=index.projection(CONTEXT)


def pointer(**kw):
    return dict(version_id='v',projection_id=PROJECTION,collection_name='c',chunk_count=151,
                status='complete',attempts=0,error_code=None,**kw)


class Schema(unittest.TestCase):
    def test_table_registered_and_legacy_pointer_defaults_complete(self):
        from sqlalchemy.schema import CreateTable
        from sqlalchemy.dialects.postgresql import dialect
        table=db.metadata.tables['patient_record_sourceqa_indexes']
        ddl=str(CreateTable(table).compile(dialect=dialect()))
        self.assertIn('REFERENCES encounter_versions (version_id)',ddl)
        self.assertIn("DEFAULT 'complete'",ddl)
        self.assertEqual({c.name for c in table.columns}, {'version_id','projection_id','chunk_count',
            'collection_name','created_at','status','attempts','error_code','updated_at','lease_token','lease_until'})

    def test_add_columns_once_and_existing_columns_issue_no_ddl(self):
        conn=MagicMock(); existing=set()
        def exists(_conn,kind,relation,name): return name in existing
        def sql(statement,*args):
            text=str(statement)
            if text.startswith('ALTER TABLE'): existing.add(text.split()[5])
            return MagicMock()
        conn.execute.side_effect=sql
        with patch.object(db,'_schema_object_exists',side_effect=exists):
            db._ensure_patient_record_sourceqa_schema(conn)
            self.assertEqual(len(existing),6)
            conn.reset_mock()
            db._ensure_patient_record_sourceqa_schema(conn)
            conn.execute.assert_not_called()


class Schedule(unittest.TestCase):
    def setup_schedule(self,stack,row=None,status='complete',version=None,context=CONTEXT):
        stack.enter_context(patch.object(jobs,'fetch_one',return_value=version or VERSION))
        stack.enter_context(patch.object(jobs.parsing,'bound_run',return_value={'parse_run_id':'p'}))
        stack.enter_context(patch.object(structures,'current_row',return_value={
            'status':status,'updated_at':'2026-09-30T01:00:00+00:00'}))
        stack.enter_context(patch.object(structures,'readable_row',return_value={
            'status':'complete','updated_at':'2026-09-30T01:00:00+00:00'} if status=='complete' else None))
        stack.enter_context(patch.object(index,'index_context',return_value=(context,{})))
        stack.enter_context(patch.object(index,'index_row',return_value=row))
        stack.enter_context(patch.object(jobs,'get_settings',return_value=SimpleNamespace(qdrant_collection='c')))
        return stack.enter_context(patch.object(jobs,'execute'))

    def test_missing_and_stale_schedule_complete_and_failed_structure(self):
        for status in ('complete','failed'):
            for row in (None,{**pointer(),'projection_id':'old'}):
                with self.subTest(status=status,row=row),ExitStack() as stack:
                    write=self.setup_schedule(stack,row,status)
                    self.assertEqual(jobs.schedule_version(None,'v'),'v')
                    self.assertEqual(write.call_args.args[2],('v',PROJECTION,'c'))

    def test_valid_manual_index_running_failed_and_voided_skip(self):
        cases=[(pointer(),VERSION),({**pointer(),'status':'running'},VERSION),
            ({**pointer(),'status':'failed'},VERSION),(None,{**VERSION,'status':'voided'})]
        for row,version in cases:
            with self.subTest(row=row,version=version),ExitStack() as stack:
                write=self.setup_schedule(stack,row,version=version)
                self.assertIsNone(jobs.schedule_version(None,'v'))
                if row and row['status']=='complete':
                    self.assertIn('updated_at<%s::timestamptz',write.call_args.args[1])
                else:write.assert_not_called()

    def test_nonterminal_structure_waits(self):
        with ExitStack() as stack:
            write=self.setup_schedule(stack,status='running')
            self.assertIsNone(jobs.schedule_version(None,'v'));write.assert_not_called()

    def test_rebuilding_structure_still_indexes_the_readable_directory(self):
        with ExitStack() as stack:
            write=self.setup_schedule(stack,status='running')
            with patch.object(structures,'readable_row',return_value={'status':'complete','updated_at':'2026-09-30T01:00:00+00:00'}):
                self.assertEqual(jobs.schedule_version(None,'v'),'v')
            self.assertEqual(write.call_args.args[2],('v',PROJECTION,'c'))

    def test_pending_is_redelivered_without_resetting_attempts(self):
        with ExitStack() as stack:
            write=self.setup_schedule(stack,{**pointer(),'status':'pending','attempts':2})
            self.assertEqual(jobs.schedule_version(None,'v'),'v');write.assert_not_called()

    def test_preparation_records_only_terminal_codes_without_a_projection(self):
        for exc, code in (
            (ValueError('PATIENT_RECORD_NOT_READABLE'), 'PATIENT_RECORD_NOT_READABLE'),
            (HTTPException(409, 'PATIENT_RECORD_NOT_READABLE'), 'PATIENT_RECORD_NOT_READABLE'),
            (ValueError('SNAPSHOT_MANIFEST_CORRUPT'), 'SNAPSHOT_MANIFEST_CORRUPT'),
            (ValueError('synthetic unclassified detail'), 'PATIENT_RECORD_INDEX_INVALID_INPUT'),
        ):
            with self.subTest(code=code, exception=type(exc).__name__), ExitStack() as stack:
                write = self.setup_schedule(stack)
                stack.enter_context(patch.object(index, 'index_context', side_effect=exc))
                self.assertIsNone(jobs.schedule_version(None, 'v'))
                write.assert_called_once()
                self.assertIn("'failed'", write.call_args.args[1])
                self.assertEqual(write.call_args.args[2], ('v', 'pr-sourceqa-prepare-failed', 'c', code))

    def test_retryable_preparation_error_keeps_pending_row_without_resetting_budget(self):
        for error in (TimeoutError('timeout'), OSError('io'), ValueError('SNAPSHOT_DIRECTORY_NOT_READY')):
            with self.subTest(exception=type(error).__name__), ExitStack() as stack:
                write = self.setup_schedule(stack, {**pointer(), 'status': 'pending', 'attempts': 2})
                stack.enter_context(patch.object(index, 'index_context', side_effect=error))
                with self.assertRaises(type(error)) as raised:
                    jobs.schedule_version(None, 'v')
                self.assertIs(raised.exception, error)
                write.assert_not_called()

    def test_preparation_failure_cannot_write_after_version_changes_or_during_active_lease(self):
        for stamps, row in (
            (('before', 'after'), None),
            (('same', 'same'), {**pointer(), 'status': 'running'}),
        ):
            with self.subTest(stamps=stamps), ExitStack() as stack:
                write = self.setup_schedule(stack, row)
                stack.enter_context(patch.object(index, 'index_context',
                                                 side_effect=ValueError('PATIENT_RECORD_NOT_READABLE')))
                stack.enter_context(patch.object(index, 'metadata_stamp', side_effect=stamps))
                stack.enter_context(patch.object(jobs.jobs, 'locked_version', return_value=VERSION))
                self.assertIsNone(jobs.schedule_version(MagicMock(), 'v'))
                write.assert_not_called()

    def test_fast_scan_selects_only_database_candidates(self):
        old=datetime(2026,9,30,0,tzinfo=timezone.utc)
        new=datetime(2026,9,30,2,tzinfo=timezone.utc)
        fixtures={
            'missing':(None,'2026-09-30T01:00:00+00:00'),
            'pending':({'status':'pending'},'2026-09-30T01:00:00+00:00'),
            'expired':({'status':'running','lease_until':0},'2026-09-30T01:00:00+00:00'),
            'structure_changed':({'status':'complete','updated_at':old},'2026-09-30T09:30:00+08:00'),
            'valid':({'status':'complete','updated_at':new},'2026-09-30T09:30:00+08:00'),
        }
        # 09:30 +08:00 is 01:30 UTC: newer than old, older than new.
        self.assertEqual(datetime.fromisoformat(fixtures['structure_changed'][1]).astimezone(timezone.utc).hour,1)
        def candidate_rows(_conn,sql,params):
            self.assertIn('LEFT JOIN patient_record_sourceqa_indexes',sql)
            self.assertIn('s.updated_at::timestamptz>i.updated_at',sql)
            self.assertIn("i.status='pending'",sql)
            self.assertIn("i.status='running' AND i.lease_until<%s",sql)
            now=params[0]
            return [{'version_id':vid} for vid,(row,updated) in fixtures.items()
                if row is None or row['status']=='pending' or
                (row['status']=='running' and row['lease_until']<now) or
                (row['status']=='complete' and datetime.fromisoformat(updated)>row['updated_at'])]
        conn=MagicMock()
        with patch.object(jobs,'get_conn',return_value=conn), \
             patch.object(jobs.jobs,'fetch_all',side_effect=candidate_rows), \
             patch.object(jobs,'schedule_version',side_effect=lambda _conn,vid:vid) as schedule, \
             patch.object(jobs,'execute'):
            result=jobs.pending()
        self.assertEqual([r['version_id'] for r in result],
                         ['missing','pending','expired','structure_changed'])
        schedule.assert_not_called()

    def test_hourly_full_scan_catches_revision_change_without_structure_update(self):
        conn=MagicMock()
        revised={**CONTEXT,'version_revision':2}
        revised_projection=index.projection(revised)
        rows={'missing':None,'stale':pointer(),'valid':{**pointer(),'projection_id':revised_projection}}
        with ExitStack() as stack:
            write=self.setup_schedule(stack,context=revised)
            stack.enter_context(patch.object(jobs,'get_conn',return_value=conn))
            stack.enter_context(patch.object(jobs.jobs,'fetch_all',return_value=[{'version_id':v} for v in rows]))
            stack.enter_context(patch.object(index,'index_row',side_effect=lambda c,v:rows[v]))
            result=jobs.pending(full=True)
        self.assertEqual(result,[{'version_id':v} for v in rows])
        write.assert_not_called()  # full scan only selects IDs; preparation checks the projection
        self.assertEqual(len(rows),3)  # full scan reaches even the completed version

    def test_completed_same_projection_acknowledges_structure_timestamp(self):
        with ExitStack() as stack:
            write=self.setup_schedule(stack,pointer())
            self.assertIsNone(jobs.schedule_version(None,'v'))
            self.assertIn('updated_at<%s::timestamptz',write.call_args.args[1])
            self.assertEqual(write.call_args.args[2],('v','2026-09-30T01:00:00+00:00'))

    def test_dispatch_uses_facts_queue_and_stable_job_id(self):
        redis=AsyncMock()
        with patch.object(jobs,'pending',return_value=[{'version_id':'v'}]):
            asyncio.run(jobs.dispatch({'redis':redis}))
        redis.enqueue_job.assert_awaited_once_with('run_schedule_sourceqa_index','v',
            _queue_name='arq:patient_record_facts',_job_id='patient-sourceqa-schedule:v')

    def test_hourly_dispatch_requests_full_reconciliation(self):
        redis=AsyncMock()
        with patch.object(jobs,'pending',return_value=[{'version_id':'v'}]) as scan:
            asyncio.run(jobs.dispatch_full({'redis':redis}))
        scan.assert_called_once_with(after='',full=True)
        redis.enqueue_job.assert_awaited_once_with('run_schedule_sourceqa_index','v',
            _queue_name='arq:patient_record_facts',_job_id='patient-sourceqa-schedule:v')

    def test_claim_voided_never_changes_index(self):
        with patch.object(jobs,'get_conn',return_value=MagicMock()),patch.object(jobs,'fetch_one',return_value={**VERSION,'status':'voided'}) as read:
            self.assertIsNone(jobs.claim('v'));self.assertEqual(read.call_count,1)

    def test_worker_functions_and_unique_cron_are_separate_from_ocr(self):
        from app.patient_record_worker import PatientRecordWorkerSettings as OCR, PatientRecordFactsWorkerSettings as Facts
        self.assertNotIn(jobs.run_sourceqa_index,OCR.functions)
        self.assertIn(jobs.run_sourceqa_index,Facts.functions)
        names=[cron.name for cron in Facts.cron_jobs]
        self.assertEqual(len(names),len(set(names)))
        self.assertIn('cron:dispatch_sourceqa_index',names)
        self.assertIn('cron:dispatch_sourceqa_index_full',names)
        full=next(cron for cron in Facts.cron_jobs if cron.name=='cron:dispatch_sourceqa_index_full')
        self.assertEqual(full.minute,{0})

    def test_structure_complete_schedules_after_commit(self):
        conn=MagicMock();job=dict(structure_id='s',version_id='v',parse_run_id='p',lease_token='t',input_hash='h')
        with patch.object(structures,'get_conn',return_value=conn),patch.object(structures,'fetch_one',return_value=job), \
             patch.object(structures,'manifest',return_value=(True,'h',[])),patch.object(structures,'read_artifact',return_value={'units':[],'roles':{},'raw_units':0,'failed_pages':[]}), \
             patch.object(structures.structure,'validate_coverage',return_value={'raw_units_accounted':0}),patch.object(structures,'execute'), \
             patch('app.services.patient_record_facts_storage.schedule_version'),patch.object(jobs,'schedule_terminal') as schedule:
            schedule.side_effect=lambda *a:self.assertTrue(conn.__enter__.return_value.commit.called)
            self.assertTrue(structures.publish(job,{'complete':True,'nodes':[]},None))
            schedule.assert_called_once()

    def test_structure_failure_schedules_fallback(self):
        job=dict(structure_id='s',version_id='v',parse_run_id='p',lease_token='t',input_hash='h',attempts=3)
        with patch.object(structures,'claim',return_value=job),patch.object(structures,'get_conn',return_value=MagicMock()), \
             patch.object(structures,'fetch_one',return_value=VERSION),patch.object(structures.parsing,'bound_run',side_effect=ValueError('STRUCTURE_INPUT_CHANGED')), \
             patch.object(structures,'execute'),patch.object(jobs,'schedule_terminal') as schedule:
            structures.process_step('s');schedule.assert_called_once()


class Work(unittest.TestCase):
    def run_job(self,exc=None,attempt=1,version=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(jobs,'claim',return_value={'lease_token':'t','lease_until':10**12,'attempts':attempt}))
            stack.enter_context(patch.object(jobs,'get_conn',return_value=MagicMock()))
            stack.enter_context(patch.object(jobs,'fetch_one',side_effect=[version or VERSION,{'lease_token':'t'}]))
            stack.enter_context(patch.object(jobs.parsing,'bound_run',return_value={'parse_run_id':'p'}))
            stack.enter_context(patch.object(structures,'current_row',return_value={'status':'complete'}))
            user=stack.enter_context(patch.object(index,'load_user',return_value='real-uploader'))
            build=stack.enter_context(patch.object(index,'build_index',side_effect=exc))
            write=stack.enter_context(patch.object(jobs,'execute'))
            jobs.process_index('v')
            return user,build,write

    def test_real_uploader_identity_and_shared_builder(self):
        user,build,write=self.run_job()
        self.assertEqual(user.call_args.args[1],'u')
        self.assertEqual(build.call_args.args[1:],('v','real-uploader'))
        write.assert_not_called()

    def test_void_after_enqueue_never_builds(self):
        user,build,write=self.run_job(version={**VERSION,'status':'voided'})
        user.assert_not_called();build.assert_not_called()
        self.assertEqual(write.call_args.args[2][0],'failed')

    def test_authorization_failure_terminal_and_secret_free(self):
        from app.core.forbidden_models import ForbiddenModelError
        for exc in (ValueError('PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED'),
                    ValueError('PATIENT_RECORD_INDEX_EMBEDDING_NOT_AUTHORIZED'),
                    ValueError('PATIENT_RECORD_ACTOR_INACTIVE'),ForbiddenModelError('secret'),HTTPException(403,'secret')):
            with self.subTest(exc=type(exc).__name__):
                _,_,write=self.run_job(exc)
                self.assertEqual(write.call_args.args[2][0],'failed')
                self.assertNotIn('secret',write.call_args.args[2][1])

    def test_transient_error_stops_at_three(self):
        for attempt,status in ((1,'pending'),(2,'pending'),(3,'failed')):
            _,_,write=self.run_job(TimeoutError('secret'),attempt)
            self.assertEqual(write.call_args.args[2][0],status)
            self.assertEqual(write.call_args.args[2][1],'PATIENT_RECORD_INDEX_TIMEOUT')

    def test_expired_owner_does_not_build(self):
        with patch.object(jobs,'claim',return_value={'lease_token':'old'}),patch.object(jobs,'get_conn',return_value=MagicMock()), \
             patch.object(jobs,'fetch_one',side_effect=[VERSION,None]),patch.object(index,'build_index') as build:
            jobs.process_index('v');build.assert_not_called()


class Status(unittest.TestCase):
    def test_missing_building_failed_stale_chinese_notices(self):
        cases=[(None,'正在建立'),({**pointer(),'status':'pending'},'正在建立'),
            ({**pointer(),'status':'running'},'正在建立'),
            ({**pointer(),'status':'failed','error_code':'PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED'},'检索端点未获授权'),
            ({**pointer(),'projection_id':'old'},'正在建立')]
        for row,notice in cases:
            with self.subTest(row=row),patch.object(index,'index_row',return_value=row), \
                 patch('app.core.config.get_settings',return_value=SimpleNamespace(qdrant_collection='c')):
                with self.assertRaises(ValueError) as caught:index.require_index(None,CONTEXT)
                self.assertIn(notice,index.index_notice('ValueError:'+str(caught.exception)))

    def test_undefined_table_rolls_back_savepoint_and_returns_not_ready(self):
        conn=MagicMock()
        with patch.object(index,'fetch_one',side_effect=UndefinedTable('private SQL')):
            with self.assertRaisesRegex(ValueError,'MISSING_OR_STALE'):
                index.require_index(conn,CONTEXT)
        self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0],UndefinedTable)

    def test_qa_preflight_persists_failed_result_without_outbound_work(self):
        c={**CONTEXT,'user_id':'u','session_id':'s','revision':1}
        for code in ('PATIENT_RECORD_INDEX_MISSING_OR_STALE','PATIENT_RECORD_INDEX_BUILDING',
                     'PATIENT_RECORD_INDEX_FAILED:检索端点未获授权','PATIENT_RECORD_INDEX_STRUCTURE_CHANGED'):
            state=dict(question='都用了哪些药',recent=[],upload_sequence=1,uploaded_at='t')
            with self.subTest(code=code),ExitStack() as stack:
                stack.enter_context(patch.object(service,'get_conn',return_value=MagicMock()))
                stack.enter_context(patch.object(service,'fetch_one',return_value={'cancel_requested':False,'state_json':'{"status":"running"}'}))
                stack.enter_context(patch.object(service.reading,'freeze_context',return_value={'deadline_seconds':360,'patient_record_context':c}))
                stack.enter_context(patch.object(service.reading,'live',side_effect=ValueError(code)))
                warm=stack.enter_context(patch.object(service.reading,'warm_reranker'))
                run=stack.enter_context(patch('app.services.source_qa_service.execute_source_qa',new_callable=AsyncMock))
                write=stack.enter_context(patch('app.services.patient_record_qa_store.write_terminal'))
                asyncio.run(service.execute_run('s',object(),'r',(c,state,{})))
                self.assertEqual(state['result']['status'],'failed')
                self.assertIn('病历刚刚更新' if code=='PATIENT_RECORD_INDEX_STRUCTURE_CHANGED' else '问答索引',state['result']['gaps'][0]['reason'])
                self.assertEqual(state['result']['calls'],0)
                run.assert_not_awaited();warm.assert_not_called();write.assert_called_once()

    def test_qa_stale_preflight_schedules_in_separate_transaction_and_keeps_notice(self):
        c={**CONTEXT,'user_id':'u','session_id':'s','revision':1}
        for code in ('PATIENT_RECORD_INDEX_MISSING_OR_STALE','PATIENT_RECORD_INDEX_STRUCTURE_CHANGED'):
            for schedule_error in (None,RuntimeError('deferred')):
                state=dict(question='都用了哪些药',recent=[],upload_sequence=1,uploaded_at='t')
                preflight_conn,schedule_conn,finish_conn=(MagicMock() for _ in range(3))
                with self.subTest(code=code,schedule_error=schedule_error),ExitStack() as stack:
                    stack.enter_context(patch.object(service,'get_conn',side_effect=(
                        preflight_conn,schedule_conn,finish_conn)))
                    stack.enter_context(patch.object(service,'fetch_one',return_value={'cancel_requested':False,'state_json':'{"status":"running"}'}))
                    stack.enter_context(patch.object(service.reading,'freeze_context',return_value={'deadline_seconds':360,'patient_record_context':c}))
                    stack.enter_context(patch.object(service.reading,'live',side_effect=ValueError(code)))
                    schedule=stack.enter_context(patch.object(jobs,'schedule_version',side_effect=schedule_error))
                    warning=stack.enter_context(patch.object(service.logging,'getLogger',return_value=MagicMock())).return_value.warning
                    stack.enter_context(patch('app.services.patient_record_qa_store.write_terminal'))
                    asyncio.run(service.execute_run('s',object(),'r',(c,state,{})))
                schedule.assert_called_once_with(schedule_conn.__enter__.return_value,'v')
                self.assertEqual(schedule_conn.__enter__.return_value.commit.called,schedule_error is None)
                self.assertTrue(finish_conn.__enter__.return_value.commit.called)
                self.assertIn('病历刚刚更新' if code=='PATIENT_RECORD_INDEX_STRUCTURE_CHANGED' else '问答索引正在建立',state['result']['gaps'][0]['reason'])
                self.assertEqual(warning.called,schedule_error is not None)

    def test_progress_projects_stale_as_building(self):
        with patch.object(jobs,'fetch_one',return_value=VERSION),patch.object(index,'index_row',return_value=pointer()), \
             patch.object(index,'index_context',return_value=(CONTEXT,{})),patch.object(index,'require_index',side_effect=ValueError('stale')):
            self.assertEqual(jobs.progress(None,'p')['status'],'pending')


class Endpoint(unittest.TestCase):
    def test_embedding_authorization_failure_preserved_no_qdrant_write(self):
        from app.retrieval import vector_qdrant as vector
        for code in (401,403,404):
            with patch('app.retrieval.vector_qdrant.embed_texts_with_diagnostics',return_value=([], 'error',{'http_status':code})), \
                 patch.object(vector,'_qdrant_request') as remote:
                with self.assertRaisesRegex(ValueError,'NOT_AUTHORIZED'):
                    vector._upsert_qdrant_points('http://invalid','test',[{'chunk_id':'c','source_scope':'patient_record'}],raise_on_error=True)
                remote.assert_not_called()


    def test_vector_authorization_failure_before_embedding(self):
        from app.retrieval import vector_qdrant as vector
        for stage in ('collection','payload_read','payload_write'):
            responses={'collection':[(403,{})], 'payload_read':[(200,{}),(401,{})],
                       'payload_write':[(200,{}),(200,{}),(403,{})]}[stage]
            with self.subTest(stage=stage),patch.object(vector,'_QDRANT_READY',set()), \
                 patch.object(vector,'_qdrant_request',side_effect=responses):
                with self.assertRaisesRegex(ValueError,'VECTOR_NOT_AUTHORIZED'):
                    vector._ensure_qdrant_collection('http://invalid','test',patient_record=True)


if __name__=='__main__': unittest.main()
