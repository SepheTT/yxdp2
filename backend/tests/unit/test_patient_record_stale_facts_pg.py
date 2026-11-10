"""Synthetic isolated PG: S2/G1 refusal -> S2/None originals -> S2/G2.

No provider access. The inherited fixture owns its private schema; only the
tests declared below are loaded (the base suites are run separately).
"""
from tests.support import test_env  # noqa: F401
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
import importlib.util
import io
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
import uuid

import fitz
from fastapi import HTTPException
from app.schemas.auth import CurrentUser
from app.services import patient_record_facts_storage as store
from app.services import patient_record_fact_maintenance as maintenance
from app.services import patient_record_structure_storage as structures
from app.services import patient_record_structure as structure
from app.services import patient_record_chat as chat
from app.services import patient_record_run_context as contexts
from tests.unit.test_patient_record_facts_storage import FactStorageTests, recorded
from tests.unit.test_patient_record_facts import META


def medication_fake(task, context, *args):
    extracted=[]; empty=[]
    for unit in context['units']:
        text=unit['text']
        if 'ORDER' in text:
            name='Cefuroxime' if 'Cefuroxime' in text else 'Amoxicillin'
            extracted.append(dict(ref=unit['ref'],dimension='medication_order',fields=dict(
                name=name,start_time='2026-01-01',stop_time='2026-01-03')))
        else:empty.append(unit['ref'])
    return dict(facts=extracted,no_fact=empty,needs_review=[],failed=[]),META


class StaleFactsPGTests(FactStorageTests):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(store,'call_model',side_effect=medication_fake))
        # These tests exercise the maintenance machinery itself. In production the
        # automatic request follows the global switch (off by default; see
        # test_inline_image_render_offsets.MaintenanceFollowsGlobalSwitchTests).
        self.enterContext(patch.object(maintenance,'auto_rebuild_enabled',return_value=True))
        # Keep all test artifacts under the framework's isolated storage even
        # when a developer .env defines a separate DOCUMENT_IR_STORAGE_ROOT.
        self.enterContext(patch.dict('os.environ',DOCUMENT_IR_STORAGE_ROOT=str(store.get_settings().storage_root/'document-ir')))

    def create(self):
        with fitz.open() as pdf:
            for text in ('ORDER Cefuroxime 2026-01-01 stop 2026-01-03',
                         'ORDER Amoxicillin 2026-01-01 stop 2026-01-03',
                         'Discussion only: Cefuroxime, not an order'):
                pdf.new_page().insert_text((50,50),text)
            response=self.upload(payload=pdf.tobytes())
        self.assertEqual(response.status_code,200,response.text)
        vid=response.json()['data']['version_id']
        with self.connection() as conn:
            run=conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(vid,)).fetchone()['parse_run_id']
            batches=conn.execute('SELECT batch_id FROM patient_record_parse_batches WHERE parse_run_id=%s',(run,)).fetchall()
        for batch in batches:store.parsing.process_batch(batch['batch_id'])
        with self.connection() as conn:sid=conn.execute('SELECT structure_id FROM patient_record_structures WHERE version_id=%s',(vid,)).fetchone()['structure_id']
        return vid,run,sid

    def row(self,table,key,value):
        with self.connection() as conn:return conn.execute(f'SELECT * FROM {table} WHERE {key}=%s',(value,)).fetchone()

    def version(self,vid):return self.row('encounter_versions','version_id',vid)
    def generation(self,gid):return self.row('encounter_fact_generations','generation_id',gid)
    def target(self,sid):return self.row('patient_record_structures','structure_id',sid)

    def replacement(self, *, publish=True, hook_failure=False):
        with patch.object(structure,'RULESET','patient_document_structure/stale-test-old'):
            vid,run,old=self.create_facts()
            self.assertEqual(self.drain_facts(old)['status'],'published')
        self.encounter([vid])
        old_sid=self.generation(old)['structure_id']
        with self.connection() as conn:sid=structures.schedule(conn,self.version(vid))
        # While S2 is pending/running, S1/G1 remains available.
        with self.connection() as conn:
            before=store.current_for_run(conn,self.version(vid),{'parse_run_id':run})
        self.assertEqual((before['structure_id'],before['generation_id']),(old_sid,old))
        if publish:
            with patch.object(store,'facts_enabled',return_value=False):
                if hook_failure:
                    with patch.object(store,'schedule_version',side_effect=RuntimeError('synthetic hook failure')):
                        self.assertEqual(self.drain(sid)['status'],'complete')
                else:self.assertEqual(self.drain(sid)['status'],'complete')
        return vid,run,old,sid

    def freeze(self,vid):
        from app.services.patient_record_qa_evidence import digest
        version=self.version(vid)
        bound=dict(binding_id='unused',session_id='synthetic-session',encounter_id=version['encounter_id'],version_id=vid,revision=1)
        user=CurrentUser(self.owner,'member','synthetic','test','standard')
        # Only chat transport/INSERT is stubbed; directory, pointer, tuple check,
        # terminology and original manifest selection use real isolated PG.
        with self.connection() as conn, patch.object(chat,'binding',return_value=(bound,version)), patch.object(chat,'execute'):
            return chat.start_context(conn,'synthetic-session',user,1)[0]

    def test_reproduction_pairing_fallback_and_fake_maintenance_publication(self):
        from app.services.patient_record_medication_contract import MedicationScope
        from app.services.patient_record_medication_service import load_medication_snapshot
        from app.services import patient_record_sourceqa_facts as qa_facts
        from app.services.document_source_reading_service import ReadingBudget
        vid,run,old,sid=self.replacement()
        version=self.version(vid)
        # Baseline algorithm: directory + broad pointer demonstrably mixes S2/G1.
        with self.connection() as conn:
            directory=structures.directory(conn,version,{'parse_run_id':run})
            baseline=store.current(conn,version,{'parse_run_id':run})
        self.assertEqual(directory['structure_id'],sid)
        self.assertNotEqual(baseline['structure_id'],sid)
        with self.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute('SET LOCAL default_transaction_read_only=on')
            scope=MedicationScope(encounter_id=version['encounter_id'],version_id=vid,parse_run_id=run,
                generation_id=old,structure_id=sid,file_sha256=version['file_sha256'],expected_page_count=3)
            with self.assertRaisesRegex(ValueError,'medication_generation_scope_mismatch'):load_medication_snapshot(conn,scope)
        context=self.freeze(vid)
        self.assertEqual((context['structure_id'],context['generation_id']),(sid,None))
        self.assertIn('正在重建',context['facts_availability']['notice'])
        with patch('app.services.patient_record_medication_tool.material_list',side_effect=AssertionError('old projection forbidden')):
            units,audit=qa_facts.prepare(None,dict(patient_record_context=context,question='用过哪些药？'),version,{},ReadingBudget(),lambda:None)
        self.assertEqual(units,[]);self.assertIn('正在重建',audit['gaps'][0])
        receipt=maintenance.request(self.target(sid));gid=receipt['generation_id']
        with patch.object(store,'facts_enabled',return_value=False), patch.object(store,'call_model',side_effect=medication_fake) as fake:
            self.assertIn(gid,[r['generation_id'] for r in store.pending()])
            self.assertEqual(self.drain_facts(gid)['status'],'published')
            calls=fake.call_count
            store.process_step(gid);store.prepare_facts(vid)
            self.assertEqual(fake.call_count,calls)
        self.assertGreater(calls,0)
        fresh=self.freeze(vid)
        self.assertEqual((fresh['structure_id'],fresh['generation_id']),(sid,gid))
        from app.services.patient_record_terminology import restore
        expected=restore(json.loads(self.generation(gid)['snapshot_json'])['terminology_context']).ref
        self.assertEqual(fresh['terminology_ref'],expected)
        self.assertIsNone(context['generation_id']) # No mid-run promotion.
        self.assertEqual(self.generation(old)['structure_id'],baseline['structure_id'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) n FROM encounter_facts WHERE generation_id=%s',(gid,)).fetchone()['n'],2)
        print(f'STALE_FACTS_SYNTHETIC fake_calls={calls} repeat_calls=0 paired=1 fallback=1')

    def test_hook_failure_backfill_duplicate_dispatch_checkpoint_restart(self):
        vid,run,old,sid=self.replacement(hook_failure=True)
        receipt=maintenance.request(self.target(sid));self.assertEqual(receipt['status'],'requested')
        with patch.object(store,'facts_enabled',return_value=False):
            self.assertIn(vid,[r['version_id'] for r in store.pending_versions()])
            store.prepare_facts(vid);store.prepare_facts(vid)
            gid=maintenance.request(self.target(sid))['generation_id']
            job=store.claim(gid)
            with self.connection() as conn:works=conn.execute('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(gid,)).fetchall()
            work=works[0];result=store.facts.advance(json.loads(work['input_json']),{},vid,{},medication_fake)
            self.assertTrue(store.publish(job,[(work['work_index'],result)],{'synthetic':'cached'},finalize=False))
            state=json.loads(self.generation(gid)['state_json'])
            self.assertEqual(state[maintenance.KEY]['request_id'],receipt['request_id']);self.assertEqual(state['maps'],{'synthetic':'cached'})
            with self.connection() as conn:conn.execute('UPDATE encounter_fact_generations SET lease_until=0 WHERE generation_id=%s',(gid,))
            with patch.object(store,'call_model',side_effect=medication_fake) as fake:
                self.assertEqual(self.drain_facts(gid)['status'],'published')
            with self.connection() as conn:
                self.assertEqual(conn.execute('SELECT attempts FROM encounter_fact_work_items WHERE generation_id=%s AND work_index=%s',(gid,work['work_index'])).fetchone()['attempts'],1)
                self.assertEqual(conn.execute('SELECT count(*) n FROM encounter_fact_generations WHERE structure_id=%s',(sid,)).fetchone()['n'],1)
            self.assertEqual(fake.call_count,len(works)-1)
            self.assertFalse(store.publish(job))

    def test_stale_medication_question_retrieves_originals_and_keeps_index_failure(self):
        from app.services import patient_record_sourceqa_reading as reading
        from app.services.document_source_reading_service import ReadingBudget
        from app.services import agent_controlled_excerpt_tool_service as excerpts
        from app.services import document_dual_layer_rag_service as retrieval
        from app.services import source_qa_retrieval_policy as policy
        vid,run,old,sid=self.replacement();context=self.freeze(vid);version=self.version(vid)
        frozen=dict(patient_record_context=context,question='用了哪些药？',context={'documents':[]},scope={},retrieval_policy={})
        with patch.object(reading,'get_conn',self.connection),patch.object(reading,'live',return_value=(context,version,{'parse_run_id':run})), \
             patch.object(reading.index,'authorize_retrieval_transmission'),patch.object(excerpts,'_explicit_source_pages',return_value=[]), \
             patch.object(excerpts,'_controlled_retrieval_kwargs',return_value=({},None)), \
             patch.object(retrieval,'retrieve_dual_layer_candidates',return_value=([{'synthetic':True}],{'retrieval_status':'complete'})) as search, \
             patch.object(policy,'admit_objects',side_effect=lambda candidates,*a,**k:candidates), \
             patch.object(reading,'read',return_value=([{'text':'synthetic original'}],{'complete':True})) as read, \
             patch('app.services.patient_record_medication_tool.material_list',side_effect=AssertionError('old projection')):
            units,trace=reading.retrieve(frozen,'用了哪些药？',ReadingBudget(),time.monotonic()+20,lambda:None)
            search.assert_called_once();read.assert_called_once();self.assertEqual(units,[{'text':'synthetic original'}])
            self.assertIn('正在重建',trace['record_facts_audit']['gaps'][0])
            with patch.object(reading,'live',side_effect=ValueError('PATIENT_RECORD_INDEX_FAILED:synthetic')):
                with self.assertRaisesRegex(ValueError,'INDEX_FAILED'):reading.retrieve(frozen,'用了哪些药？',ReadingBudget(),time.monotonic()+20,lambda:None)
            self.assertEqual(search.call_count,1) # Index failure cannot be bypassed by fact fallback.

    def test_terminal_failure_quota_no_storm_scoped_resume_and_cancel_fence(self):
        from app.llm.provider_quota import ProviderQuotaExhausted,CODE
        vid,run,old,sid=self.replacement();gid=maintenance.request(self.target(sid))['generation_id']
        with patch.object(store,'facts_enabled',return_value=False), patch.object(store,'get_settings',return_value=replace(store.get_settings(),patient_record_fact_concurrency=1)):
            with patch.object(store,'call_model',side_effect=ProviderQuotaExhausted('Arrearage',400)) as fake:store.process_step(gid)
            self.assertEqual(fake.call_count,1)
            self.assertEqual(self.generation(gid)['status'],'failed')
            for _ in range(3):store.prepare_facts(vid)
            self.assertNotIn(gid,[r['generation_id'] for r in store.pending()])
            with self.connection() as conn:
                state=store.progress(conn,run)
                self.assertEqual((state['status'],state['error_code']),('failed',CODE));self.assertIn('暂未完成',state['notice'])
                self.assertTrue(store.resume_quota(conn,self.version(vid),{'parse_run_id':run})['resumed'])
            job=store.claim(gid);receipt=maintenance.request(self.target(sid))
            with self.connection() as conn:
                with self.assertRaisesRegex(ValueError,'SCOPE_INVALID'):
                    maintenance.control(conn,vid,receipt['request_id'],action='cancel') # ops cannot cancel auto work
            with self.connection() as conn:maintenance.control(conn,vid,receipt['request_id'],action='cancel',origin='structure_publication')
            self.assertFalse(store.publish(job))
            with patch.object(store,'call_model',side_effect=AssertionError('cancelled model')):store.process_step(gid);store.prepare_facts(vid)
            self.assertEqual(maintenance.request(self.target(sid))['status'],'cancelled')
            with self.connection() as conn:maintenance.control(conn,vid,receipt['request_id'],action='resume',origin='structure_publication')
            self.assertEqual(self.drain_facts(gid)['status'],'published')

    def test_no_receipt_stale_semantics_every_read_and_old_frozen_tuple(self):
        from app.services import patient_record_tools as tools,patient_record_slim_tools as slim
        from app.services.patient_record_qa_contract import ToolInput
        vid,run,old,sid=self.replacement()
        with self.connection() as conn:conn.execute("UPDATE patient_record_structures SET state_json=(state_json::jsonb-'facts_maintenance')::text WHERE structure_id=%s",(sid,))
        with patch.object(store,'facts_enabled',return_value=False):
            context=self.freeze(vid)
            self.assertIn('需要重新生成',context['facts_availability']['notice'])
            self.assertNotIn('正在重建',context['facts_availability']['notice'])
            base=f'/api/v1/patient-records/versions/{vid}'
            summary=self.client().get(base+'/facts/summary').json()['data']
            self.assertFalse(summary['has_published']);self.assertTrue(all(d['count']==0 for d in summary['dimensions'].values()))
            listing=self.client().get(base+'/facts').json()['data'];self.assertIsNone(listing['total']);self.assertEqual(listing['items'],[])
            self.assertFalse(self.client().get(base).json()['data']['processing']['classification']['has_published'])
            with self.connection() as conn:
                self.assertEqual(tools.metadata(conn,context)['classification_status'],'unavailable')
                unavailable=slim.records(conn,context,self.version(vid),{'parse_run_id':run},ToolInput(tool='patient_record_list_records',binding_revision=1,category='medication_order'),'call')
                self.assertIsNone(unavailable['total'])
                historical={**context,'structure_id':self.generation(old)['structure_id'],'generation_id':old,'directory':{'items':[]}}
                store.validate_frozen(conn,historical)
                with self.assertRaisesRegex(ValueError,'scope_mismatch'):store.validate_frozen(conn,{**context,'generation_id':old})

    def test_new_structure_parse_void_and_forged_permissions_never_call_model(self):
        for mutation in ('structure','parse','void','forged_version','forged_parse','forged_sid','forged_source'):
            with self.subTest(mutation=mutation):
                vid,run,old,sid=self.replacement();receipt=maintenance.request(self.target(sid));gid=receipt['generation_id'];job=store.claim(gid)
                with self.connection() as conn:
                    if mutation=='structure':conn.execute("UPDATE patient_record_structures SET status='superseded' WHERE structure_id=%s",(sid,))
                    elif mutation=='parse':conn.execute('UPDATE encounter_versions SET parse_run_id=NULL WHERE version_id=%s',(vid,))
                    elif mutation=='void':conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(vid,))
                    else:
                        key={'forged_version':'version_id','forged_parse':'parse_run_id','forged_sid':'target_structure_id','forged_source':'from_generation_id'}[mutation]
                        receipt[key]='forged';maintenance.save(conn,sid,receipt)
                self.assertFalse(store.publish(job))
                with self.connection() as conn:conn.execute("UPDATE encounter_fact_generations SET status='pending',lease_token=NULL WHERE generation_id=%s",(gid,))
                with patch.object(store,'facts_enabled',return_value=False),patch.object(store,'call_model',side_effect=AssertionError('forged model')):store.process_step(gid)
                self.assertNotEqual(self.generation(gid)['status'],'published')

    def test_s3_publication_revokes_g2_and_rebuilds_only_s3(self):
        vid,run,old,sid=self.replacement();g2=maintenance.request(self.target(sid))['generation_id'];job=store.claim(g2)
        with patch.object(structure,'RULESET','patient_document_structure/stale-test-third'),patch.object(store,'facts_enabled',return_value=False):
            with self.connection() as conn:s3=structures.schedule(conn,self.version(vid))
            self.assertEqual(self.drain(s3)['status'],'complete')
            self.assertEqual(maintenance.request(self.target(sid))['status'],'superseded')
            self.assertFalse(store.publish(job))
            receipt=maintenance.request(self.target(s3));self.assertEqual(receipt['from_generation_id'],old)
            g3=receipt['generation_id'];self.assertNotEqual(g3,g2)
            self.assertEqual(self.drain_facts(g3)['status'],'published')
            self.assertEqual((self.freeze(vid)['structure_id'],self.freeze(vid)['generation_id']),(s3,g3))

    def test_concurrent_publication_freeze_and_duplicate_schedule(self):
        vid,run,old,sid=self.replacement(publish=False)
        # Complete S2 on a separate connection while readers freeze repeatedly.
        version=self.version(vid)
        bound=dict(binding_id='unused',session_id='synthetic-session',encounter_id=version['encounter_id'],version_id=vid,revision=1)
        user=CurrentUser(self.owner,'member','synthetic','test','standard')
        retries=[]
        def reader():
            result=[]
            for _ in range(8):
                try:
                    with self.connection() as conn:result.append(chat.start_context(conn,'synthetic-session',user,1)[0])
                except ValueError as exc:
                    self.assertEqual(str(exc),'PATIENT_RECORD_CONTENT_CHANGED_RETRY');retries.append(1)
            return result
        with patch.object(store,'facts_enabled',return_value=False),patch.object(chat,'binding',return_value=(bound,version)),patch.object(chat,'execute'):
            with ThreadPoolExecutor(max_workers=3) as pool:
                publish=pool.submit(self.drain,sid)
                reads=[pool.submit(reader) for _ in range(2)]
                self.assertEqual(publish.result(timeout=20)['status'],'complete')
                contexts_read=[ctx for future in reads for ctx in future.result(timeout=20)]
            for ctx in contexts_read:
                if ctx['generation_id']:self.assertEqual(self.generation(ctx['generation_id'])['structure_id'],ctx['structure_id'])
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda _:store.prepare_facts(vid),range(2)))
        with self.connection() as conn:self.assertEqual(conn.execute('SELECT count(*) n FROM encounter_fact_generations WHERE structure_id=%s',(sid,)).fetchone()['n'],1)

    def test_historical_complete_revival_registers_request(self):
        vid,run,old,sid=self.replacement()
        with patch.object(store,'facts_enabled',return_value=False):self.assertEqual(self.drain_facts(maintenance.request(self.target(sid))['generation_id'])['status'],'published')
        with patch.object(structure,'RULESET','patient_document_structure/stale-test-old'),patch.object(store,'facts_enabled',return_value=False):
            with self.connection() as conn:revived=structures.schedule(conn,self.version(vid))
            self.assertEqual(self.target(revived)['status'],'complete')
            receipt=maintenance.request(self.target(revived))
            self.assertEqual(receipt['target_structure_id'],revived)
            self.assertEqual(receipt['status'],'requested')
            store.prepare_facts(vid)
            g3=maintenance.request(self.target(revived))['generation_id']
            self.assertEqual(self.drain_facts(g3)['status'],'published')
        # A second revival is a NEW replacement from G3; an old completed
        # receipt on S2 must not swallow it or reopen an old cancelled input.
        with patch.object(store,'facts_enabled',return_value=False):
            with self.connection() as conn:self.assertEqual(structures.schedule(conn,self.version(vid)),sid)
            latest=maintenance.request(self.target(sid))
            self.assertEqual(latest['from_generation_id'],g3);self.assertEqual(latest['status'],'requested')

    def test_ops_readonly_whitelist_ownership_cancel_resume_and_estimates(self):
        from contextlib import redirect_stdout,redirect_stderr
        from app.core import database
        path=Path(__file__).resolve().parents[3]/'scripts/ops/rebuild_stale_record_facts.py'
        spec=importlib.util.spec_from_file_location('stale_facts_ops',path);ops=importlib.util.module_from_spec(spec);spec.loader.exec_module(ops)
        vid,run,old,sid=self.replacement(hook_failure=True)
        with self.connection() as conn:conn.execute("UPDATE patient_record_structures SET state_json=(state_json::jsonb-'facts_maintenance')::text WHERE structure_id=%s",(sid,))
        def invoke(args):
            output=io.StringIO()
            with patch.object(database,'get_conn',self.connection),redirect_stdout(output):ops.main(args)
            return json.loads(output.getvalue())
        with patch.object(store,'call_model',side_effect=AssertionError('ops cannot call model')):
            listing=invoke(['--version',vid]);self.assertEqual(listing['count'],1)
            self.assertEqual(listing['items'][0]['pages'],3)
            self.assertIsNone(maintenance.request(self.target(sid)))
            batch=uuid.uuid4().hex;args=['--version',vid,'--batch-id',batch]
            with redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):ops.main(['--execute'])
            receipt=invoke(['--execute',*args]);self.assertEqual(receipt['status'],'requested')
            self.assertEqual(invoke(['--execute',*args])['request_id'],receipt['request_id'])
            self.assertEqual(invoke(['--status',*args])['count'],1)
            with self.assertRaisesRegex(ValueError,'SCOPE_INVALID'):invoke(['--cancel','--version',vid,'--batch-id',uuid.uuid4().hex])
            self.assertEqual(invoke(['--cancel',*args])['status'],'cancelled')
            with patch.object(store,'facts_enabled',return_value=False):store.prepare_facts(vid)
            self.assertNotIn(vid,[r['version_id'] for r in store.pending_versions()])
            self.assertEqual(invoke(['--resume',*args])['status'],'requested')
            with patch.object(store,'facts_enabled',return_value=False):store.prepare_facts(vid)
            self.assertTrue(invoke(['--status',*args])['items'][0]['generation_id'])
        self.assertNotIn('Cefuroxime',json.dumps(listing))

    def test_cancelled_late_exception_cannot_change_request_or_work(self):
        vid,run,old,sid=self.replacement();receipt=maintenance.request(self.target(sid));gid=receipt['generation_id']
        entered=threading.Event();release=threading.Event()
        def blocked(*args):
            entered.set();release.wait(10);raise ValueError('MODEL_NOT_AUTHORIZED')
        with patch.object(store,'facts_enabled',return_value=False),patch.object(store,'call_model',side_effect=blocked),patch.object(store,'get_settings',return_value=replace(store.get_settings(),patient_record_fact_concurrency=1)):
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending=pool.submit(store.process_step,gid);self.assertTrue(entered.wait(10))
                with self.connection() as conn:
                    progress=store.progress(conn,run)
                    self.assertEqual(progress['status'],'running');self.assertIn('正在重建',progress['notice'])
                with self.connection() as conn:maintenance.control(conn,vid,receipt['request_id'],action='cancel',origin='structure_publication')
                release.set();pending.result(timeout=10)
        self.assertEqual(maintenance.request(self.target(sid))['status'],'cancelled')
        self.assertEqual(self.generation(gid)['error_code'],'FACT_MAINTENANCE_CANCELLED')

    def test_preparation_failure_is_terminal_visible_and_explicitly_resumable(self):
        vid,run,old,sid=self.replacement(hook_failure=True)
        with patch.object(store,'facts_enabled',return_value=False),patch.object(store,'load_input',side_effect=ValueError('COVERAGE_INVALID')):
            store.prepare_facts(vid)
        receipt=maintenance.request(self.target(sid))
        self.assertEqual((receipt['status'],receipt['error_code']),('failed','COVERAGE_INVALID'))
        self.assertNotIn(vid,[r['version_id'] for r in store.pending_versions()])
        with self.connection() as conn:
            self.assertEqual(store.progress(conn,run)['status'],'failed')
            maintenance.control(conn,vid,receipt['request_id'],action='resume',origin='structure_publication')
        with patch.object(store,'facts_enabled',return_value=False):store.prepare_facts(vid)
        self.assertEqual(maintenance.request(self.target(sid))['status'],'pending')


from tests.unit.test_his_snapshot_facts_pg import HisFactsPGTests


class HisReplacementPGTests(HisFactsPGTests):
    def setUp(self):
        super().setUp()
        # Maintenance machinery under test; production follows the global switch.
        self.enterContext(patch.object(maintenance,'auto_rebuild_enabled',return_value=True))

    def test_his_common_publication_registers_scoped_maintenance_while_narrative_paused(self):
        from app.services import patient_record_snapshots as his
        from tests.support.his_facts import detail
        _,version,gid=self.create(detail('m'))
        self.drain(gid)
        with patch.object(his,'directory_ruleset',return_value='mda-snapshot-directory/stale-test'),patch.object(store,'facts_enabled',return_value=False):
            with self.connection() as conn:
                live=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(version['version_id'],)).fetchone()
                snapshot=his.load_snapshot(conn,live);his.publish_directory(conn,live,snapshot)
                target=structures.readable_row(conn,live['version_id'],live['parse_run_id'])
                receipt=maintenance.request(target)
                self.assertEqual(receipt['from_generation_id'],gid)
                new=store.schedule(conn,live)
            with patch.object(store,'call_model',side_effect=AssertionError('HIS narrative paused')) as fake:
                self.assertEqual(self.drain(new)['status'],'published');fake.assert_not_called()
            with self.connection() as conn:
                self.assertEqual(conn.execute('SELECT structure_id FROM encounter_fact_generations WHERE generation_id=%s',(new,)).fetchone()['structure_id'],target['structure_id'])
                with self.assertRaisesRegex(ValueError,'PATIENT_RECORD_FACTS_PAUSED'):store.organize_narrative(conn,live)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(case(name) for case in (StaleFactsPGTests,HisReplacementPGTests) for name in loader.getTestCaseNames(case) if name in case.__dict__)
