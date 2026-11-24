"""Dedicated PostgreSQL integration; only model doubles, never a real model."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from unittest.mock import patch
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from tests.unit import test_patient_record_p2m1_pg as fixture


class PatientRecordM2PGTests(fixture.PatientRecordM1PGTests):
    def setUp(self):
        super().setUp()
        from app.services import patient_record_qa_store as store
        self.store=store
        from unittest.mock import Mock
        from app.services import patient_record_models as models
        target=Mock(model_name='qwen3.8-27b')
        route_patch=patch.object(models, 'resolve_model', return_value=target)
        route_patch.start();self.addCleanup(route_patch.stop)
        @contextmanager
        def connection():
            with self.connection() as conn:yield conn
        p=patch.object(store,'get_conn',connection);p.start();self.addCleanup(p.stop)
        self.eid,self.version=self.readable();self.client=self.chat_client()
        self.session=self.new_session(self.client)
        self.base=f'/api/v1/chat/sessions/{self.session}'
        self.assertEqual(self.client.put(self.base+'/patient-record',json={'encounter_id':self.eid,'version_id':self.version}).status_code,200)
        self.user=CurrentUser(self.owner,'member','test','test')
        self.request=SendMessageRequest(content='记录了什么',client_message_id='qa',patient_record_binding_revision=1)

    def test_route_failure_settles_run_without_paid_call(self):
        import asyncio
        from app.services import patient_record_models as models
        run, _, accepted = self.store.accept(self.session,self.user,self.request)
        with patch.object(models,'resolve_model',side_effect=ValueError('route_missing')), \
             patch('app.services.patient_record_qa_model.call',side_effect=AssertionError('paid call')) as paid:
            asyncio.run(self.store.execute_run(self.session,self.user,run,accepted))
        self.assertEqual(self.store.load(self.session,self.user,run)['status'],'failed')
        paid.assert_not_called()

    def test_two_submissions_only_one_owner_and_durable_cancel(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs=list(pool.map(lambda _:self.store.accept(self.session,self.user,self.request),range(2)))
        self.assertEqual(sum(result[1] for result in outputs),1)
        self.assertEqual(outputs[0][0],outputs[1][0]);run=outputs[0][0]
        history=self.client.get(self.base+'/patient-record/messages').json()['items']
        self.assertEqual(len(history),2)
        self.assertEqual(self.store.load(self.session,self.user,run)['status'],'running')
        self.store.cancel(self.session,self.user,run)
        with self.connection() as conn:
            row=conn.execute('SELECT cancel_requested,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(run,)).fetchone()
            self.assertTrue(row['cancel_requested']);self.assertIn('user_message_id',row['state_json'])

    def test_six_step_transport_replay_does_not_repeat_models(self):
        calls=[]
        async def model(task,context,schema,*args,**kwargs):
            calls.append(task)
            if task.endswith('expand_v1'):data={'terms':['检验'],'categories':['lab_result']}
            elif task.endswith('select_v1'):data={'selections':[]}
            elif task.endswith('followup_v1'):data={'terms':[],'reason':'无新线索'}
            elif task.endswith('verify_v1'):data={'verdicts':[]}
            elif task.endswith('compose_v1'):data={'ordered_ids':[],'clues':[]}
            else:data={'facts':[],'clues':[]}
            return data,{'llm_mode':'remote_exact','model_name':'qwen3.8-27b'}
        with patch('app.services.patient_record_qa_model.call',model):
            response=self.client.post(self.base+'/messages',json=self.request.model_dump())
            self.assertEqual(response.status_code,200,response.text)
            self.assertIn('patient_record_result',response.text)
            count=len(calls)
            again=self.client.post(self.base+'/messages',json=self.request.model_dump())
            self.assertEqual(again.status_code,200);self.assertEqual(len(calls),count)
        history=self.client.get(self.base+'/patient-record/messages').json()['items']
        result=history[-1]['result'];self.assertEqual([s['step'] for s in result['steps']],list(range(1,7)))
        self.assertIn(result['status'],{'partial','insufficient'})
        self.assertEqual(len(history),2);self.assertEqual(len(result['budget']['calls']),count)

    def test_stream_keeps_polling_while_run_row_is_locked_then_delivers_final(self):
        """Real MVCC/lock reproduction; run by Claude in the isolated test DB."""
        import asyncio
        import json
        run,_,_=self.store.accept(self.session,self.user,self.request)
        async def consume():
            stream=self.store.stream_states(self.session,self.user,run,interval=.05)
            with self.connection() as held:
                row=held.execute('SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s FOR UPDATE',(run,)).fetchone()
                # Hold the writer lock through several real poll intervals.
                for _ in range(5):
                    state=await asyncio.wait_for(anext(stream),1)
                    self.assertEqual(state['status'],'running')
                    self.assertEqual(state['message_id'],json.loads(row['state_json'])['message_id'])
                state=json.loads(row['state_json'])
                state.update(status='complete',result={'kind':'patient_record_qa','qa_run_id':run,'status':'complete','facts':[]})
                self.store.write_terminal(held,run,state)
                held.commit()
            async def terminal():
                async for frame in stream:
                    if frame['status'] in self.store.TERMINAL:
                        return frame
                    self.assertEqual(frame['status'], 'running')
                    self.assertEqual(frame['message_id'], state['message_id'])
                    self.assertIsNone(frame.get('result'))
                self.fail('stream ended before delivering the final state')

            try:
                final = await asyncio.wait_for(terminal(), 3)
                self.assertEqual(final['status'], 'complete')
                self.assertEqual(final['result'], state['result'])
            finally:
                await stream.aclose()
        asyncio.run(consume())


# Reuse fixtures only; M1's tests run in their own class.
for name in dir(fixture.PatientRecordM1PGTests):
    if name.startswith('test_'):setattr(PatientRecordM2PGTests,name,None)
