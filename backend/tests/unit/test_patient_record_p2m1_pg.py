"""M1 integration contract on the dedicated test DB. No OCR/model execution."""
from tests.support import test_env  # noqa: F401
import json
from contextlib import contextmanager
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user
from app.schemas.auth import CurrentUser
from tests.unit import test_patient_record_api as fixture


class PatientRecordM1PGTests(fixture.PatientRecordApiTests):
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

    def readable(self):
        from pathlib import Path
        import tempfile
        from app.services import patient_record_processing as parsing
        # Reuse only the upload-created parse identity. No parser or worker runs.
        version=self.upload().json()['data']['version_id'];eid=self.encounter([version])
        with self.connection() as conn:
            row=conn.execute('SELECT parse_run_id FROM encounter_versions WHERE version_id=%s',(version,)).fetchone()
            run=row['parse_run_id']
            self.assertIsNotNone(run)
            artifact=Path(tempfile.mkdtemp(prefix='prp-m1-'))/'page.json'
            artifact.write_text(json.dumps({'page_no':1,'selected_source':'text_layer'}))
            conn.execute("UPDATE document_parse_pages SET status='success',artifact_path=%s,artifact_sha256=%s WHERE parse_run_id=%s AND page_no=1",
                         (str(artifact),parsing.file_hash(artifact),run))
            conn.execute("UPDATE document_parse_runs SET parse_status='success' WHERE parse_run_id=%s",(run,))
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
