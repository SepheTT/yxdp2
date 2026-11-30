"""Real isolated-PG B1 transactions, ACL revalidation and zero-model/zero-run contract."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier, Event
import time
from unittest.mock import patch
from uuid import uuid4
import json
import unittest

from app.services import authoring_form_service as forms, authoring_questions as questions
from app.services.document_parsed_content_service import list_parsed_content
from app.services.library_file_service import get_file_or_raise
from backend.tests.unit import test_authoring_form_pg as base_pg
from backend.tests.unit.test_authoring_questions import author_answer
from app.schemas.authoring_questions import DraftAnswer
from backend.tests.unit.test_authoring_questions import synthetic_case
from app.services import general_authoring_session_service as sessions, general_authoring_service as apply_owner

original_create_session = sessions.create_session
original_apply_candidate = apply_owner.apply_session_candidate


class AuthoringQuestionsPGTests(unittest.TestCase):
    setUpClass = classmethod(base_pg.AuthoringFormPGTests.setUpClass.__func__)
    tearDownClass = classmethod(base_pg.AuthoringFormPGTests.tearDownClass.__func__)
    connection = base_pg.AuthoringFormPGTests.connection
    client = base_pg.AuthoringFormPGTests.client
    file = base_pg.AuthoringFormPGTests.file
    path = base_pg.AuthoringFormPGTests.path

    def setUp(self):
        base_pg.AuthoringFormPGTests.setUp(self)
        self.model_spies=[]
        for target in (
            'app.llm.client.LLMClient.call_structured',
            'app.llm.client.LLMClient.call_structured_exact',
            'app.llm.client.LLMClient.call_structured_multimodal_exact',
            'app.services.general_authoring_session_service._resolve_route',
            'app.services.general_authoring_session_service.route_is_available',
            'app.services.general_authoring_session_service._runtime_model_ready',
            'app.services.general_authoring_session_service._brief_catalog',
            'app.services.general_authoring_session_service.organize_checks',
            'app.services.authoring_assist_service._call',
            'app.services.authoring_model_governance.resolve_authoring_route',
            'app.services.general_task_service.create_general_task',
            'app.services.skill_run_service.stream_skill_run',
            'app.services.agent_runtime_phase6_host_service.create_host_run',
            'app.services.encounter_skill_run_launch.create_child',
        ):
            self.model_spies.append(self.guards.enter_context(patch(target,side_effect=AssertionError('B1 model/route entry called'))))

    def create(self, *, basis=None):
        response=self.client().post('/api/v1/general-authoring/forms',json=dict(
            create_request_id=str(uuid4()),authoring_flow='questions_v1',
            form=dict(authoring_questions=dict(original_requirement='合成示意：只保留作者确认内容；不猜测未记载事实。'),
                      basis_file_ids=basis or [])))
        self.assertEqual(response.status_code,200,response.text)
        return response.json()['data']

    def edit(self,draft,edits,*,request_id=None,status=200,form=None):
        payload=dict(expected_revision=draft['revision'],form=form or draft['form'],
            request_id=request_id or str(uuid4()),questionnaire_edits=edits)
        response=self.client().put(self.path(draft),json=payload)
        self.assertEqual(response.status_code,status,response.text)
        return response.json()['data'] if status==200 else response

    def question(self,draft,tid):
        return next(q for q in draft['questionnaire']['questions'] if q['template_id']==tid)

    def registered(self):
        draft=self.edit(self.create(),[dict(action='add_item',kind='aspect',label='合成核对方面')])
        aspect=draft['registered_items'][0]['id']
        return self.edit(draft,[dict(action='add_item',kind='scenario',label='合成情形',aspect_ids=[aspect]),
                               dict(action='add_item',kind='field',label='合成字段',aspect_ids=[aspect])])

    def answer(self,draft,tid,text=None,answer=None):
        q=self.question(draft,tid)
        return self.edit(draft,[dict(action='answer',question_id=q['question_id'],answer=answer or author_answer(text or '示意作者规定：仅核对登记内容；不推断未记载事实。'))])

    def confirm_payload(self,draft,q,request_id=None):
        return dict(expected_revision=draft['revision'],request_id=request_id or str(uuid4()),
            disposition='scope_change' if q['template_id'].startswith('scope.') else q['answer']['requested_disposition'],
            **{k:q[k] for k in ('answer_hash','readback_hash','source_hash','target_before_hash')})

    def confirm(self,draft,tid,*,payload=None,status=200):
        q=self.question(draft,tid)
        response=self.client().post(self.path(draft)+'/questions/'+q['question_id']+'/confirm',json=payload or self.confirm_payload(draft,q))
        self.assertEqual(response.status_code,status,response.text)
        return response.json()['data'] if status==200 else response

    def finish(self,draft,preserve_answers=False):
        edits=[]
        for q in draft['questionnaire']['questions']:
            if q['unexpanded']:
                answer=DraftAnswer(requested_disposition='not_applicable',reason='示意任务明确没有该类输入',impact='仅此模板占位').model_dump()
            elif q['template_id']=='G8.labels':
                answer=author_answer('仅用“示意已核对”表达本题已核对，不延伸专业结论。',labels=['示意已核对'])
            else:
                answer=author_answer('示意作者规定：仅核对本题登记内容；不推断未记载事实。')
            if q['template_id']=='G2.facts' and not any(i['kind']=='field' for i in draft['registered_items']):
                answer['empty_inventory_reason']='此合成任务明确不需要字段，仅核对登记条款。'
            if preserve_answers and (q['answer']['text'] or q['answer']['reason']):
                answer=q['answer']
            edits.append(dict(action='answer',question_id=q['question_id'],answer=answer))
        draft=self.edit(draft,edits)
        for q in list(draft['questionnaire']['questions']):
            if q['template_id'] not in questions.OUTPUT:
                current=next(item for item in draft['questionnaire']['questions'] if item['question_id']==q['question_id'])
                response=self.client().post(self.path(draft)+'/questions/'+q['question_id']+'/confirm',json=self.confirm_payload(draft,current))
                self.assertEqual(response.status_code,200,response.text)
                draft=response.json()['data']
        response=self.client().post(self.path(draft)+'/shape-confirm',json=dict(expected_revision=draft['revision'],
            shape=dict(kind='row',fields=[dict(key='item',label='示意内容',type='text')],sections=[],conclusion=None,show='all')))
        self.assertEqual(response.status_code,200,response.text)
        draft=response.json()['data']
        self.assertTrue(draft['questionnaire']['requirements_complete'])
        payload=dict(expected_revision=draft['revision'],request_id=str(uuid4()),readback_hash=draft['questionnaire']['readback_hash'])
        response=self.client().post(self.path(draft)+'/complete',json=payload)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()['data'],payload

    def test_manual_full_roundtrip_zero_model_and_zero_business_records(self):
        with patch('app.services.authoring_runtime_bridge.project_bridge',
                   side_effect=AssertionError('legacy questionnaire must not enter the light bridge')) as bridge:
            draft,payload=self.finish(self.registered())
            bridge.assert_not_called()
        self.assertNotIn('runtime_bridge',draft)
        self.assertIsNotNone(draft['authoring_checkpoint'])
        self.assertEqual(draft['revision'],payload['expected_revision'])
        self.assertEqual(draft['state'],'editing')
        self.assertEqual(draft['authoring_checkpoint']['body'],draft['questionnaire']['sections'])
        self.assertEqual(draft['authoring_checkpoint']['body_text'],draft['confirmed_body'])
        self.assertNotIn('原始需求',json.dumps(draft['questionnaire']['sections'],ensure_ascii=False))
        reopened=self.client().get(self.path(draft)).json()['data']
        self.assertEqual(reopened,draft)
        with self.connection() as conn:
            for table in ('skills','skill_versions','authoring_drafts','general_runs'):
                self.assertEqual(conn.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n'],0)
            row=forms._owned(conn,draft['form_draft_id'],self.owner)
            self.assertEqual(row['generation_json']['generations'],[])
        for spy in self.model_spies:
            spy.assert_not_called()

    def test_draft_isolation_forged_put_and_marker_removal(self):
        draft=self.registered()
        text='未经确认候选：不允许经备注、输出示例或附件名进入正文。'
        draft=self.answer(draft,'G1.unit',text)
        self.assertNotIn(text,json.dumps(draft['questionnaire']['sections'],ensure_ascii=False))
        for key,value in [('notes',text),('output',text),('purpose',text),('author_shape_confirmation',dict(shape_hash='a'*64,output_hash='b'*64))]:
            form={**deepcopy(draft['form']),key:value}
            self.edit(draft,[],form=form,status=422)
        removed=deepcopy(draft['form']);removed.pop('authoring_questions')
        self.edit(draft,[],form=removed,status=422)
        forged=deepcopy(draft['form']);forged['authoring_questions']['confirmations']=[]
        self.edit(draft,[],form=forged,status=422)
        saved=self.confirm(draft,'G1.unit')
        self.assertIn(text,saved['form']['checks'])
        self.assertEqual(saved['form']['checks'].count(text),1)

    def test_confirmation_idempotency_stale_retry_and_payload_conflicts(self):
        draft=self.answer(self.registered(),'G1.unit','作者原话：可能、不、仅和除外逐字保留。')
        payload=self.confirm_payload(draft,self.question(draft,'G1.unit'))
        saved=self.confirm(draft,'G1.unit',payload=payload)
        retry=self.confirm(saved,'G1.unit',payload=payload)
        self.assertEqual(saved,retry)
        bad={**payload,'answer_hash':'a'*64}
        self.confirm(saved,'G1.unit',payload=bad,status=409)
        changed=self.answer(saved,'G1.unit','仅修改本题的新候选，旧句不能再有效。')
        retry=self.confirm(changed,'G1.unit',payload=payload)
        self.assertEqual(self.question(retry,'G1.unit')['status'],'stale')
        self.assertNotIn('作者原话：可能',retry['form']['checks'])
        self.assertEqual(len(retry['confirmation_history']),1)

    def test_two_connections_cas_one_winner(self):
        draft=self.answer(self.registered(),'G1.unit')
        q=self.question(draft,'G1.unit')
        barrier=Barrier(2)
        def worker():
            payload=self.confirm_payload(draft,q)
            barrier.wait()
            response=self.client().post(self.path(draft)+'/questions/'+q['question_id']+'/confirm',json=payload)
            return response.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(lambda _:worker(),range(2)))
        self.assertEqual(sorted(statuses),[200,409])
        saved=self.client().get(self.path(draft)).json()['data']
        self.assertEqual(len(saved['confirmation_history']),1)

    def test_author_declared_time_role_roundtrips_and_expands_actual_window_questions(self):
        draft=self.registered()
        aspect=next(i for i in draft['registered_items'] if i['kind']=='aspect')
        draft=self.edit(draft,[dict(action='add_item',kind='field',label='合成实际发生时间',roles=['time'],aspect_ids=[aspect['id']])])
        field=next(i for i in draft['registered_items'] if i['label']=='合成实际发生时间')
        self.assertEqual(field['roles'],['time'])
        windows=[q for q in draft['questionnaire']['questions'] if q['template_id']=='G3.window']
        self.assertEqual(len(windows),1)
        self.assertIn(field['id'],windows[0]['bindings'])
        self.assertIn(field['label'],windows[0]['prompt'])
        self.assertEqual(self.client().get(self.path(draft)).json()['data'],draft)

    def test_atomic_rollback_after_update_failure(self):
        draft=self.answer(self.registered(),'G1.unit')
        q=self.question(draft,'G1.unit')
        original=forms.question_project
        def fail_after_write(conn,row,**kwargs):
            if row['revision']>draft['revision']:
                raise RuntimeError('synthetic post-write failure')
            return original(conn,row,**kwargs)
        with self.assertRaisesRegex(RuntimeError,'post-write'):
            with self.connection() as conn,patch.object(forms,'question_project',side_effect=fail_after_write):
                forms.confirm_question(conn,form_draft_id=draft['form_draft_id'],question_id=q['question_id'],
                    payload=self.confirm_payload(draft,q),user_id=self.owner)
        saved=self.client().get(self.path(draft)).json()['data']
        self.assertEqual(saved,draft)

    def test_checkpoint_retries_title_change_and_immutable_history(self):
        draft,payload=self.finish(self.registered())
        first=deepcopy(draft['authoring_checkpoint'])
        retry=self.client().post(self.path(draft)+'/complete',json=payload).json()['data']
        self.assertEqual(retry['authoring_checkpoint']['checkpoint_id'],first['checkpoint_id'])
        form={**draft['form'],'name':'仅改显示标题，不重审业务答案'}
        changed=self.edit(draft,[],form=form)
        self.assertTrue(all(questionResolved(q['status']) for q in changed['questionnaire']['questions']))
        self.assertEqual(changed['authoring_status'],'stale')
        self.assertIsNone(changed['authoring_checkpoint'])
        next_payload=dict(expected_revision=changed['revision'],request_id=str(uuid4()),readback_hash=changed['questionnaire']['readback_hash'])
        current=self.client().post(self.path(draft)+'/complete',json=next_payload).json()['data']
        self.assertNotEqual(current['authoring_checkpoint']['checkpoint_id'],first['checkpoint_id'])
        with self.connection() as conn:
            stored=forms._owned(conn,draft['form_draft_id'],self.owner)['generation_json']['authoring_checkpoints'][0]
        first.pop('valid')
        self.assertEqual(stored,first)
        listed=self.client().get('/api/v1/general-authoring/forms').json()['data']['items']
        self.assertEqual(next(r for r in listed if r['form_draft_id']==draft['form_draft_id'])['authoring_status'],'complete')
        illegal=dict(kind='row',fields=[],sections=[],conclusion=dict(label='结论',options=['尚未确认的新用词']),show='all')
        response=self.client().post(self.path(current)+'/shape-confirm',json=dict(expected_revision=current['revision'],shape=illegal))
        self.assertEqual(response.status_code,422,response.text)
        self.assertEqual(response.json()['detail'],'questionnaire_shape_business_labels_changed')
        material=self.edit(current,[],form={**current['form'],'processing':'table'})
        self.assertIsNone(material['authoring_checkpoint'])
        self.assertFalse(material['questionnaire']['requirements_complete'])
        self.assertTrue(all(q['status']=='stale' for q in material['questionnaire']['questions']))
        self.assertTrue(all(not value for value in material['questionnaire']['sections'].values()))
        readback=self.client().get(self.path(material)).json()['data']
        self.assertEqual(readback,material)
        self.assertNotIn('legacy_authoring_read_only',readback)

    def source_fixture(self):
        file_id=self.file(formal=True)
        with self.connection() as conn:
            doc=conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s',(file_id,)).fetchone()['doc_id']
            conn.execute("UPDATE kb_documents SET parse_status='success' WHERE doc_id=%s",(doc,))
            for n,text in enumerate(('合成条款：仅在已核前提成立时采用，不延伸；例外按附注交人工。','合成附注：前提或单位缺失时保留未决，不推定正常。')):
                conn.execute('''INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,page_no,paragraph_id,chunk_text,created_at)
                    VALUES(%s,%s,%s,1,%s,%s,'2026-11-08T00:00:00Z')''',(str(uuid4()),doc,n,'synthetic-'+str(n),text))
        return file_id

    def sourced(self):
        file_id=self.source_fixture()
        draft=self.create(basis=[file_id])
        draft=self.edit(draft,[dict(action='add_item',kind='aspect',label='合成出处核对')])
        with self.connection() as conn:
            file=get_file_or_raise(conn,file_id=file_id,user_id=self.owner,is_admin=False)
            page=list_parsed_content(conn,file,kind='text',limit=100)
        a,b=page['items']
        source=dict(kind='source_text',fragment=a['text'],original_text=a['text'],file_id=file_id,
            document_id=page['document_id'],parse_run_id=page['parse_run_id'],document_ir_hash=page['document_ir_hash'] or questions.digest([questions.source_item_snapshot(i) for i in page['items']]),
            item_id=a['id'],item_hash=questions.digest(questions.source_item_snapshot(a)),context_item_ids=[b['id']],
            context_hash=questions.digest([questions.source_item_snapshot(b)]),context_checked=True,applicability='作者核对：仅适用本合成任务的已登记对象')
        answer=DraftAnswer(text=a['text'],requested_disposition='source',scope='本合成任务',premise='条款所列前提已满足',sources=[source]).model_dump()
        draft=self.answer(draft,'G1.unit',answer=answer)
        return draft,file_id,a['text'],b['text']

    def test_source_locator_context_change_and_acl_redaction_on_get_and_confirm(self):
        draft,file_id,clause,context=self.sourced()
        saved=self.confirm(draft,'G1.unit')
        self.assertIn(clause,saved['form']['checks'])
        self.assertIn('资料版本',saved['form']['checks'])
        with self.connection() as conn:
            conn.execute("UPDATE kb_chunks SET chunk_text=chunk_text||'版本已变' WHERE paragraph_id='synthetic-1' AND doc_id=(SELECT doc_id FROM kb_documents WHERE source_file_id=%s)",(file_id,))
        stale=self.client().get(self.path(draft)).json()['data']
        self.assertEqual(self.question(stale,'G1.unit')['status'],'stale')
        self.confirm(stale,'G1.unit',status=409)
        with self.connection() as conn:
            conn.execute("UPDATE files SET owner_user_id=%s,visibility_scope='user' WHERE file_id=%s",(self.other,file_id))
        redacted=self.client().get(self.path(draft)).json()['data']
        raw=json.dumps(redacted,ensure_ascii=False)
        self.assertNotIn(clause,raw)
        self.assertNotIn(context,raw)
        self.assertTrue(self.question(redacted,'G1.unit')['source_unavailable'])
        self.confirm(redacted,'G1.unit',status=409)

    def test_source_identity_and_full_context_are_not_filename_or_numeric_equality(self):
        draft,_,_,_=self.sourced()
        answer=deepcopy(self.question(draft,'G1.unit')['answer'])
        answer['sources'][0]['item_hash']='a'*64
        bad=self.answer(draft,'G1.unit',answer=answer)
        self.confirm(bad,'G1.unit',status=409)
        answer['sources'][0]['context_checked']=False
        bad=self.answer(bad,'G1.unit',answer=answer)
        self.confirm(bad,'G1.unit',status=409)

    def test_owner_isolation_admin_and_no_legacy_model_bypass(self):
        draft=self.registered()
        for role in ('member','admin'):
            self.assertEqual(self.client(user=self.other,role=role).get(self.path(draft)).status_code,404)
        for endpoint,payload in [
            ('prepare',{'expected_revision':draft['revision']}),
            ('generate',{'expected_revision':draft['revision'],'prepared_hash':'x','checks_review_hash':'x'}),
            ('requirement-review',{'expected_revision':draft['revision']}),
            ('shape-proposal',{'expected_revision':draft['revision']}),
            ('trial-diagnose',{'run_id':'synthetic-run','kind':'other','text':'示意'}),
            ('analyses',{'expected_revision':draft['revision'],'request_id':'synthetic-analysis','mode':'ability'}),
        ]:
            response=self.client().post(self.path(draft)+'/'+endpoint,json=payload)
            # Some of these old-form routes retired outright in batch 3 (404/422); none may run.
            self.assertIn(response.status_code,(404,409,422),(endpoint,response.text))
        for endpoint,payload in [('assist/understanding',{'expected_revision':draft['revision']}),
                                  ('assist/choice',{'key':'candidate','choice':'apply','review_at':'synthetic'})]:
            self.assertIn(self.client().put(self.path(draft)+'/'+endpoint,json=payload).status_code,(404,405,409))
        for spy in self.model_spies:
            spy.assert_not_called()

    def test_scope_removal_retains_denominator_until_explicit_confirmation(self):
        draft=self.registered()
        count=draft['questionnaire']['total']
        scenario=next(i for i in draft['registered_items'] if i['kind']=='scenario')
        pending=self.edit(draft,[dict(action='request_remove',item_id=scenario['id'],reason='示意作者缩减范围，仅停止此情形')])
        self.assertEqual(pending['questionnaire']['total'],count+1)
        scope=next(q for q in pending['questionnaire']['questions'] if q['template_id'].startswith('scope.'))
        changed=self.confirm(pending,scope['template_id'])
        self.assertNotIn(scenario['id'],[i['id'] for i in changed['registered_items']])
        self.assertEqual(changed['retired_items'][0]['reason'],'示意作者缩减范围，仅停止此情形')
        self.assertFalse(changed['questionnaire']['requirements_complete'])

    def test_complete_gate_lists_exact_missing_questions_and_shape_semantics(self):
        draft=self.registered()
        response=self.client().post(self.path(draft)+'/complete',json=dict(expected_revision=draft['revision'],
            request_id=str(uuid4()),readback_hash=draft['questionnaire']['readback_hash']))
        self.assertEqual(response.status_code,422,response.text)
        self.assertEqual(set(response.json()['detail']['question_ids']),set(draft['questionnaire']['unresolved_question_ids']))
        fake=dict(kind='row',fields=[],sections=[],conclusion=dict(label='结论',options=['未经确认的词']),show='all')
        response=self.client().post(self.path(draft)+'/shape-confirm',json=dict(expected_revision=draft['revision'],shape=fake))
        self.assertEqual(response.status_code,422)
        self.assertEqual(self.client().get(self.path(draft)).json()['data']['revision'],draft['revision'])

    def test_direct_form_session_candidate_paths_reject_persisted_marker_before_catalog(self):
        draft=self.registered()
        for source in ({'form_draft_id':draft['form_draft_id']},{'authoring_flow':'questions_v1'}):
            with self.connection() as conn:
                with self.assertRaisesRegex(forms.AuthoringFormError,'runtime_not_open'):
                    original_create_session(conn,payload={'object_type':'skill'},user_id=self.owner,is_admin=False,form_source=source)
                with self.assertRaisesRegex(forms.AuthoringFormError,'runtime_not_open'):
                    original_apply_candidate(conn,session={'form_source':source},user_id=self.owner,is_admin=False)
                with self.assertRaisesRegex(forms.AuthoringFormError,'runtime_not_open'):
                    sessions.validate_candidate_for_session(conn,session={'form_source':source},candidate={},user_id=self.owner,is_admin=False)
        for spy in self.model_spies:
            spy.assert_not_called()

    def test_request_id_scope_spans_edit_confirm_and_complete(self):
        draft=self.registered()
        request_id=str(uuid4())
        saved=self.edit(draft,[dict(action='answer',question_id=self.question(draft,'G1.unit')['question_id'],answer=author_answer())],request_id=request_id)
        payload=self.confirm_payload(saved,self.question(saved,'G1.unit'),request_id)
        self.confirm(saved,'G1.unit',payload=payload,status=409)

    def test_source_acl_revocation_redacts_completed_history_and_retry_cannot_revive_it(self):
        draft,file_id,clause,context=self.sourced()
        complete,payload=self.finish(draft,preserve_answers=True)
        self.assertIn(clause,json.dumps(complete['authoring_checkpoint'],ensure_ascii=False))
        with self.connection() as conn:
            conn.execute("UPDATE files SET owner_user_id=%s,visibility_scope='user' WHERE file_id=%s",(self.other,file_id))
        for response in (self.client().get(self.path(draft)),self.client().post(self.path(draft)+'/complete',json=payload)):
            self.assertEqual(response.status_code,200,response.text)
            data=response.json()['data']
            self.assertIsNone(data['authoring_checkpoint'])
            self.assertEqual(data['authoring_status'],'stale')
            self.assertNotIn(clause,json.dumps(data,ensure_ascii=False))
            self.assertNotIn(context,json.dumps(data,ensure_ascii=False))

    def test_two_full_synthetic_case_manifests_fit_storage_without_the_old_cap(self):
        for name in ('ppi','lab'):
            case=synthetic_case(name)
            draft=self.create()
            ids={}
            for item in case['items']:
                before={i['id'] for i in draft['registered_items']}
                draft=self.edit(draft,[dict(action='add_item',kind=item['kind'],label=item['label'],
                    **{k:[ids[ref] for ref in item[k]] for k in ('aspect_ids','scenario_ids','field_ids','related_ids')})])
                ids[item['id']]=next(i['id'] for i in draft['registered_items'] if i['id'] not in before)
            total=draft['questionnaire']['total']
            complete,_=self.finish(draft)
            self.assertEqual(complete['questionnaire']['total'],total)
            self.assertIsNotNone(complete['authoring_checkpoint'])
            with self.connection() as conn:
                row=forms._owned(conn,draft['form_draft_id'],self.owner)
                self.assertLess(len(json.dumps(row['form_json'],ensure_ascii=False).encode('utf8')),8*1024*1024)
                self.assertEqual(row['generation_json']['generations'],[])

    def test_invalid_utf8_is_rejected_without_echoing_unencodable_text(self):
        body=dict(create_request_id=str(uuid4()),authoring_flow='questions_v1',form=dict(authoring_questions=dict(original_requirement='\ud800')))
        response=self.client().post('/api/v1/general-authoring/forms',content=json.dumps(body,ensure_ascii=True),headers={'content-type':'application/json'})
        self.assertEqual(response.status_code,422)
        draft=self.registered()
        body=dict(expected_revision=draft['revision'],shape=dict(kind='row',fields=[dict(key='field',label='\ud800',type='text')],show='all'))
        response=self.client().post(self.path(draft)+'/shape-confirm',content=json.dumps(body,ensure_ascii=True),headers={'content-type':'application/json'})
        self.assertEqual(response.status_code,422)

    def test_source_version_writer_waits_for_confirmation_then_invalidates_receipt(self):
        draft,file_id,_,_=self.sourced()
        question=self.question(draft,'G1.unit')
        pinned,release,writer_started=Event(),Event(),Event()
        original=forms._question_sources
        def hold(conn,row,**kwargs):
            result=original(conn,row,**kwargs)
            if kwargs.get('lock') and not pinned.is_set():
                pinned.set()
                if not release.wait(5):
                    raise AssertionError('test confirmation release timed out')
            return result
        def writer():
            with self.connection() as conn:
                writer_started.set()
                conn.execute("UPDATE kb_chunks SET chunk_text=chunk_text||'新版本' WHERE doc_id=(SELECT doc_id FROM kb_documents WHERE source_file_id=%s)",(file_id,))
        with ThreadPoolExecutor(max_workers=2) as pool,patch.object(forms,'_question_sources',side_effect=hold):
            confirming=pool.submit(lambda:self.client().post(self.path(draft)+'/questions/'+question['question_id']+'/confirm',json=self.confirm_payload(draft,question)))
            self.assertTrue(pinned.wait(5))
            updating=pool.submit(writer)
            self.assertTrue(writer_started.wait(5))
            time.sleep(.1)
            self.assertFalse(updating.done(),'version update must wait for the source share lock')
            release.set()
            self.assertEqual(confirming.result(timeout=10).status_code,200)
            updating.result(timeout=10)
        reopened=self.client().get(self.path(draft)).json()['data']
        self.assertEqual(self.question(reopened,'G1.unit')['status'],'stale')

    def test_prose_change_rechecks_only_related_aspect_and_retains_other_aspect(self):
        draft=self.registered()
        draft=self.edit(draft,[dict(action='add_item',kind='aspect',label='无关合成方面')])
        units=[q for q in draft['questionnaire']['questions'] if q['template_id']=='G1.unit']
        include=self.question(draft,'G1.include')
        draft=self.edit(draft,[dict(action='answer',question_id=q['question_id'],answer=author_answer()) for q in [*units,include]])
        for q in [*units,include]:
            current=next(item for item in draft['questionnaire']['questions'] if item['question_id']==q['question_id'])
            response=self.client().post(self.path(draft)+'/questions/'+q['question_id']+'/confirm',json=self.confirm_payload(draft,current))
            self.assertEqual(response.status_code,200,response.text)
            draft=response.json()['data']
        changed=self.edit(draft,[dict(action='answer',question_id=units[0]['question_id'],answer=author_answer('只修改第一个方面的示意决定。'))])
        states={q['question_id']:q['status'] for q in changed['questionnaire']['questions']}
        self.assertEqual(states[units[0]['question_id']],'stale')
        self.assertEqual(states[include['question_id']],'stale')
        self.assertEqual(states[units[1]['question_id']],'confirmed_author')


def questionResolved(status):
    return status in questions.RESOLVED
