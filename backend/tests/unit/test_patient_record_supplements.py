"""L6 API + isolated PG contracts; prepared pages and deterministic tables only."""
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import hashlib
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from app.api.deps import get_db, get_current_user
from app.schemas.auth import CurrentUser
from app.schemas.skill_runs import SkillRunCreateRequest, SupplementaryFileInput
from app.services import general_task_service as tasks, skill_run_service as streams
from app.services import patient_record_result_contract as gate, patient_record_run_context as contexts
from app.services.material_blocks import supplements as sup
from app.services.material_blocks.assembly import DeliverySet
from app.services.material_blocks.runtime import run_record_agent
from app.services.tool_runtime.registry import RuntimeToolSet
from tests.unit import test_skill_run_encounter_contract as s2


class SupplementInputTests(unittest.TestCase):
    def test_strict_roles_confirmation_and_count(self):
        invalid = [dict(file_id='f'), dict(file_id='f',role='sample'),dict(file_id='f',role='patient_data'),
                   dict(file_id='f',role='patient_data',association_confirmed='true'),
                   dict(file_id='f',role='patient_data',association_confirmed=False),
                   dict(file_id='f',role='reference',association_confirmed=True),
                   dict(file_id='f',role='reference',user_id='admin')]
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ValueError): SupplementaryFileInput.model_validate(item)
        with self.assertRaises(ValueError):
            SkillRunCreateRequest(skill_id='s',supplementary_files=[dict(file_id=str(n),role='reference') for n in range(4)])

    def test_optional_encounter_cannot_use_legacy_main_file_and_ordinary_input_is_unchanged(self):
        from app.services.patient_record_skill_input import parse_input
        optional={'input_schema':{'fields':[dict(key='record',type='encounter',required=False)]}}
        with self.assertRaisesRegex(ValueError,'MIXED_INPUT'):
            parse_input(None,optional,{},user_id='actor',input_files=['record.pdf'])
        with self.assertRaisesRegex(ValueError,'SUPPLEMENT_ENCOUNTER_REQUIRED'):
            parse_input(None,{},dict(focus='text'),user_id='actor',supplementary_files=[dict(file_id='f',role='reference')])
        self.assertEqual(parse_input(None,{},dict(focus='text'),user_id='actor',input_files=['f']),({'focus':'text'},None))

    def test_schema_preserves_top_level_raw_shape_in_studio(self):
        from app.api.v1.skill_test import SavedVersionPreviewRequest
        raw=[dict(file_id='f',role='patient_data',association_confirmed=True)]
        run=SkillRunCreateRequest(skill_id='s',general_input={'record':{'encounter_id':'e','version_id':'v'}},supplementary_files=raw)
        preview=SavedVersionPreviewRequest(inputs=run.general_input,supplementary_files=raw)
        self.assertEqual(run.model_dump()['supplementary_files'],preview.model_dump()['supplementary_files'])


class SupplementPG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    client = s2.EncounterInputPGContracts.client
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    raw = s2.EncounterInputPGContracts.raw

    def setUp(self):
        s2.EncounterInputPGContracts.setUp(self)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)

    def file(self, text='项目,结果\n体重,60 kg\n药品,阿司匹林\n', *, owner=None, suffix='.csv'):
        from app.core.storage import get_storage
        fid=uuid.uuid4().hex;key='l6-tests/'+fid+suffix
        get_storage().save(key,text.encode() if isinstance(text,str) else text)
        path=get_storage().local_path(key)
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        with self.connection() as conn:
            conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,file_size_bytes,
                uploaded_by,owner_user_id,visibility_scope,source_channel,lifecycle_status,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'user','legacy','active','fixture')''',
                (fid,'资料'+suffix,str(path),key,sha,path.stat().st_size,owner or self.owner,owner or self.owner))
        return fid,path

    def launch(self, conn, stream, files, *, user=None, case_id=None, main_files=None, version=None, raw=None):
        user=user or self.owner;version=version or self.version;raw=self.raw() if raw is None else raw
        if stream:
            async def start():
                return await streams.stream_skill_run(conn,self.skill,version,user_id=user,is_admin=False,
                    inputs=raw,input_files=main_files,supplementary_files=files,case_id=case_id,
                    run_purpose='studio_eval')
            run,generator=asyncio.run(start())
            asyncio.run(generator.aclose())
            return run
        return tasks.create_general_task(conn,dict(skill_id=self.sid,general_input=raw,supplementary_files=files,
            input_files=main_files or [],case_id=case_id),user_id=user,is_admin=False)['run_id']

    def activate(self, conn, run):
        context,_,_=contexts.start_run_context(conn,run)
        delivery=DeliverySet(context);packets=sup.prepare(conn,run);delivery.activate(packets)
        return context,delivery,packets

    def draft(self, context, delivery, dimension='medication'):
        patient=next(r for r in delivery.supplement_receipts.values() if r['role']=='patient_data')
        return dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},
            facts=[dict(fact_id='s1',dimension=dimension,record_refs=[dict(source_ref=patient['source_ref'])])],
            issues=[],ledger=[],gaps=[])

    def test_both_starts_freeze_same_inputs_and_legacy_rejections(self):
        fid,_=self.file();raw=[dict(file_id=fid,role='patient_data',association_confirmed=True)]
        frozen=[]
        for stream in (False,True):
            with self.connection() as conn:
                run=self.launch(conn,stream,raw)
                row=conn.execute('SELECT inputs_json,input_files_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()
                frozen.append(json.loads(row['inputs_json'])['supplementary_files'])
                self.assertEqual(json.loads(row['input_files_json']),[fid])
                for kwargs in (dict(raw={}),dict(case_id='case'),dict(main_files=[fid])):
                    with self.assertRaises((ValueError,HTTPException)): self.launch(conn,stream,raw,**kwargs)
            with self.connection() as conn:
                before=conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
                bindings=conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n']
                bind=contexts.bind_run
                def fail_after_binding(*args,**kwargs):
                    bind(*args,**kwargs)
                    raise RuntimeError('supplement-binding-failure')
                with patch.object(contexts,'bind_run',side_effect=fail_after_binding),self.assertRaises(RuntimeError):
                    self.launch(conn,stream,raw)
                conn.commit()
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'],before)
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n'],bindings)
        self.assertEqual(frozen[0],frozen[1]);self.assertEqual(frozen[0][0]['location']['sheets'][0]['rows'],3)
        self.assertNotIn('supplementary_files',self.raw())

    def test_invalid_association_multi_patient_lifecycle_acl_hash(self):
        fid,path=self.file('患者姓名,项目\n张甲,体重\n李乙,体重\n')
        for stream in (False,True):
            for item in (dict(file_id=fid,role='patient_data'),dict(file_id=fid,role='patient_data',association_confirmed=True)):
                with self.connection() as conn,self.assertRaisesRegex(ValueError,'(CONFIRMATION|MULTI_PATIENT)'):
                    self.launch(conn,stream,[item])
        private,_=self.file(owner=self.other)
        with self.connection() as conn,self.assertRaises(HTTPException):
            self.launch(conn,False,[dict(file_id=private,role='reference')])
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s",(fid,))
            with self.assertRaisesRegex(ValueError,'EXPIRED'): self.launch(conn,False,[dict(file_id=fid,role='reference')])
            conn.execute("UPDATE files SET lifecycle_status='active' WHERE file_id=%s",(fid,))
        path.write_text('changed')
        with self.connection() as conn,self.assertRaisesRegex(ValueError,'HASH_CHANGED'):
            self.launch(conn,True,[dict(file_id=fid,role='reference')])

    def test_hash_drift_after_freeze_and_expired_source(self):
        fid,path=self.file()
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='reference')])
            frozen=sup.frozen_inputs(conn,run)[0]
            path.write_text('new data')
            conn.execute('UPDATE files SET file_sha256=%s WHERE file_id=%s',(hashlib.sha256(path.read_bytes()).hexdigest(),fid))
            with self.assertRaisesRegex(ValueError,'HASH_CHANGED'): sup.read_page(conn,run,frozen)

    def test_roles_cross_run_range_and_attachment_medications_outside_ledger(self):
        patient,_=self.file('药品\n阿司匹林\n');reference,_=self.file('说明\n指南依据\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=patient,role='patient_data',association_confirmed=True),dict(file_id=reference,role='reference')])
            context,delivery,_=self.activate(conn,run);draft=self.draft(context,delivery)
            result=gate.validate_report(conn,run,draft,model_delivery=delivery)
            self.assertEqual(result['status'],'success',result)
            self.assertEqual(result['output_object']['facts'][0]['source_type'],'supplemental_patient_data')
            self.assertEqual(result['output_object']['ledger'],[]);self.assertEqual(delivery.expected,{})
            self.assertEqual(delivery.medications,[]);self.assertIn('主清单完整性承诺',result['output'])
            ref=next(r for r in delivery.supplement_receipts.values() if r['role']=='reference')
            swapped=copy.deepcopy(draft);swapped['facts'][0]['record_refs']=[dict(source_ref=ref['source_ref'])]
            self.assertEqual(gate.validate_report(conn,run,swapped,model_delivery=delivery)['status'],'failed')
            patient_ref=draft['facts'][0]['record_refs'][0]['source_ref']
            for source in (patient_ref,ref['source_ref']):
                issue=dict(problem='{fact:s1}',trigger='{fact:s1}',reasoning='{basis:'+source+'}',recommendation='请核对',fact_ids=['s1'],basis_refs=[dict(source_ref=source)])
                trial={**draft,'issues':[issue]}
                self.assertEqual(gate.validate_report(conn,run,trial,model_delivery=delivery)['status'],'failed' if source==patient_ref else 'success')
            trial=copy.deepcopy(draft);trial['facts'][0]['record_refs'][0]['subrange']=dict(start=0,end=9999)
            self.assertEqual(gate.validate_report(conn,run,trial,model_delivery=delivery)['status'],'failed')
            other=self.launch(conn,False,[dict(file_id=patient,role='patient_data',association_confirmed=True)])
            self.assertEqual(sup.resolve_ref(conn,other,dict(source_ref=patient_ref),'patient_data',delivery)[1],'supplement_cross_run')
            undelivered=DeliverySet(context)
            self.assertEqual(gate.validate_report(conn,run,draft,model_delivery=undelivered)['status'],'failed')

    def test_conflicts_remain_side_by_side(self):
        fid,_=self.file('体重\n60 kg\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,delivery,_=self.activate(conn,run)
            from app.services import patient_record_qa_evidence as evidence
            ctx,_,_=contexts.new_qa_context(conn,run)
            source=evidence.register(conn,ctx,'read',unit_id='u',page_no=1,representation='full_text',start=0,end=5,text='70 kg',quality='fixture',citation_eligible=True)
            evidence.mark_returned(conn,ctx,'read',{'source':source});delivery.ranges[source['source_ref']]=[(0,5)]
            attached=next(r for r in delivery.supplement_receipts.values() if r['excerpt']=='60 kg')
            draft=dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},facts=[
                dict(fact_id='main',dimension='other',raw_fields=dict(weight='70 kg'),record_refs=[dict(source_ref=source['source_ref'])]),
                dict(fact_id='extra',dimension='other',raw_fields=dict(weight='60 kg'),record_refs=[dict(source_ref=attached['source_ref'])])],issues=[],ledger=[],gaps=[])
            result=gate.validate_report(conn,run,draft,model_delivery=delivery)
            self.assertEqual(result['status'],'success',result)
            self.assertEqual([f['raw_fields']['weight'] for f in result['output_object']['facts']],['70 kg','60 kg'])
            conflict=result['output_object']['supplement_conflicts'][0]
            self.assertEqual((conflict['record_value'],conflict['supplement_value']),('70 kg','60 kg'))
            self.assertIn('冲突待人工核对',result['output'])

    def test_pdf_pages_and_unparsed_gap_and_row_cell_paging(self):
        # Prepare a separate supplement; the main record's directory and facts stay current.
        import fitz
        with fitz.open() as document:
            document.new_page().insert_text((72,72),'weight: 60 kg')
            uploaded=self.upload(payload=document.tobytes())
        self.assertEqual(uploaded.status_code,200)
        supplement_version=uploaded.json()['data']['version_id']
        with self.connection() as conn:
            fid=conn.execute('SELECT file_id FROM encounter_versions WHERE version_id=%s',(supplement_version,)).fetchone()['file_id']
            page=conn.execute('SELECT p.* FROM document_parse_pages p JOIN encounter_versions v ON v.parse_run_id=p.parse_run_id WHERE v.version_id=%s AND p.page_no=1',(supplement_version,)).fetchone()
            path=Path(self.tmp.name)/'supplement-page.json'
            path.write_text(json.dumps(dict(page_no=1,blocks=[dict(text='体重60 kg',quality='fixture')],quality_grade='fixture')))
            conn.execute("UPDATE document_parse_pages SET status='success',artifact_path=%s,artifact_sha256=%s WHERE parse_run_id=%s AND page_no=1",(str(path),sup.file_hash(path),page['parse_run_id']))
            conn.execute("UPDATE document_parse_runs SET parse_status='success' WHERE parse_run_id=%s",(page['parse_run_id'],))
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,_,_=contexts.start_run_context(conn,run)
            self.assertTrue(context['generation_id'])
            self.assertTrue(context['structure_id'])
            frozen=sup.frozen_inputs(conn,run)[0];packet=sup.read_page(conn,run,frozen)
            self.assertTrue(packet['items']);self.assertEqual(packet['items'][0]['source']['location']['page_no'],1)
            self.assertEqual(packet['items'][0]['text'],'体重60 kg')
            self.assertNotIn('upload_document_id',packet['items'][0]['source'])
        table,_=self.file('项目,结果\n体重,60 kg\n肌酐,100 umol/L\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=table,role='reference')]);frozen=sup.frozen_inputs(conn,run)[0]
            packet=sup.read_page(conn,run,frozen,max_chars=1600)
            self.assertTrue(packet['has_more']);self.assertIsInstance(packet['next_cursor'],int)
            next_page=sup.read_page(conn,run,frozen,cursor=packet['next_cursor'])
            refs=[i['source']['location'] for i in next_page['items']]
            self.assertTrue(any(r['row']==2 and r['cell']=='B2' and r['sheet']=='CSV' for r in refs))
        pdf,_=self.file('unparsed fixture',suffix='.pdf')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=pdf,role='reference')]);packets=sup.prepare(conn,run)
            self.assertEqual(packets[0]['items'],[]);self.assertEqual(packets[0]['gaps'][0]['code'],'supplement_parse_not_ready')

    def test_private_area_hidden_and_admin_private_report_reviewer_denied(self):
        fid,_=self.file(owner=self.other)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.other,))
            run=self.launch(conn,True,[dict(file_id=fid,role='patient_data',association_confirmed=True)],user=self.other)
            context,delivery,packets=self.activate(conn,run)
            result=gate.validate_report(conn,run,self.draft(context,delivery),model_delivery=delivery)
            area=sup.private_area(delivery,conn,run)
            trace={'patient_record_report':result['audit'],sup.PRIVATE_KEY:area,'steps':[result['audit']]}
            from app.services.trace_view_service import build_general_run_trace_payload,parse_general_run_trace_view
            unified=build_general_run_trace_payload(runtime_mode='deep_agent',agent_trace=trace)
            self.assertIn(sup.PRIVATE_KEY,unified)
            visible=parse_general_run_trace_view(dict(trace_json=json.dumps(unified)))[0]
            self.assertNotIn(sup.PRIVATE_KEY,visible);self.assertNotIn('facts',visible['patient_record_report'])
            result.update(trace=trace,artifacts=[])
            conn.commit()
            with patch.object(streams,'get_conn',self.connection): streams._update_run_success(run,result,runtime_mode='deep_agent')
            stored=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run,)).fetchone()
            self.assertIn(sup.PRIVATE_KEY,json.loads(stored['trace_json']))
            self.assertNotIn(sup.PRIVATE_KEY,json.loads(stored['agent_trace_json']))
            from app.services.patient_record_run_access import bound_run_read_access
            self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED',bound_run_read_access(conn,run,self.owner)[1])
            self.assertIsNone(bound_run_read_access(conn,run,self.other)[1])
            conn.execute("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s",(run,))
            conn.commit()
            from app.services.skill_run_router_service import get_skill_run_detail,SkillRunRouteError
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'),self.assertRaises(SkillRunRouteError) as denied:
                get_skill_run_detail(conn,run,user_id=self.owner,role='member',department=None,is_department_head=False)
            self.assertEqual(denied.exception.status_code,403)
            self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED',str(denied.exception.detail))

            ref=next(iter(delivery.supplement_receipts))
            with self.assertRaises(HTTPException): sup.source_for_viewer(conn,run,ref,self.owner)
            source,_=sup.source_for_viewer(conn,run,ref,self.other)
            self.assertEqual(source['file_id'],fid)
            from app.services.general_run_event_service import append_general_run_event,list_general_run_events
            append_general_run_event(conn,run,event_type='fixture',status='running',payload={sup.PRIVATE_KEY:area,'count':1})
            self.assertNotIn(sup.PRIVATE_KEY,list_general_run_events(conn,run)[-1]['payload'])

    def test_runtime_uses_delivery_set_and_8000_combined_cap(self):
        fid,_=self.file('药品,剂量\n阿司匹林,100 mg\n')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,_,_=contexts.start_run_context(conn,run)
            packets=sup.prepare(conn,run);self.assertLessEqual(len(json.dumps(packets,ensure_ascii=False,separators=(',',':'))),8000)
            selected=next(i for i in packets[0]['items'] if i['text']=='阿司匹林')
            draft=dict(encounter_ref={k:context[k] for k in ('encounter_id','version_id')},facts=[dict(fact_id='f1',dimension='medication',record_refs=[dict(source_ref=selected['source_ref'])])],issues=[],ledger=[],gaps=[])
            observed=[]
            def model(messages,*args,**kwargs):
                observed.append(messages);return {'content':json.dumps(draft)}
            result,_=run_record_agent(conn=conn,run_id=run,context=context,version_meta=self.version,prompt='只核对来源',user_input='检查',tool_set=RuntimeToolSet(schemas=[],executors={}),registry=None,call_model=model,llm_kwargs={},source_context={})
            self.assertEqual(result['status'],'success',result)
            self.assertIn('supplementation.patient_data',json.dumps(observed,ensure_ascii=False))
            self.assertIn(sup.PRIVATE_KEY,result)
            self.assertEqual(result['output_object']['ledger'],[])

    def test_queue_never_mounts_supplements_as_generic_input_files(self):
        fid,_=self.file()
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
        result=dict(status='success',output='fixture',trace={'steps':[]},artifacts=[],warnings=[])
        with patch.object(tasks,'get_conn',self.connection),patch.object(tasks,'_resolve_runtime_files') as mount,patch.object(tasks,'_execute_deep_agent',return_value=result) as agent:
            tasks._run_task(run,dict(input_text='检查'),self.version)
        mount.assert_not_called()
        self.assertEqual(agent.call_args.kwargs['runtime_files'],[])
        with self.connection() as conn:
            self.assertEqual(json.loads(conn.execute('SELECT input_files_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()['input_files_json']),[fid])

    def test_studio_preview_api_freezes_same_role_objects_as_queue(self):
        from dataclasses import replace
        from app.api.v1 import skill_test
        from app.core.config import get_settings
        fid,_=self.file();raw=[dict(file_id=fid,role='patient_data',association_confirmed=True)]
        created=[]
        real_stream = streams.stream_skill_run
        async def preview(*args,**kwargs):
            run,generator=await real_stream(*args,**kwargs)
            await generator.aclose();created.append(run)
            async def empty():
                if False: yield ''
            return run,empty()
        app=FastAPI();app.include_router(skill_test.router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.owner,'member','fixture','fixture','standard')
        def db():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=db
        with patch.object(skill_test,'get_settings',return_value=replace(get_settings(),feature_skill_studio=True)),patch.object(streams,'stream_skill_run',side_effect=preview):
            response=TestClient(app).post(f'/api/v1/skill-editor/{self.sid}/versions/{self.svid}/preview-stream',json=dict(inputs=self.raw(),supplementary_files=raw))
        self.assertEqual(response.status_code,200,response.text)
        with self.connection() as conn:
            run=self.launch(conn,False,raw)
            records=[json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['inputs_json'])['supplementary_files'] for rid in [run,created[0]]]
            self.assertEqual(records[0],records[1])

    def test_xlsx_locations_and_three_large_files_share_8000(self):
        import io, openpyxl
        book=openpyxl.Workbook();sheet=book.active;sheet.title='检验单'
        sheet.append(['项目','结果']);sheet.append(['体重','60 kg'])
        blob=io.BytesIO();book.save(blob);book.close()
        fid,_=self.file(blob.getvalue(),suffix='.xlsx')
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            packet=sup.prepare(conn,run)[0]
            cell=next(i for i in packet['items'] if i['text']=='60 kg')['source']['location']
            self.assertEqual((cell['sheet'],cell['row'],cell['cell']),('检验单',2,'B2'))
        files=[self.file('项目,结果\n'+('体重,60 kg\n'*100))[0] for _ in range(3)]
        with self.connection() as conn:
            run=self.launch(conn,False,[dict(file_id=f,role='reference') for f in files])
            packets=sup.prepare(conn,run)
            from app.services.patient_record_output_budget import size
            self.assertLessEqual(size(packets),8000)
            self.assertTrue(any(p['has_more'] for p in packets))

    def test_api_schema_source_download_and_preview_acl(self):
        from app.api.v1 import skill_runs,skill_test
        from app.api.v1.skill_test import _project_saved_version_preview
        fid,_=self.file()
        with self.connection() as conn:
            run=self.launch(conn,True,[dict(file_id=fid,role='patient_data',association_confirmed=True)])
            context,delivery,_=self.activate(conn,run)
            result=gate.validate_report(conn,run,self.draft(context,delivery),model_delivery=delivery)
            conn.execute('UPDATE general_runs SET trace_json=%s,output_object_json=%s WHERE run_id=%s',
                (json.dumps({sup.PRIVATE_KEY:sup.private_area(delivery,conn,run)}),json.dumps(result['output_object']),run))
            conn.commit()
        app=FastAPI();app.include_router(skill_runs.router,prefix='/api/v1');app.include_router(skill_test.router,prefix='/api/v1')
        user=CurrentUser(self.owner,'member','fixture','fixture','standard')
        app.dependency_overrides[get_current_user]=lambda:user
        def db():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=db
        client=TestClient(app)
        invalid=client.post('/api/v1/skill-runs',json=dict(skill_id=self.sid,supplementary_files=[dict(file_id=fid)]))
        self.assertEqual(invalid.status_code,422)
        ref=next(iter(delivery.supplement_receipts))
        endpoint=f'/api/v1/skill-runs/{run}/supplement-sources/{ref}'
        self.assertEqual(client.get(endpoint).status_code,200)
        self.assertEqual(client.get(endpoint+'/download').status_code,200)
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s',(self.other,fid))
            with self.assertRaises(HTTPException) as error:
                _project_saved_version_preview(conn,run,user_id=self.owner,is_admin=False)
            self.assertEqual(error.exception.status_code,403)
        self.assertEqual(client.get(endpoint).status_code,403)
        self.assertEqual(client.get(endpoint+'/download').status_code,403)
