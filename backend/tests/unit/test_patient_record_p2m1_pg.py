"""M1 integration contract on the dedicated test DB. No OCR/model execution."""
from tests.support import test_env  # noqa: F401
import json
import uuid
from contextlib import contextmanager
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user
from app.schemas.auth import CurrentUser
from tests.unit import test_patient_record_api as fixture


class PatientRecordM1PGTests(fixture.PatientRecordApiTests):
    def host_run(self, user_id, role='member'):
        run_id=str(uuid.uuid4());skill_id=str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute('''INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES(%s,%s,'test-only',%s,'fixture','fixture') ON CONFLICT(user_id) DO UPDATE SET role=EXCLUDED.role''',
                (user_id,user_id,role))
            conn.execute('''INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,created_at,updated_at)
                VALUES(%s,'fixture',%s,'general','general','fixture','fixture')''',(skill_id,skill_id))
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,user_id,input_text,created_at)
                VALUES(%s,%s,%s,'fixture','fixture')''',(run_id,skill_id,user_id))
        return run_id

    def test_general_run_owner_other_admin_and_receipt_scope(self):
        from fastapi import HTTPException
        from app.services import patient_record_run_context as contexts, patient_record_qa_evidence as evidence
        from app.services.tool_runtime.patient_record_tool_catalog import execute_general_tool
        eid,version=self.readable(for_run=True)
        for uid,role,allowed in [(self.owner,'member',True),(self.other,'member',False),(self.other,'admin',True)]:
            run_id=self.host_run(uid,role)
            with self.connection() as conn:
                if not allowed:
                    with self.assertRaises(HTTPException):contexts.bind_run(conn,run_id,eid,version)
                    continue
                contexts.bind_run(conn,run_id,eid,version)
                result=execute_general_tool(conn,run_id,'patient_record_overview',{})
                self.assertEqual(result['general_run_id'],run_id)
                ctx,_,_=contexts.start_run_context(conn,run_id,result['qa_run_id'])
                source=evidence.register(conn,ctx,'call',unit_id='u',page_no=1,representation='full_text',
                    start=0,end=2,text='事实',quality='fixture',citation_eligible=True)
                evidence.mark_returned(conn,ctx,'call',{'source':source})
                self.assertTrue(evidence.validate_citation(conn,ctx,source))
                foreign,_,_=contexts.new_qa_context(conn,run_id)
                self.assertFalse(evidence.validate_citation(conn,foreign,source))
                with self.assertRaises(HTTPException):contexts.receipt_context(conn,'foreign-run',source['source_ref'])
                if role=='admin':
                    conn.execute("UPDATE users SET role='member' WHERE user_id=%s",(uid,))
                    with self.assertRaises(HTTPException):contexts.start_run_context(conn,run_id)

    def test_deep_agent_shared_executor_reloads_actor_after_catalog_build(self):
        from fastapi import HTTPException
        from app.services import patient_record_run_context as contexts
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        from app.services.tool_runtime import patient_record_tool_catalog as catalog
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
        eid,version=self.readable(for_run=True);run_id=self.host_run(self.other,'admin')
        with self.connection() as conn:context=contexts.bind_run(conn,run_id,eid,version)
        run_ctx=RunToolContext(run_id=run_id,user_id=self.other,is_admin=True,encounter_context=context)
        meta={'runtime_adapter':'deep_agent','execution_protocol':'tool_runtime_v1',
              'tool_runtime_tools_json':{'schema_version':'tool_runtime_tools_v1','enabled_tools':['patient_record_overview']}}
        @contextmanager
        def connection():
            with self.connection() as conn:yield conn
        with self.connection() as host,patch.object(catalog,'get_conn',connection):
            dispatch=SandboxDispatchContext(session=object(),warnings=[],trace_steps=[],emit=lambda *a,**kw:None,
                strategy={},version_meta=meta,host_conn=host)
            toolset=_build_tool_runtime_tool_set(run_ctx=run_ctx,dispatch_ctx=dispatch)
            self.assertTrue(toolset.dispatch('patient_record_overview',{}).payload['ok'])
            with self.connection() as conn:conn.execute("UPDATE users SET role='member' WHERE user_id=%s",(self.other,))
            with self.assertRaises(HTTPException):toolset.dispatch('patient_record_overview',{})

    def test_old_chat_rows_migrate_and_repeat_schema_guard_sends_no_ddl(self):
        from sqlalchemy import event, text
        from app.core import database_pg as db
        import psycopg
        eid,version=self.readable(for_run=True);client=self.chat_client();session=self.new_session(client)
        base=f'/api/v1/chat/sessions/{session}'
        self.assertEqual(client.put(base+'/patient-record',json={'encounter_id':eid,'version_id':version}).status_code,200)
        self.assertEqual(client.post(base+'/messages',json={'content':'概况','client_message_id':'fixture',
            'patient_record_operation':{'tool':'patient_record_overview','binding_revision':1}}).status_code,200)
        with self.connection() as conn:
            # This class shares a disposable schema; remove S1-only fixtures
            # before reconstructing the pre-S1 chat-only table definition.
            conn.execute('DELETE FROM patient_record_qa_runs WHERE binding_id IS NULL')
            conn.execute('ALTER TABLE patient_record_qa_runs DROP COLUMN general_run_id CASCADE')
            conn.execute('ALTER TABLE patient_record_qa_runs ALTER COLUMN binding_id SET NOT NULL')
        with self.engine.begin() as conn:db._ensure_patient_record_run_schema(conn)
        with self.connection() as conn:
            old=conn.execute('SELECT * FROM patient_record_qa_runs WHERE binding_id IS NOT NULL').fetchall()
            self.assertTrue(old);self.assertTrue(all(r['general_run_id'] is None for r in old))
            with conn.transaction():
                with self.assertRaises(psycopg.errors.CheckViolation):
                    with conn.transaction():conn.execute("INSERT INTO patient_record_qa_runs(qa_run_id,context_json,created_at) VALUES('neither','{}','fixture')")
        run_id=self.host_run(self.owner)
        from app.services import patient_record_run_context as contexts
        with self.connection() as conn:
            contexts.bind_run(conn,run_id,eid,version)
            contexts.new_qa_context(conn,run_id)  # XOR general-only accepts.
            with self.assertRaises(psycopg.errors.CheckViolation):
                with conn.transaction():
                    conn.execute('''INSERT INTO patient_record_qa_runs(qa_run_id,binding_id,general_run_id,context_json,created_at)
                        VALUES('both',%s,%s,'{}','fixture')''',(old[0]['binding_id'],run_id))
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with conn.transaction():
                    conn.execute("INSERT INTO patient_record_qa_runs(qa_run_id,general_run_id,context_json,created_at) VALUES('bad-fk','unknown','{}','fixture')")
        statements=[]
        def record(c,cursor,sql,params,context,many):statements.append(sql.strip())
        event.listen(self.engine,'before_cursor_execute',record)
        try:
            with self.connection() as held:
                held.execute('SELECT * FROM patient_record_qa_runs LIMIT 1')  # active AccessShareLock
                with self.engine.begin() as conn:db._ensure_patient_record_run_schema(conn)
        finally:event.remove(self.engine,'before_cursor_execute',record)
        self.assertFalse(any(sql.upper().startswith('ALTER TABLE') for sql in statements))
        with self.engine.connect() as conn:
            self.assertTrue(conn.execute(text("SELECT 1 FROM pg_indexes WHERE schemaname=current_schema() AND indexname='idx_encounter_run_bindings_version'")).scalar())

    def setUp(self):
        super().setUp()
        from app.api.v1 import chat
        self.chat=chat
        @contextmanager
        def connect():
            with self.connection() as conn:yield conn
        p=patch.object(chat,'get_conn',connect);p.start();self.addCleanup(p.stop)
        p=patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',side_effect=AssertionError('pi prohibited'));p.start();self.addCleanup(p.stop)

    def chat_client(self,user=None,role='member',profile='standard'):
        app=FastAPI();app.include_router(self.chat.router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(user or self.owner,role,'test','test',profile)
        return TestClient(app,raise_server_exceptions=False)

    def readable(self, *, for_run=False):
        from pathlib import Path
        import tempfile
        from app.services import patient_record_processing as parsing
        # Reuse only the upload-created parse identity. No parser or worker runs.
        version=self.upload().json()['data']['version_id'];eid=self.encounter([version])
        with self.connection() as conn:
            row=conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(version,)).fetchone()
            run=row['parse_run_id']
            self.assertIsNotNone(run)
            import shutil
            workdir=Path(tempfile.mkdtemp(prefix='prp-m1-'))
            self.addCleanup(shutil.rmtree,workdir,True)
            artifact=workdir/'page.json'
            artifact.write_text(json.dumps({'page_no':1,'selected_source':'text_layer'}))
            conn.execute("UPDATE document_parse_pages SET status='success',artifact_path=%s,artifact_sha256=%s WHERE parse_run_id=%s AND page_no=1",
                         (str(artifact),parsing.file_hash(artifact),run))
            conn.execute("UPDATE document_parse_runs SET parse_status='success' WHERE parse_run_id=%s",(run,))
            if for_run:
                from app.services import patient_record_structure_storage as structures
                from app.services import patient_record_structure as structure, patient_record_facts as facts
                sid, gid = uuid.uuid4().hex, uuid.uuid4().hex
                _, digest, _ = structures.manifest(conn, run)
                payload = dict(version_id=version, parse_run_id=run, input_hash=digest,
                               units=[], roles={}, failed_pages=[], raw_units=0)
                structure_path, sha = parsing._artifact(artifact.parent, payload)
                state = dict(jobs=[], cursor=0, ruleset=structure.RULESET, nodes=[])
                result = dict(items=[])
                conn.execute("""INSERT INTO patient_record_structures
                    (structure_id,version_id,parse_run_id,input_hash,status,state_json,result_json,artifact_path,artifact_sha256,created_at,updated_at)
                    VALUES(%s,%s,%s,%s,'complete',%s,%s,%s,%s,'fixture','fixture')""",
                    (sid,version,run,digest,json.dumps(state),json.dumps(result),structure_path,sha))
                conn.execute("""INSERT INTO encounter_fact_generations
                    (generation_id,version_id,parse_run_id,structure_id,input_hash,ruleset,model_name,status,snapshot_json,created_at,updated_at)
                    VALUES(%s,%s,%s,%s,%s,%s,'offline-fixture','published','{}','fixture','fixture')""",
                    (gid,version,run,sid,digest,facts.RULESET))
                conn.execute('UPDATE encounter_versions SET current_fact_generation_id=%s WHERE version_id=%s',(gid,version))
        return eid,version

    def new_session(self,client):
        response=client.post('/api/v1/chat/sessions',json={'session_type':'patient_record'})
        self.assertEqual(response.status_code,200,response.text);return response.json()['session_id']

    def test_five_identities_binding_and_messages_with_pi_off(self):
        eid,version=self.readable()
        for uid,role,profile,allowed in [(self.owner,'member','standard',True),(self.other,'member','standard',False),
                (self.other,'admin','standard',True),(self.owner,'viewer','standard',True)]:
            with self.subTest(role=role,user=uid):
                client=self.chat_client(uid,role,profile);session=self.new_session(client)
                path=f'/api/v1/chat/sessions/{session}'
                response=client.put(path+'/patient-record',json={'encounter_id':eid,'version_id':version})
                self.assertEqual(response.status_code,200 if allowed else 404,response.text)
                if allowed:
                    message={'content':'查看概况','client_message_id':'first','patient_record_operation':{'tool':'patient_record_overview','binding_revision':1}}
                    reply=client.post(path+'/messages',json=message);self.assertEqual(reply.status_code,200,reply.text)
                    history=client.get(path+'/patient-record/messages');self.assertEqual(len(history.json()['items']),2)
                    self.assertIn('原始记录',history.json()['items'][1]['content'])
                    retry=client.post(path+'/messages',json=message);self.assertEqual(retry.status_code,200)
                    self.assertEqual(len(client.get(path+'/patient-record/messages').json()['items']),2)
                    self.assertEqual(client.put(path+'/patient-record',json={'encounter_id':eid,'version_id':version,'revision':1}).status_code,409)
                    self.assertEqual(client.post(path+'/messages',json={**message,'client_message_id':'mixed','file_ids':['fake']}).status_code,422)
        self.assertEqual(self.chat_client(self.owner,'admin','chat_first').post('/api/v1/chat/sessions',json={'session_type':'patient_record'}).status_code,403)

    def test_void_restore_history_and_forged_version(self):
        eid,version=self.readable();client=self.chat_client();session=self.new_session(client);base=f'/api/v1/chat/sessions/{session}'
        self.assertEqual(client.put(base+'/patient-record',json={'encounter_id':eid,'version_id':version}).status_code,200)
        message={'content':'查看','client_message_id':'one','patient_record_operation':{'tool':'patient_record_overview','binding_revision':1}}
        self.assertEqual(client.post(base+'/messages',json=message).status_code,200)
        with self.connection() as conn:conn.execute("UPDATE encounter_versions SET status='voided',revision=revision+1 WHERE version_id=%s",(version,))
        self.assertEqual(client.post(base+'/messages',json={**message,'client_message_id':'two'}).status_code,409)
        self.assertEqual(client.get(base+'/patient-record/messages').status_code,200)
        self.assertEqual(self.chat_client(self.other).get(base+'/patient-record/messages').status_code,404)
        with self.connection() as conn:conn.execute("UPDATE encounter_versions SET status='active',revision=revision+1 WHERE version_id=%s",(version,))
        self.assertEqual(client.post(base+'/messages',json={**message,'client_message_id':'three'}).status_code,200)
        self.assertEqual(client.post(base+'/messages',json={**message,'client_message_id':'fake','patient_record_operation':{
            'tool':'patient_record_read_original','binding_revision':1,'version_id':'fake'}}).status_code,422)

    def test_unbind_rebind_preserves_revision(self):
        eid,version=self.readable();client=self.chat_client();session=self.new_session(client)
        base=f'/api/v1/chat/sessions/{session}/patient-record'
        self.assertEqual(client.put(base,json={'encounter_id':eid,'version_id':version}).status_code,200)
        response=client.delete(base+'?revision=1');self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(client.get(base).json(),{'unbound':True,'revision':2})
        self.assertEqual(client.put(base,json={'encounter_id':eid,'version_id':version,'revision':0}).status_code,409)
        rebound=client.put(base,json={'encounter_id':eid,'version_id':version,'revision':2})
        self.assertEqual(rebound.status_code,200,rebound.text);self.assertEqual(rebound.json()['revision'],3)

    def test_overview_real_database_and_page_status(self):
        eid,version=self.readable();client=self.chat_client();session=self.new_session(client)
        base=f'/api/v1/chat/sessions/{session}'
        self.assertEqual(client.put(base+'/patient-record',json={'encounter_id':eid,'version_id':version}).status_code,200)
        response=client.post(base+'/messages',json={'content':'查看概况','client_message_id':'overview',
            'patient_record_operation':{'tool':'patient_record_overview','binding_revision':1}})
        self.assertEqual(response.status_code,200,response.text)
        history=client.get(base+'/patient-record/messages')
        self.assertEqual(history.status_code,200,history.text)
        result=history.json()['items'][-1]['result']
        self.assertEqual(result['page_count'],1)
        self.assertEqual(result['failed_pages'],[])
        self.assertEqual(result['unfinished_pages'],[])

    def test_overview_uses_persisted_page_grades_separately(self):
        from app.services import patient_record_tools as tools
        from app.services.patient_record_qa_contract import ToolInput
        _, version = self.readable()
        with self.connection() as conn:
            run = conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',
                               (version,)).fetchone()['parse_run_id']
            ctx = {'session_id':'s','_user':CurrentUser(self.owner,'member','test','test'),
                   'generation_id':None,'directory':{'items':[]}}
            args = ToolInput(tool='patient_record_overview',binding_revision=1)
            for status, grade, expected_low, expected_review in (
                    ('success','较可靠',[],[]),
                    ('low_confidence','低可信度',[1],[]),
                    ('success','需核对',[],[1])):
                with self.subTest(status=status, grade=grade):
                    conn.execute('UPDATE document_parse_pages SET status=%s,quality_grade=%s '
                                 'WHERE parse_run_id=%s AND page_no=1',(status,grade,run))
                    with patch.object(tools.chat,'binding_view',return_value={}), \
                         patch.object(tools,'metadata',return_value={}), \
                         patch.object(tools.facts,'progress',return_value={}):
                        result=tools._patient_record_overview(conn,ctx,{}, {'parse_run_id':run},args,'c')
                    self.assertEqual(result['low_confidence_pages'],expected_low)
                    self.assertEqual(result['needs_review_pages'],expected_review)


for name in dir(fixture.PatientRecordApiTests):
    if name.startswith('test_'):setattr(PatientRecordM1PGTests,name,None)
