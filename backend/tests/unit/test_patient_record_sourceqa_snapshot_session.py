"""Synthetic files + SQL state, real snapshot verification and ACL; no DB/model."""
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import json
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.services import patient_record_runtime_source as runtime
from app.services import patient_record_snapshots as his
from app.services import patient_record_sourceqa_reading as reading
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_chat as chat, patient_record_access as access
from app.services import patient_record_processing as processing, patient_record_versions as versions
from app.services import patient_record_run_context as run_context
from app.services import patient_record_facts_storage as facts_storage
from app.services import patient_record_structure_storage as storage
from app.services.source_qa_contract import digest
from tests.support.his_facts import detail


class SnapshotSessionTests(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        raw = dict(info=dict(id='info',instid='synthetic',mc_code='synthetic'), data=[detail('a'),detail('b')])
        original = self.root/'original.json'; original.write_text(json.dumps(raw, ensure_ascii=False))
        payload = his.normalize_payload(raw,'2026-01-01','2026-01-01')
        self.version = dict(version_id='v', encounter_id='e', document_id='d',file_id='f',parse_run_id='p',revision=1,
            status='active',file_sha256=his.file_hash(original),source_kind='mda_medcase',uploaded_by='u',stored_path=str(original),
            source_metadata_json=dict(raw_sha256=digest(raw),normalized_sha256=digest(payload.model_dump()),
                source=dict(source_read_started_at='2026-01-01',source_read_completed_at='2026-01-01')))
        units=his.build_units(payload,self.version)
        manifest=his.build_manifest(payload,self.version,units)
        self.paths={}
        for name, data in [('normalized',payload.model_dump()),('manifest',manifest)]:
            path=self.root/(name+'.json');path.write_text(json.dumps(data,ensure_ascii=False))
            self.paths[name]=dict(path=str(path),sha256=his.file_hash(path))
        for i,u in enumerate(units):
            u['order_index']=i
            u['source']['locator']=his.SourceLocator.model_validate({**u['source']['locator'], 'manifest_sha256':self.paths['manifest']['sha256']}).model_dump()
        self.units=units
        input_hash=digest(dict(snapshot=self.version['file_sha256'],manifest=self.paths['manifest']['sha256'],
            ruleset=his.directory_ruleset(self.version),mapping=his.MAPPING_VERSION,segments=his.SEGMENT_VERSION))
        directory=his.build_directory(payload,self.version,units,'sid')
        snap=dict(version_id='v',parse_run_id='p',input_hash=input_hash,units=units,manifest=manifest)
        artifact=self.root/'directory.json';artifact.write_text(json.dumps(dict(**snap,directory=directory),ensure_ascii=False))
        self.structure=dict(structure_id='sid',version_id='v',parse_run_id='p',input_hash=input_hash,status='complete',
            artifact_path=str(artifact),artifact_sha256=his.file_hash(artifact),result_json=json.dumps(directory),
            state_json=json.dumps(dict(ruleset=his.directory_ruleset(self.version))))
        self.run=dict(parse_run_id='p',parse_status='success',parse_strategy='snapshot_transcription/v1',parser_backend='mda_snapshot_v1',
            source_document_id='d',source_file_id='f',source_file_sha256=self.version['file_sha256'],artifact_paths_json=json.dumps(self.paths))
        self.generation=dict(generation_id='g',version_id='v',parse_run_id='p',structure_id='sid',input_hash='fact-input',
            status='published',coverage_json='{"units":{}}',terminology_context={'ref':{'mode':'legacy'}})
        self.actor=dict(user_id='u',role='member',display_name='synthetic',access_profile='standard',is_active=True)
        self.bound=dict(binding_id='b',session_id='s',encounter_id='e',version_id='v',revision=1,is_bound=True)
        self.session=dict(session_id='s',user_id='u',session_type='patient_record')
        self.context=dict(user_id='u',session_id='s',qa_run_id='qa',binding_id='b',encounter_id='e',version_id='v',revision=1,
            version_revision=1,document_id='d',parse_run_id='p',page_manifest=self.paths['manifest']['sha256'],
            file_sha256=self.version['file_sha256'],file_id='f',structure_id='sid',generation_id='g',terminology_ref={'mode':'legacy'})
        self.missing=set()
        self.conn=MagicMock()
        for module in (runtime,his,index,chat,access,versions,processing,run_context,facts_storage):
            self.stack.enter_context(patch.object(module,'fetch_one',side_effect=self.sql))
        self.stack.enter_context(patch.object(his,'fetch_all',side_effect=self.rows))
        self.context.update(runtime.source_context(self.conn,self.version))
        self.context['directory']=runtime.snapshot_material(self.conn,self.version)[1]
        self.frozen=reading.freeze_context(copy.deepcopy(self.context),'住院期间用过甲药吗？',[])
        self.index_row=dict(status='complete',projection_id=index.projection(self.context),collection_name='test',chunk_count=1)
        self.stack.enter_context(patch('app.core.config.get_settings',return_value=MagicMock(qdrant_collection='test')))
        self.load=self.stack.enter_context(patch.object(his,'load_snapshot',wraps=his.load_snapshot))
        self.directory_load=self.stack.enter_context(patch.object(his,'snapshot_directory',wraps=his.snapshot_directory))

    def sql(self, conn, query, args):
        if any('FROM '+table in query for table in self.missing):return None
        if 'FROM users' in query: result=self.actor
        elif 'FROM chat_sessions' in query: result=self.session
        elif 'FROM chat_patient_record_bindings' in query: result=self.bound
        elif 'FROM encounter_versions' in query: result=self.version
        elif 'FROM encounter_merges' in query: result=None
        elif 'FROM encounters' in query: result=dict(encounter_id='e',uploaded_by='u')
        elif 'FROM patient_record_qa_runs' in query: result=dict(context_json=json.dumps(self.context))
        elif 'FROM files' in query: result=dict(stored_path=self.version['stored_path'],storage_backend='local',storage_key=None)
        elif 'FROM document_parse_runs' in query:
            result=self.run if all(self.run.get(k)==v for k,v in zip(('parse_run_id','source_document_id','source_file_id','source_file_sha256','parse_strategy'),args)) else None
        elif 'FROM encounter_fact_generations' in query:
            result=self.generation
            if "AND structure_id=%s" in query:
                result=self.generation if all(self.generation.get(k)==value for k,value in zip(
                    ('generation_id','version_id','parse_run_id','structure_id'),args)) else None
        elif 'FROM patient_record_sourceqa_indexes' in query: result=self.index_row
        elif 'FROM patient_record_structures' in query:
            if 'status=\'complete\'' in query:
                result=self.structure if self.structure['status']=='complete' and args[2]==self.structure['input_hash'] else None
            else: result=self.structure if args[0]==self.structure['structure_id'] else None
        else: raise AssertionError(query)
        return copy.deepcopy(result)

    def rows(self,conn,query,args):
        self.assertIn('document_content_units',query)
        return [{**{k:u[k] for k in ('unit_id','order_index','unit_type','full_text','page_no')},
            **{k+'_json':json.dumps(u.get(k),ensure_ascii=False) if u.get(k) is not None else None
               for k in ('source','content','coordinates','table_ref')}} for u in self.units]

    def test_one_complete_validation_shared_by_live_raw_receipt_mapping_and_canonical(self):
        with runtime.qa_validation_session(self.frozen) as session:
            for _ in range(3):reading.live(self.conn,self.frozen)
            raw,directory=runtime.snapshot_material(self.conn,self.version)
            canonical,_=runtime.canonical_snapshot(self.conn,self.version)
            self.assertIsNone(canonical['units'][0]['source']['locator']['record_document_id'])
            self.assertIsNotNone(raw['units'][0]['source']['locator']['record_document_id'])
            index.page_units(self.conn,self.context,self.version,self.run,None)
            unit=raw['units'][0]
            runtime.receipt_provenance(self.conn,self.context,unit['unit_id'],0,len(unit['full_text']),unit['full_text'],
                'full_text',{},citable=True)
            with self.assertRaisesRegex(ValueError,'EXCERPT_INVALID'):
                runtime.receipt_provenance(self.conn,self.context,unit['unit_id'],0,2,'假文','full_text',{},citable=True)
            raw['units'][0]['source']['locator']['detail_id']='forged'
            self.assertNotEqual(runtime.snapshot_material(self.conn,self.version)[0]['units'][0]['source']['locator']['detail_id'],'forged')
            self.assertEqual(self.load.call_count,1);self.assertEqual(self.directory_load.call_count,1)
            self.assertEqual(session.metrics['light_check']['count'],3)
        self.assertIsNone(runtime.active_session())
        self.assertTrue(session.closed)

    def test_next_dispatch_stops_for_live_acl_binding_and_identity_changes(self):
        changes=[(self.bound,'is_bound',False),(self.bound,'revision',2),(self.session,'user_id','other'),
            (self.session,'session_type','ordinary'),(self.actor,'is_active',False),(self.actor,'role','guest'),
            (self.actor,'access_profile','chat_first'),(self.version,'uploaded_by','other'),(self.version,'status','voided'),
            (self.version,'revision',2),(self.version,'file_sha256','other'),(self.version,'parse_run_id','other'),
            (self.context,'generation_id','other'),(self.context,'structure_id','other'),(self.context,'terminology_ref',{'changed':True}),
            (self.generation,'input_hash','other'),(self.generation,'structure_id','other'),(self.generation,'parse_run_id','other'),
            (self.structure,'result_json','{}'),(self.structure,'state_json','{}'),(self.structure,'artifact_sha256','other'),
            (self.structure,'artifact_path','/tmp/missing'),(self.structure,'status','failed'),
            (self.index_row,'status','failed'),(self.index_row,'status','running'),(self.index_row,'collection_name','other'),
            (self.index_row,'projection_id','other'),(self.index_row,'chunk_count',0),(self.index_row,'chunk_count',2)]
        for obj,field,value in changes:
            with self.subTest(field=field,value=value),runtime.qa_validation_session(self.frozen):
                reading.live(self.conn,self.frozen)
                old=obj.get(field);obj[field]=value
                read=MagicMock();receipt=MagicMock()
                try:
                    with self.assertRaises((ValueError,HTTPException,OSError)):
                        reading.live(MagicMock(),self.frozen);read();receipt()
                    read.assert_not_called();receipt.assert_not_called()
                finally:obj[field]=old

    def test_pinned_published_generation_can_be_legitimately_superseded(self):
        with runtime.qa_validation_session(self.frozen):
            reading.live(self.conn,self.frozen)
            self.version['current_fact_generation_id']='new'
            self.generation['status']='superseded'
            reading.live(MagicMock(),self.frozen)
            self.generation['coverage_json']='{}'
            with self.assertRaises(ValueError):reading.live(MagicMock(),self.frozen)

    def test_file_stat_changes_stop_next_page_for_all_four_files(self):
        for path in [self.version['stored_path'],self.paths['normalized']['path'],self.paths['manifest']['path'],self.structure['artifact_path']]:
            p=Path(path);saved=p.read_bytes()
            with self.subTest(file=p.name),runtime.qa_validation_session(self.frozen):
                reading.live(self.conn,self.frozen)
                p.write_bytes(saved+b' ')
                try:
                    with self.assertRaises(ValueError):reading.live(MagicMock(),self.frozen)
                finally:p.write_bytes(saved)

    def test_same_stat_tampering_never_enters_owned_material_and_full_revalidate_rejects(self):
        with runtime.qa_validation_session(self.frozen) as session:
            reading.live(self.conn,self.frozen)
            baseline=copy.deepcopy(session.baseline)
            old_text=self.units[0]['full_text']
            self.units[0]['full_text']='被改现场'
            # Metadata/stat unchanged; cached contents must remain the verified ones.
            self.assertEqual(session._stamp(self.conn,self.version),baseline)
            self.assertEqual(runtime.snapshot_material(self.conn,self.version)[0]['units'][0]['full_text'],old_text)
            with self.assertRaisesRegex(ValueError,'SNAPSHOT_UNIT_CORRUPT'):
                reading.revalidate(self.conn,self.frozen,{})
        self.units[0]['full_text']=old_text
        with runtime.qa_validation_session(self.frozen) as session:
            reading.live(self.conn,self.frozen)
            original=Path(self.version['stored_path']);saved=original.read_text()
            original.write_text(saved.replace('甲药','乙药'))
            # Even if stat is spoofed, the only preparation view is the old text.
            with patch.object(session,'_stamp',return_value=copy.deepcopy(session.baseline)):
                reading.live(self.conn,self.frozen)
                self.assertEqual(runtime.snapshot_material(self.conn,self.version)[0]['units'][0]['full_text'],old_text)
                with self.assertRaisesRegex(ValueError,'ORIGINAL_CORRUPT'):
                    reading.revalidate(self.conn,self.frozen,{})

    def test_first_complete_validation_failure_never_registers_half_material(self):
        cases=['original','normalized','manifest','missing_unit','text','locator','directory','result','ruleset']
        for case in cases:
            with self.subTest(case=case):
                old_units=copy.deepcopy(self.units);old_structure=copy.deepcopy(self.structure)
                files={p:p.read_bytes() for p in self.root.iterdir()}
                if case in ('original','normalized','manifest'):
                    p=Path(self.version['stored_path']) if case=='original' else Path(self.paths[case]['path']);p.write_text('{}')
                elif case=='missing_unit':self.units.pop()
                elif case=='text':self.units[0]['full_text']='forged'
                elif case=='locator':self.units[0]['source']['locator']['detail_start']=3
                elif case=='directory':Path(self.structure['artifact_path']).write_text('{}')
                elif case=='result':self.structure['result_json']='{}'
                else:self.structure['state_json']='{}'
                try:
                    with runtime.qa_validation_session(self.frozen) as session:
                        with self.assertRaises((ValueError,KeyError)):reading.live(self.conn,self.frozen)
                        self.assertIsNone(session.canonical)
                finally:
                    self.units=old_units;self.structure=old_structure
                    for p,data in files.items():p.write_bytes(data)

    def test_revalidate_always_loads_complete_and_validates_each_source(self):
        with runtime.qa_validation_session(self.frozen):
            reading.live(self.conn,self.frozen)
            unit=index.page_units(self.conn,self.context,self.version,self.run,None)[0]
            before=self.load.call_count
            reading.revalidate(self.conn,self.frozen,{'S1':unit})
            self.assertGreater(self.load.call_count,before)
            for field,value in [('text','changed'),('recognition','changed'),('source_identity',{}),('locators',[]),('physical_spans',[{}])]:
                corrupt={**unit,field:value}
                with self.subTest(field=field),self.assertRaises(ValueError):
                    reading.revalidate(self.conn,self.frozen,{'S1':corrupt})

    def test_default_no_session_and_pdf_do_not_reuse(self):
        for _ in range(2):runtime.snapshot_material(self.conn,self.version)
        self.assertEqual(self.load.call_count,2)
        with runtime.qa_validation_session({'patient_record_context':{'source_kind':'pdf'}}):
            self.assertIsNone(runtime.active_session())
            runtime.snapshot_material(self.conn,self.version)
        self.assertEqual(self.load.call_count,3)
        self.assertIsNone(runtime.canonical_snapshot(self.conn,self.version))

    def test_parallel_thread_context_and_cancelled_owner_close_capability(self):
        async def run():
            async def one(name):
                f=copy.deepcopy(self.frozen);f['patient_record_context']['qa_run_id']=name
                f['question']='问题'+name;f['hash']=digest({k:v for k,v in f.items() if k!='hash'})
                with runtime.qa_validation_session(f) as session:
                    await asyncio.sleep(0)
                    def worker():
                        self.assertIs(runtime.active_session(),session)
                        runtime.snapshot_material(self.conn,self.version)
                        return runtime.active_session()
                    got=await asyncio.to_thread(worker)
                    self.assertIs(got,session)
                    self.assertEqual(got.context['qa_run_id'],name)
                    return session
            sessions=await asyncio.gather(one('one'),one('two'))
            self.assertIsNot(sessions[0],sessions[1]);self.assertTrue(all(s.closed for s in sessions))
            self.assertIsNot(sessions[0].canonical,sessions[1].canonical)
            entered=threading.Event();release=threading.Event();done=threading.Event();outcomes=[]
            async def cancelled():
                with runtime.qa_validation_session(self.frozen):
                    def worker():
                        entered.set();release.wait(5)
                        for force in (False,True):
                            try:
                                if force:
                                    with runtime.full_validation():runtime.active_session()
                                else:runtime.active_session()
                                outcomes.append('unexpected access')
                            except ValueError as exc:outcomes.append(str(exc))
                        done.set()
                    await asyncio.to_thread(worker)
            task=asyncio.create_task(cancelled())
            while not entered.is_set():await asyncio.sleep(.001)
            task.cancel()
            try:await task
            except asyncio.CancelledError:pass
            release.set()
            while not done.is_set():await asyncio.sleep(.001)
            self.assertEqual(outcomes,['PATIENT_RECORD_QA_SESSION_CLOSED']*2)
            self.assertIsNone(runtime.active_session())
        asyncio.run(run())

    def test_finish_full_mode_covers_real_receipt_and_terminal_write(self):
        from app.services import patient_record_sourceqa_service as service
        from app.services import patient_record_qa_evidence as evidence
        state=dict(question='住院期间用过甲药吗？',recent=[],upload_sequence=1,uploaded_at='t')
        public_calls=[]
        original_public=service.public_result
        def public(*args):
            self.assertIsNone(runtime.active_session())
            before=self.load.call_count
            result=original_public(*args)
            self.assertGreater(self.load.call_count,before)  # real receipt provenance reload
            public_calls.append(result)
            return result
        def terminal(*args):
            self.assertIsNone(runtime.active_session())
            self.assertEqual(args[-1]['status'],'complete')
        async def loop(frozen,**kw):
            unit=index.page_units(self.conn,self.context,self.version,self.run,None)[0]
            kw['checkpoint_fn']('qa','qa',sources={'S1':unit})
            kw['finish_fn']('qa','qa',dict(body='记录见原文 [S1]',completeness='answered'))
        with patch.object(service,'get_conn',return_value=self.conn), \
             patch.object(service,'fetch_one',return_value=dict(cancel_requested=False,state_json='{"status":"running"}')), \
             patch.object(service,'execute'),patch.object(reading,'warm_reranker'), \
             patch.object(service,'Enhanced',return_value=MagicMock()), \
             patch.object(service,'public_result',side_effect=public), \
             patch.object(evidence,'execute'),patch.object(evidence,'mark_returned'), \
             patch('app.services.patient_record_qa_store.write_terminal',side_effect=terminal):
            asyncio.run(service.execute_run('s',None,'qa',(self.context,state,{}),execute_source_qa_fn=loop))
        self.assertEqual(len(public_calls),1)
        self.assertEqual(len(public_calls[0]['citations']),1)
        self.assertIsNone(runtime.active_session())
        self.assertIn('preparation',state['source_qa_execution'])

    def test_stale_transition_is_visible_in_progress_success_and_failure(self):
        from app.services import patient_record_sourceqa_service as service
        from app.services import patient_record_qa_evidence as evidence
        notice='病历结构已更新，用药整理正在重建。本次先按病历原文查找。'
        self.context['facts_availability']=dict(reason='stale_structure',maintenance_status='pending',notice=notice)
        for failed in (False,True):
            with self.subTest(failed=failed):
                state=dict(question='住院期间用过甲药吗？',recent=[],upload_sequence=1,uploaded_at='t')
                saved=[]
                async def loop(frozen,**kw):
                    unit=index.page_units(self.conn,self.context,self.version,self.run,None)[0]
                    kw['checkpoint_fn']('qa','qa',sources={'S1':unit},progress={'label':'读取原文'})
                    self.assertIn(notice,state['progress']['label'])
                    kw['finish_fn']('qa','qa',None if failed else dict(body='记录见原文 [S1]',completeness='answered'),
                        **({'error':'PATIENT_RECORD_INDEX_FAILED:unknown'} if failed else {}))
                with patch.object(service,'get_conn',return_value=self.conn), \
                     patch.object(service,'fetch_one',return_value=dict(cancel_requested=False,state_json='{"status":"running"}')), \
                     patch.object(service,'execute'),patch.object(reading,'warm_reranker'), \
                     patch.object(service,'Enhanced',return_value=MagicMock()),patch.object(evidence,'execute'),patch.object(evidence,'mark_returned'), \
                     patch('app.services.patient_record_qa_store.write_terminal',side_effect=lambda *a:saved.append(copy.deepcopy(a[-1]))):
                    asyncio.run(service.execute_run('s',None,'qa',(self.context,state,{}),execute_source_qa_fn=loop))
                self.assertIn(notice,saved[-1]['result']['notice'])
                self.assertEqual(saved[-1]['result']['status'],'failed' if failed else 'complete')
                if failed:self.assertIn('索引建立失败',saved[-1]['result']['failure']['message'])

    def test_checkpoint_cancel_terminal_missing_deadline_before_dispatch_and_audit_keeps_error(self):
        from app.services import patient_record_sourceqa_service as service
        for failure in ('cancel','terminal','missing','deadline'):
            with self.subTest(failure=failure):
                state=dict(question='住院期间用过甲药吗？',recent=[],upload_sequence=1,uploaded_at='t')
                row=dict(cancel_requested=False,state_json='{"status":"running"}')
                live_calls=[]
                actual_live=reading.live
                def live(*a,**k):
                    live_calls.append(1)
                    return actual_live(*a,**k)
                async def loop(frozen,**kw):
                    row.update(cancel_requested=failure=='cancel',state_json=json.dumps(dict(status='failed' if failure=='terminal' else 'running')))
                    before=len(live_calls)
                    downstream=MagicMock()
                    with patch.object(service,'fetch_one',return_value=None if failure=='missing' else row), \
                         patch.object(service.time,'time',return_value=10**12 if failure=='deadline' else 1):
                        with self.assertRaisesRegex(ValueError,'cancelled_or_expired'):
                            kw['checkpoint_fn']('qa','qa');downstream()
                    self.assertEqual(len(live_calls),before)
                    downstream.assert_not_called()
                    raise RuntimeError('original failure')
                with patch.object(service,'get_conn',return_value=self.conn), \
                     patch.object(service,'fetch_one',return_value=row),patch.object(service,'execute'), \
                     patch.object(reading,'live',side_effect=live),patch.object(reading,'warm_reranker'), \
                     patch.object(service,'Enhanced',return_value=MagicMock()), \
                     self.assertRaisesRegex(RuntimeError,'original failure'):
                    asyncio.run(service.execute_run('s',None,'qa',(self.context,state,{}),execute_source_qa_fn=loop))
                self.assertIsNone(runtime.active_session())
                if failure != 'terminal':
                    self.assertIn('checkpoint',state['source_qa_execution']['preparation'])

    def test_failure_statistics_finally_preserves_budget_reason_without_source_text(self):
        from app.services import patient_record_sourceqa_facts as facts
        from app.services.material_blocks.run_budget import RunBudget, BudgetExceeded
        from app.services.document_source_reading_service import ReadingBudget
        # Exercise real preparation/preflight before first navigation dispatch.
        for cap in ('response','time','storage'):
            budget=RunBudget(limits={'max_prefetch_responses':0} if cap=='response' else
                {'max_prefetch_seconds':0} if cap=='time' else {'max_prepared_chars':1})
            with self.subTest(cap=cap),runtime.qa_validation_session(self.frozen) as session, \
                 patch.object(facts,'RunBudget',return_value=budget), \
                 patch('app.services.patient_record_medication_tool.material_list',return_value={}), \
                 patch('app.services.patient_record_medication_tool.SourceQAMedications',return_value=MagicMock(
                     page=MagicMock(return_value=dict(items=[],has_more=False)))), \
                 patch('app.services.patient_record_qa_evidence.mark_returned'):
                with self.assertRaises(BudgetExceeded):
                    facts.prepare(self.conn,self.frozen,self.version,self.run,ReadingBudget(max_total_bytes=1000,max_actions=10),lambda:None)
                metric=session.metrics['preparation']
                self.assertEqual(metric['reason'],'prefetch_'+cap+'_cap')
                self.assertEqual(metric['responses'],int(cap=='storage'))
                self.assertIn('prefetch_seconds',metric)
                self.assertNotIn('甲药',json.dumps(metric,ensure_ascii=False))

    def test_missing_rows_cannot_continue_after_successful_first_page(self):
        for table in ('patient_record_qa_runs','chat_patient_record_bindings','patient_record_structures',
                      'encounter_fact_generations','patient_record_sourceqa_indexes'):
            with self.subTest(table=table),runtime.qa_validation_session(self.frozen):
                reading.live(self.conn,self.frozen)
                self.missing.add(table)
                try:
                    with self.assertRaises((ValueError,HTTPException)):reading.live(MagicMock(),self.frozen)
                finally:self.missing.clear()

    def test_replaced_file_and_failed_worker_release_scope(self):
        with runtime.qa_validation_session(self.frozen):
            reading.live(self.conn,self.frozen)
            p=Path(self.paths['normalized']['path'])
            replacement=self.root/'replacement.json';replacement.write_bytes(p.read_bytes());replacement.replace(p)
            with self.assertRaises(ValueError):reading.live(MagicMock(),self.frozen)
        with self.assertRaisesRegex(RuntimeError,'worker failed'):
            with runtime.qa_validation_session(self.frozen):raise RuntimeError('worker failed')
        self.assertIsNone(runtime.active_session())

    def test_audit_failure_does_not_replace_main_failure_and_scope_is_reset(self):
        from app.services import patient_record_sourceqa_service as service
        state=dict(question='住院期间用过甲药吗？',recent=[],upload_sequence=1,uploaded_at='t')
        async def loop(*a,**kw):raise RuntimeError('primary failure')
        with patch.object(service,'get_conn',return_value=self.conn), \
             patch.object(service,'fetch_one',return_value=dict(cancel_requested=False,state_json='{"status":"running"}')), \
             patch.object(service,'execute',side_effect=RuntimeError('audit failure')), \
             patch.object(reading,'warm_reranker'),patch.object(service,'Enhanced',return_value=MagicMock()), \
             self.assertLogs(service.__name__,level='WARNING') as logs, \
             self.assertRaisesRegex(RuntimeError,'primary failure'):
            asyncio.run(service.execute_run('s',None,'qa',(self.context,state,{}),execute_source_qa_fn=loop))
        self.assertIn('PREPARATION_AUDIT_DEFERRED',logs.output[0])
        self.assertIsNone(runtime.active_session())

    def test_elapsed_over_last_page_is_visible_even_without_a_next_prefetch(self):
        from app.services import patient_record_sourceqa_facts as facts
        from app.services.material_blocks.run_budget import RunBudget
        from app.services.document_source_reading_service import ReadingBudget
        now=[0.0];budget=RunBudget(clock=lambda:now[0])
        def page(*a,**kw):
            now[0]=46.0
            return dict(items=[],has_more=False)
        with runtime.qa_validation_session(self.frozen) as session, \
             patch.object(facts,'RunBudget',return_value=budget), \
             patch('app.services.patient_record_medication_tool.material_list',return_value={}), \
             patch('app.services.patient_record_medication_tool.SourceQAMedications',return_value=MagicMock(page=page)), \
             patch('app.services.patient_record_qa_evidence.mark_returned'):
            facts.prepare(self.conn,self.frozen,self.version,self.run,ReadingBudget(max_total_bytes=1000,max_actions=10),lambda:None)
            self.assertEqual(session.metrics['preparation']['prefetch_seconds'],46)
            self.assertTrue(session.metrics['preparation']['prefetch_time_exceeded'])
