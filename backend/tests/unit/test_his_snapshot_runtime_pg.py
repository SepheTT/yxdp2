"""Real isolated PG snapshot/run receipts, no real model/retrieval endpoints."""
from tests.support import test_env  # noqa
import copy
import json
import uuid
import asyncio
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import HTTPException,FastAPI
from fastapi.testclient import TestClient
from app.schemas.auth import CurrentUser
from app.api.deps import get_current_user
from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_reading_pg as reading,test_his_snapshot_facts_pg as fpg
from tests.unit import test_patient_record_p2m1_pg as m1
from app.services import patient_record_run_context as contexts, patient_record_qa_evidence as evidence
from app.services import patient_record_chat as chat,patient_record_sourceqa_index as index
from app.services import patient_record_sourceqa_service as sourceqa,patient_record_sourceqa_jobs as jobs
from app.services import patient_record_structure_storage as structures
from app.services import patient_record_result_contract as reports
from app.services.tool_runtime.bound_record_reader import BoundRecordReader
from app.services.tool_runtime.patient_record_tool_catalog import execute_general_tool
from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
from app.services.material_blocks.assembly import DeliverySet,Preparation,assemble
from app.services.material_blocks.registry import BLOCKS

class RuntimePG(SnapshotPGBase):
    read=reading.SnapshotReadingPGTests.read
    freeze=reading.SnapshotReadingPGTests.freeze
    confirm=reading.SnapshotReadingPGTests.confirm
    host_run=m1.PatientRecordM1PGTests.host_run
    def setUp(self):
        super().setUp()
        self.user=CurrentUser(self.owner,'member','synthetic','synthetic','standard')
    def record(self,body='甲药 1 mg\n😀',*,empty=False):
        raw=self.seed(body=body,empty=empty);result=self.read(raw);v=self.freeze(result);eid=self.confirm(v['version_id'])
        return raw,v,eid
    def bound(self,v,eid,*,source_only=False):
        run=self.source_only_run() if source_only else self.host_run(self.owner)
        with self.connection() as c:context=contexts.bind_run(c,run,eid,v['version_id'])
        if source_only:
            self.assertIsNone(context['generation_id'])
            self.assertTrue(context['structure_id'])
        return run,context
    create=fpg.HisFactsPGTests.create
    drain=fpg.HisFactsPGTests.drain
    def test_default_materials_fixed_medications_actual_originals_and_item_floor(self):
        from tests.support.his_facts import detail,CATALOG
        from app.services import patient_record_facts_storage as store,patient_record_medication_tool as med
        from app.services.material_blocks.run_budget import RunBudget
        from app.services.tool_runtime.document_delivery import DocumentDelivery
        from app.services.tool_loop_budget import ToolLoopBudget
        from app.services.structured_table_result_service import TableRowAccumulator
        from app.services.check_items_contract import declaration,COLUMNS,LABELS
        from tests.unit.test_check_items_contract import version
        from app.services.common_result_exit_service import submit_result,verify_submission
        with patch.object(store,'get_conn',self.connection),patch.object(store,'call_model',side_effect=AssertionError('model forbidden')):
            _,v,gid=self.create(detail('a'),detail('b',drug_name='乙药'));self.drain(gid)
        run,context=self.bound(v,v['encounter_id'])
        with self.connection() as c,patch.object(med,'get_conn',self.connection),patch.object(med,'catalog_from_text',return_value=CATALOG):
            dispatch=lambda n,a:execute_general_tool(c,run,n,a)
            delivery=DeliverySet(context);prep=Preparation(dispatch,RunBudget(),delivery)
            packets=assemble(prep,BLOCKS['record.medications'],{},30000)
            self.assertEqual(len(packets['items']),2);self.assertEqual(len(delivery.expected),2)
            self.assertTrue(delivery.expected_complete);self.assertEqual(len(packets['originals']),2)
            self.assertTrue(all(o['text'] and o['source']['page_no'] is None for o in packets['originals']))
            for o in packets['originals']:self.assertFalse(delivery.allows(o['source']['source_ref'],o['source']['start'],o['source']['end']))
            delivery.activate([packets])
            registry=HostReceiptRegistry(request_id=run,run_id=run,scope=SCOPE_SKILL_KB);registry.windowed_delivery=True
            sent=DocumentDelivery(registry,ToolLoopBudget(SimpleNamespace()),[])
            navrows=list(prep.rows('patient_record_medication_list',dict(detail=True)))
            sent.expected={r['entry_id']:r for r,payload in navrows};sent.expected_complete=not navrows[-1][1]['has_more']
            self.assertEqual(len(sent.expected),2);self.assertTrue(sent.expected_complete)
            reader=SimpleNamespace(registry=registry,delivery=sent,context=context,conn=c)
            original=BoundRecordReader(c,SimpleNamespace(run_id=run,user_id=self.owner,encounter_context=context),registry)
            payload=original.read(dict(record_document_id=context['directory']['items'][0]['document_id']))
            sent.returned('patient_record_read_original',payload)
            sent.input_sent([dict(role='tool',content=json.dumps(payload))])
            skill=version(1);acc=TableRowAccumulator(run_id=run,registry=registry,item_contract=declaration(skill));acc.bind_items(reader,'sv')
            rows=[]
            for key,obj in sent.expected.items():
                uid=obj['sources'][0]['unit_id'] if obj.get('sources') else obj['occurrences'][0]['sources'][0]['unit_id']
                item=next(i for i in payload['items'] if i['source']['unit_id']==uid)
                rows.append(dict(cells=dict(object_id=key,check_id='c0',conclusion_code='no_concern',conclusion='合成判定',reason='【'+LABELS['no_concern']+'】按原文检查',recommendation='复核'),basis=[dict(source_ref=item['source']['source_ref'],quote=item['text'])]))
            acc.append(dict(start_row=0,columns=COLUMNS,rows=rows))
            result=submit_result(dict(status='success',output='{}'),version=skill,original_input={},run_id=run,item_accumulator=acc)
            self.assertTrue(verify_submission(result,run_id=run,version_id='sv',original_input={},check_input=True))
            report=result['output_object'];self.assertEqual(report['completion']['expected_pairs'],2)
            self.assertEqual(len(report['items']),2)
            for item in report['items']:
                self.assertEqual(item['basis_status']['object_original'],'verified')
                self.assertEqual(item['conclusion_code'],'manual_required')
                self.assertIn('reference_original_basis_missing',item['gap_reasons'])
                self.assertIn('snapshot/details',item['basis'][0]['original_source_url'])

    def test_bound_document_default_input_prefetches_pageless_actual_originals(self):
        from tests.support.his_facts import detail,CATALOG
        from app.services import patient_record_facts_storage as store,patient_record_medication_tool as med
        from app.services.tool_runtime.bound_document_input import BoundDocumentInput
        from app.services.tool_runtime.registry import RuntimeToolSet,ToolDispatchResult
        from app.services.tool_loop_budget import ToolLoopBudget
        from tests.unit.test_patient_record_material_blocks import INPUT
        with patch.object(store,'get_conn',self.connection),patch.object(store,'call_model',side_effect=AssertionError('model forbidden')):
            _,v,gid=self.create(detail('a'),detail('b',drug_name='乙药'));self.drain(gid)
        run,context=self.bound(v,v['encounter_id'])
        with self.connection() as c,patch.object(med,'get_conn',self.connection),patch.object(med,'catalog_from_text',return_value=CATALOG):
            registry=HostReceiptRegistry(request_id=run,run_id=run,scope=SCOPE_SKILL_KB)
            bound=BoundRecordReader(c,SimpleNamespace(run_id=run,user_id=self.owner,encounter_context=context),registry)
            def dispatch(name,args):
                if name=='read_skill_kb_section':
                    return ToolDispatchResult(bound.directory(args) if args.get('operation')=='directory' else bound.read(args))
                return ToolDispatchResult(execute_general_tool(c,run,name,args))
            names=['patient_record_medication_list','read_skill_kb_section','patient_record_search']
            tools=RuntimeToolSet(schemas=[dict(type='function',function=dict(name=n,parameters=dict(type='object',properties={}))) for n in names],executors={n:(lambda a,n=n:dispatch(n,a)) for n in names})
            reader=BoundDocumentInput(conn=c,run_id=run,context=context,version=dict(input_schema=INPUT,skill_config_json={'record_reading_contract':'bound_document_v1'}),tool_set=tools,registry=registry,loop_budget=ToolLoopBudget(SimpleNamespace()),prompt='合成检查',user_input='合成')
            self.assertEqual(len(reader.delivery.expected),2);self.assertFalse(reader.delivery.ranges)
            reader.loop_budget.input_sent(reader.messages())
            self.assertEqual(reader.delivery.navigation_sent,set(reader.delivery.expected))
            sources=reader.delivery.sources();self.assertEqual(len(sources),2)
            self.assertTrue(all(s['page_no'] is None and s['locator']['kind']=='snapshot_detail' for s in sources))
            for source in sources:self.assertIsNone(reports._record_ref(c,run,dict(source_ref=source['source_ref']),model_delivery=reader.delivery)[1])

    def test_bound_section_continuations_complete_and_run_local_actual_send(self):
        raw,v,eid=self.record('前😀\n'*3500);run,context=self.bound(v,eid,source_only=True)
        with self.connection() as c:
            registry=HostReceiptRegistry(request_id=run,run_id=run,scope=SCOPE_SKILL_KB)
            reader=BoundRecordReader(c,SimpleNamespace(run_id=run,user_id=self.owner,encounter_context=context),registry)
            directory=reader.directory(dict(level='units'));self.assertFalse(directory['citation_eligible'])
            self.assertNotIn('source_ref',json.dumps(directory));self.assertEqual(reader.directory(dict(level='pages'))['items'],[])
            doc=context['directory']['items'][0]['document_id']
            payload=reader.read(dict(record_document_id=doc,max_chars=97));text='';refs=[]
            token=payload['continuation']
            other=BoundRecordReader(c,SimpleNamespace(run_id=run,user_id=self.owner,encounter_context=context))
            with self.assertRaises(ValueError):other.read(dict(continuation=token))
            while True:
                text+=''.join(i['text'] for i in payload['items']);refs += payload['items']
                if not payload['continuation']:break
                payload=reader.read(dict(continuation=payload['continuation'],max_chars=97))
            self.assertEqual(text,'前😀\n'*3500)
            s=refs[0]['source'];ref=s['source_ref']
            self.assertIsNone(registry.resolve_window(ref,start=s['start'],end=s['end'])[0])
            registry.return_window(ref);self.assertIsNone(registry.resolve_window(ref,start=s['start'],end=s['end'])[0])
            registry.send_window(ref,s['start'],refs[0]['text'])
            self.assertIsNotNone(registry.resolve_window(ref,start=s['start'],end=s['end'])[0])
            self.assertIsNone(registry.resolve_window(ref,start=s['start'],end=s['end']+1)[0])
            record,reason=reports._record_ref(c,run,dict(source_ref=ref));self.assertIsNone(reason)
            self.assertIsNone(record['page_no']);self.assertIn('snapshot/details',record['original_source_url'])
    def test_slim_unit_and_document_read_obey_budget_and_continue_without_loss(self):
        raw,v,eid=self.record('甲😀\n'*3500);run,context=self.bound(v,eid,source_only=True)
        with self.connection() as c:
            args=dict(record_document_id=context['directory']['items'][0]['document_id']);text=''
            while True:
                out=execute_general_tool(c,run,'patient_record_read_original',args)
                self.assertLessEqual(len(json.dumps(out,ensure_ascii=False)),8000)
                text+=''.join(x['text'] for x in out['items'])
                if not out['continuation']:break
                args=dict(continuation=out['continuation'])
            self.assertEqual(text,'甲😀\n'*3500)
            search=execute_general_tool(c,run,'patient_record_search',dict(keywords=['甲']))
            self.assertFalse(search['citation_eligible'])
    def test_receipt_security_live_authority_window_and_forged_locator(self):
        raw,v,eid=self.record();run,context=self.bound(v,eid,source_only=True)
        with self.connection() as c:
            qa,_,_=contexts.new_qa_context(c,run)
            uid=context['directory']['items'][0]['unit_ids'][0]
            from app.services.patient_record_runtime_source import snapshot_material
            snap,_=snapshot_material(c,v);text=snap['units'][0]['full_text']
            s=evidence.register(c,qa,'call',unit_id=uid,page_no=None,representation='full_text',start=0,end=len(text),text=text,quality='source',citation_eligible=True)
            self.assertEqual(reports._record_ref(c,run,dict(source_ref=s['source_ref']))[1],'ref_not_delivered')
            evidence.mark_returned(c,qa,'call',dict(source=s))
            self.assertIsNone(reports._record_ref(c,run,dict(source_ref=s['source_ref']))[1])
            for claim in ({'end':s['end']+1},{'locator':{**s['locator'],'detail_id':'fake'}},{'original_source_url':'https://evil'}):
                self.assertFalse(evidence.validate_citation(c,qa,dict(source_ref=s['source_ref'],**claim)))
            bad=copy.deepcopy(s);bad['original_source_url']='https://evil'
            c.execute('UPDATE patient_record_returned_sources SET payload_json=%s WHERE source_ref=%s',(json.dumps(bad),s['source_ref']))
            self.assertIsNotNone(reports._record_ref(c,run,dict(source_ref=s['source_ref']))[1])
        for key,value,sql in [('void','voided','UPDATE encounter_versions SET status=%s WHERE version_id=%s'),
                              ('inactive',False,'UPDATE users SET is_active=%s WHERE user_id=%s'),
                              ('revoked','chat_first','UPDATE users SET access_profile=%s WHERE user_id=%s')]:
            with self.connection() as c:
                c.execute(sql,(value,v['version_id'] if key=='void' else self.owner))
                with self.assertRaises(HTTPException):contexts.start_run_context(c,run)
                c.execute(sql,('active' if key=='void' else True if key=='inactive' else 'standard',v['version_id'] if key=='void' else self.owner))
    def test_corrupt_his_manifest_during_structure_lookup_is_recorded_once(self):
        _, version, _ = self.record()
        version_id, run_id = version['version_id'], version['parse_run_id']
        with self.connection() as conn:
            conn.execute("""UPDATE encounter_versions SET
                source_metadata_json=jsonb_set(source_metadata_json,'{processing_mode}','"full"')
                WHERE version_id=%s""", (version_id,))
            row = conn.execute('SELECT artifact_paths_json FROM document_parse_runs WHERE parse_run_id=%s',
                               (run_id,)).fetchone()
            paths = json.loads(row['artifact_paths_json'])
            path = Path(paths['manifest']['path'])
            manifest = json.loads(path.read_text())
            # Keep file and unit hash checks valid so the real rebuilt manifest check fails.
            path.write_text(json.dumps({**manifest, 'synthetic_mismatch': True}, ensure_ascii=False))
            manifest_hash = structures.parsing.file_hash(path)
            paths['manifest']['sha256'] = manifest_hash
            conn.execute('UPDATE document_parse_runs SET artifact_paths_json=%s WHERE parse_run_id=%s',
                         (json.dumps(paths), run_id))
            conn.execute("""UPDATE document_content_units SET source_json=
                jsonb_set(source_json::jsonb,'{locator,manifest_sha256}',to_jsonb(%s::text))::text
                WHERE parse_run_id=%s""", (manifest_hash, run_id))
            conn.execute('DELETE FROM patient_record_sourceqa_indexes WHERE version_id=%s', (version_id,))
        with self.connection() as conn:
            with self.assertRaisesRegex(ValueError, '^SNAPSHOT_MANIFEST_CORRUPT$'):
                structures.readable_row(conn, version_id, run_id)
        with patch.object(jobs, 'get_conn', self.connection):
            self.assertIn({'version_id': version_id}, jobs.pending())
            jobs.prepare_index(version_id)
            self.assertNotIn({'version_id': version_id}, jobs.pending())
        with self.connection() as conn:
            receipt = index.index_row(conn, version_id)
            self.assertEqual((receipt['status'], receipt['error_code'], receipt['chunk_count']),
                             ('failed', 'SNAPSHOT_MANIFEST_CORRUPT', 0))

    def test_hourly_prepare_keeps_completed_his_index_on_wrapped_directory_io(self):
        _, version, _ = self.record()
        version_id, run_id = version['version_id'], version['parse_run_id']
        with self.connection() as conn:
            conn.execute("""UPDATE encounter_versions SET
                source_metadata_json=jsonb_set(source_metadata_json,'{processing_mode}','"full"')
                WHERE version_id=%s""", (version_id,))
            self.assertEqual(jobs.schedule_version(conn, version_id), version_id)
            directory = structures.readable_row(conn, version_id, run_id)
            conn.execute("""UPDATE patient_record_sourceqa_indexes
                SET status='complete',chunk_count=1,updated_at=now() WHERE version_id=%s""", (version_id,))
            before = index.index_row(conn, version_id)
        real_file_hash = structures.parsing.file_hash

        def fail_directory_read(path):
            if Path(path) == Path(directory['artifact_path']):
                raise OSError('synthetic intermittent directory read')
            return real_file_hash(path)

        with patch.object(jobs, 'get_conn', self.connection):
            self.assertNotIn({'version_id': version_id}, jobs.pending())
            self.assertIn({'version_id': version_id}, jobs.pending(full=True))
            with patch.object(structures.parsing, 'file_hash', side_effect=fail_directory_read):
                with self.assertRaisesRegex(ValueError, '^STRUCTURE_ARTIFACT_MISSING_OR_CORRUPT$') as error:
                    jobs.prepare_index(version_id)
                self.assertIsInstance(error.exception.__cause__, OSError)
        with self.connection() as conn:
            self.assertEqual(index.index_row(conn, version_id), before)
            current = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',
                                   (version_id,)).fetchone()
            context, _ = index.index_context(conn, current)
            self.assertEqual(index.require_index(conn, context), before)

    def test_index_full_only_no_outbound_for_readable_partial_write_no_ready_pointer(self):
        raw,v,eid=self.record()
        with self.connection() as c,patch.object(index,'authorize_retrieval_transmission',side_effect=AssertionError('outbound')):
            c.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{processing_mode}','\"readable_only\"') WHERE version_id=%s",(v['version_id'],))
            self.assertIsNone(jobs.schedule_version(c,v['version_id']))
            with self.assertRaisesRegex(ValueError,'REQUIRES_FULL'):index.build_index(c,v['version_id'],self.user)
            c.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{processing_mode}','\"full\"') WHERE version_id=%s",(v['version_id'],))
        with self.connection() as c,patch.object(index,'authorize_retrieval_transmission'),patch('app.retrieval.pg_fts.upsert_retrieval_chunks',side_effect=lambda chunks,**k:len(chunks)),patch('app.retrieval.vector_qdrant.upsert_semantic_chunks',return_value=0):
            with self.assertRaisesRegex(ValueError,'VECTOR_INCOMPLETE'):index.build_index(c,v['version_id'],self.user)
            self.assertIsNone(index.index_row(c,v['version_id']))
        with self.connection() as c,patch.object(index,'authorize_retrieval_transmission'),patch('app.retrieval.pg_fts.upsert_retrieval_chunks',side_effect=lambda chunks,**k:len(chunks)),patch('app.retrieval.vector_qdrant.upsert_semantic_chunks',side_effect=lambda chunks,**k:len(chunks)):
            output=index.build_index(c,v['version_id'],self.user)
            self.assertTrue(output['projection_id'].startswith('pr-sourceqa-his-v1:'))
            v=dict(c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone())
            frozen,run=index.index_context(c,v);self.assertEqual(index.require_index(c,frozen)['chunk_count'],output['chunks'])
            hits=index.page_units(c,frozen,v,run,None);self.assertEqual(index.hydrate(c,frozen,v,run,hits),hits)
            bad=copy.deepcopy(hits);bad[0]['locators'][0]['detail_id']='fake'
            with self.assertRaises(ValueError):index.hydrate(c,frozen,v,run,bad)
    def test_sourceqa_publication_to_pg_and_new_read_keeps_old_chat_and_report(self):
        raw,v,eid=self.record();run,context=self.bound(v,eid,source_only=True)
        with self.connection() as c:
            qa,_,_=contexts.new_qa_context(c,run)
            units=index.page_units(c,context,v,dict(parse_run_id=v['parse_run_id']),None)
            result=sourceqa.public_result(c,qa,dict(body='甲药记录 [S1]',completeness='answered'),{'S1':units[0]})
            source=result['citations'][0]
            self.assertEqual(reports._record_ref(c,run,dict(source_ref=source['source_ref']))[1],'ref_not_delivered')
            evidence.mark_returned(c,qa,qa['qa_run_id'],result)
            self.assertIsNone(reports._record_ref(c,run,dict(source_ref=source['source_ref']))[1])
            c.execute("UPDATE mda_medcase_data SET data_content='新版' WHERE mcid=%s",(raw,))
        newer=self.read(raw);self.freeze(newer)
        self.assertNotEqual(v['version_id'],newer['version_id'])
        with self.connection() as c:
            self.assertEqual(contexts.start_run_context(c,run)[0],context)
            old,_=reports._record_ref(c,run,dict(source_ref=source['source_ref']))
            self.assertEqual(old['excerpt'],'甲药 1 mg\n😀')
    def test_empty_and_foreign_snapshot_binding_refuse_before_read(self):
        raw,v,eid=self.record(empty=True)
        with self.connection() as c:
            with self.assertRaises(HTTPException):contexts.authorized_version(c,eid,v['version_id'],self.user)
        raw,v,eid=self.record()
        other=CurrentUser(self.other,'member','synthetic','synthetic','standard')
        with self.connection() as c:
            with self.assertRaises(HTTPException):contexts.authorized_version(c,eid,v['version_id'],other)
            c.execute("UPDATE encounter_versions SET file_sha256=%s WHERE version_id=%s",('b'*64,v['version_id']))
            with self.assertRaises(HTTPException):contexts.authorized_version(c,eid,v['version_id'],self.user)
