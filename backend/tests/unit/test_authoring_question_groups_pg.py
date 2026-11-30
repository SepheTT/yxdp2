"""Isolated PG/API group confirmations; no model, live data or service mutation."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4
import json
import unittest
import time

from backend.tests.unit import test_authoring_questions_pg as old
from backend.tests.unit.test_authoring_question_groups import fixture
from backend.tests.unit.test_authoring_questions import author_answer
from tests.support.old_form_freeze import keep_old_form_freeze, lift_old_form_freeze
from app.schemas.authoring_questions import DraftAnswer
from app.services import authoring_form_service as forms, authoring_questions as q, authoring_question_groups as g


class AuthoringQuestionGroupsPGTests(unittest.TestCase):
    setUpClass=classmethod(old.AuthoringQuestionsPGTests.setUpClass.__func__)
    tearDownClass=classmethod(old.AuthoringQuestionsPGTests.tearDownClass.__func__)
    setUp=old.AuthoringQuestionsPGTests.setUp
    connection=old.AuthoringQuestionsPGTests.connection
    client=old.AuthoringQuestionsPGTests.client
    path=old.AuthoringQuestionsPGTests.path
    file=old.AuthoringQuestionsPGTests.file
    edit=old.AuthoringQuestionsPGTests.edit
    create=old.AuthoringQuestionsPGTests.create
    question=old.AuthoringQuestionsPGTests.question
    answer=old.AuthoringQuestionsPGTests.answer
    confirm=old.AuthoringQuestionsPGTests.confirm
    confirm_payload=old.AuthoringQuestionsPGTests.confirm_payload
    registered=old.AuthoringQuestionsPGTests.registered
    sourced=old.AuthoringQuestionsPGTests.sourced
    source_fixture=old.AuthoringQuestionsPGTests.source_fixture

    def state(self,draft):
        with self.connection() as conn:return forms._owned(conn,draft['form_draft_id'],self.owner)['form_json']['authoring_questions']

    def v2(self,name='ppi',basis=None):
        _,state,items=fixture['case'](name)
        response=self.client().post('/api/v1/general-authoring/forms',json=dict(create_request_id=str(uuid4()),authoring_flow='questions_v1',
            form=dict(authoring_questions=dict(schema_version='authoring_questions/v2',original_requirement=state['original_requirement']),basis_file_ids=basis or [])))
        self.assertEqual(response.status_code,200,response.text)
        draft=response.json()['data']
        rows=[{**i,'scope':dict(state='selected',reason='',impact='')} for i in state['items']]
        draft=self.edit(draft,[dict(action='register_items',registration_rows=rows)])
        mapped={key:next(i for i in draft['registered_items'] if i['label']==item['label']) for key,item in items.items()}
        return draft,mapped

    def plan(self,draft,items,name='ppi',family='G6.availability'):
        return next(p for p in fixture['package'](name,draft['form_draft_id'],self.state(draft),items) if p['group']['group_id']==family)

    def save_plan(self,draft,plan):
        return self.edit(draft,[fixture['edit_for'](self.state(draft),plan)])

    def group_payload(self,draft,gid,request_id=None):
        return fixture['payload'](draft['questionnaire'],gid,draft['revision'],request_id or str(uuid4()))

    def group_confirm(self,draft,gid,payload=None,status=200):
        response=self.client().post(self.path(draft)+'/question-groups/'+gid+'/confirm',json=payload or self.group_payload(draft,gid))
        self.assertEqual(response.status_code,status,response.text)
        return response.json()['data'] if status==200 else response

    def test_t02_t03_t18_group_idempotency_and_cross_action_scope(self):
        draft,items=self.v2();draft=self.save_plan(draft,self.plan(draft,items))
        self.assertEqual(draft['questionnaire']['resolved_count'],0)
        self.assertFalse(draft['form']['checks'])
        payload=self.group_payload(draft,'G6.availability')
        saved=self.group_confirm(draft,'G6.availability',payload)
        self.assertEqual(saved['questionnaire']['resolved_count'],126)
        self.assertEqual(len(saved['confirmation_history']),0)
        self.assertEqual(len(saved['group_confirmation_history']),1)
        self.assertEqual(self.group_confirm(saved,'G6.availability',payload),saved)
        self.group_confirm(saved,'G6.availability',{**payload,'decision_bundle_hash':'0'*64},409)
        self.edit(saved,[],request_id=payload['request_id'],status=409)
        changed_plan=self.plan(saved,items);changed_plan['decisions'][0]['answer']=author_answer('修改后的明确候选，不复活旧凭据。')
        changed=self.save_plan(saved,changed_plan)
        replay=self.group_confirm(changed,'G6.availability',payload)
        self.assertTrue(any(r['status']=='stale' for r in replay['questionnaire']['questions']))
        self.assertEqual(len(replay['group_confirmation_history']),1)

    def test_t05_t06_t22_precise_exception_dependency_and_unknown_legacy_boundary(self):
        draft,items=self.v2();plan=self.plan(draft,items);draft=self.group_confirm(self.save_plan(draft,plan),'G6.availability')
        missing=[r for r in draft['questionnaire']['questions'] if r['template_id']=='G6.missing']
        independent,dependent=missing[:2];parent=independent['decision_ref']
        for row,depends in [(independent,[]),(dependent,[parent])]:
            draft=self.edit(draft,[dict(action='answer',question_id=row['question_id'],answer=author_answer('本格独立例外：'+('引用共用参数' if depends else '不引用共用参数')),
                dependencies_complete=True,dependency_decision_ids=depends)])
            group=next(v for v in draft['questionnaire']['groups'] if v['group_id']=='G6.availability')
            self.assertNotIn(row['question_id'],{m['question_id'] for m in group['members']})
            self.assertIn(row['question_id'],{m['question_id'] for m in group['exceptions']})
            current=next(r for r in draft['questionnaire']['questions'] if r['question_id']==row['question_id'])
            response=self.client().post(self.path(draft)+'/questions/'+row['question_id']+'/confirm',json=self.confirm_payload(draft,current))
            self.assertEqual(response.status_code,200,response.text);draft=response.json()['data']
        # Unknown prose in the same aspect stays conservative.
        draft=self.answer(draft,'G1.unit','旧自由文字可能引用缺口处理。');draft=self.confirm(draft,'G1.unit')
        plan=self.plan(draft,items);plan['group']['members']=[m for m in plan['group']['members'] if m['question_id'] not in {independent['question_id'],dependent['question_id']}]
        next(d for d in plan['decisions'] if d['decision_id']==parent)['answer']=author_answer('共用处理更新，独立例外不应被覆写。')
        changed=self.save_plan(draft,plan)
        rows={r['question_id']:r for r in changed['questionnaire']['questions']}
        self.assertEqual(rows[independent['question_id']]['status'],'confirmed_author')
        self.assertEqual(rows[dependent['question_id']]['status'],'stale')
        self.assertEqual(self.question(changed,'G1.unit')['status'],'stale')
        self.assertIn('本格独立例外：引用共用参数',rows[dependent['question_id']]['answer']['text'])
        changed=self.edit(changed,[dict(action='answer',question_id=independent['question_id'],answer=DraftAnswer().model_dump(),dependencies_complete=True)])
        row=next(r for r in changed['questionnaire']['questions'] if r['question_id']==independent['question_id'])
        self.assertIsNone(row['decision_ref']);self.assertNotIn(row['status'],q.RESOLVED)

    def test_t12_t17_t19_rejection_cas_and_atomic_rollback(self):
        draft,items=self.v2();draft=self.save_plan(draft,self.plan(draft,items));payload=self.group_payload(draft,'G6.availability')
        self.group_confirm(draft,'G6.availability',{**payload,'family_id':'G1.task'},422)
        self.assertEqual(self.client(user=self.other,role='admin').post(self.path(draft)+'/question-groups/G6.availability/confirm',json=payload).status_code,404)
        barrier=Barrier(2)
        def worker():
            body={**payload,'request_id':str(uuid4())};barrier.wait()
            return self.client().post(self.path(draft)+'/question-groups/G6.availability/confirm',json=body).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:self.assertEqual(sorted(pool.map(lambda _:worker(),range(2))),[200,409])
        saved=self.client().get(self.path(draft)).json()['data'];self.assertEqual(len(saved['group_confirmation_history']),1)
        plan=self.plan(saved,items);plan['decisions'][0]['answer']=author_answer('需要重新确认的修改。');candidate=self.save_plan(saved,plan)
        original=forms.question_project
        def fail(conn,row,**kwargs):
            if row['revision']>candidate['revision']:raise RuntimeError('synthetic post-write failure')
            return original(conn,row,**kwargs)
        with self.assertRaisesRegex(RuntimeError,'post-write'):
            with self.connection() as conn,patch.object(forms,'question_project',side_effect=fail):
                forms.confirm_question_group(conn,form_draft_id=candidate['form_draft_id'],group_id='G6.availability',payload=self.group_payload(candidate,'G6.availability'),user_id=self.owner)
        self.assertEqual(self.client().get(self.path(draft)).json()['data'],candidate)
        # A later invalid member must roll back the earlier valid members.
        plan=self.plan(candidate,items);plan['decisions'][-1]['answer']=DraftAnswer().model_dump()
        candidate=self.save_plan(candidate,plan);before=self.state(candidate)
        self.group_confirm(candidate,'G6.availability',status=422)
        self.assertEqual(self.state(candidate),before)

    def test_t16_group_source_attestation_acl_history_and_stale_retry(self):
        draft,file_id,clause,context=self.sourced()
        draft=self.edit(draft,[dict(action='upgrade_groups')])
        row=self.question(draft,'G1.unit');answer=deepcopy(row['answer']);answer['sources'][0]['context_checked']=False
        decision=dict(decision_id=str(uuid4()),template_id='G1.unit',answer=answer,dependency_decision_ids=[],dependencies_complete=True,empty_inventory_kinds=[])
        plan=dict(action='save_group',group=dict(group_id='G1.task',family_id='G1.task',members=[dict(question_id=row['question_id'],decision_id=decision['decision_id'],
            replaces_resolution_ref=row['resolution_ref'],replace_independent=True)]),decisions=[decision])
        draft=self.edit(draft,[plan]);group=next(v for v in draft['questionnaire']['groups'] if v['group_id']=='G1.task')
        self.assertIn(context,json.dumps(group['source_contexts'],ensure_ascii=False))
        payload=self.group_payload(draft,'G1.task');bad={**payload,'source_context_attestations':{}}
        self.group_confirm(draft,'G1.task',bad,409)
        saved=self.group_confirm(draft,'G1.task',payload)
        self.assertEqual(self.question(saved,'G1.unit')['status'],'confirmed_source')
        keep_old_form_freeze(self)
        readable=self.client().get(self.path(saved))
        self.assertEqual(readable.status_code,200,readable.text)
        self.assertTrue(readable.json()['data']['legacy_authoring_read_only'])
        self.assertIn(clause,readable.text)
        self.assertIn(context,readable.text)
        with self.connection() as conn:conn.execute("UPDATE files SET owner_user_id=%s,visibility_scope='user' WHERE file_id=%s",(self.other,file_id))
        withdrawn=self.client().get(self.path(saved))
        self.assertEqual(withdrawn.status_code,200,withdrawn.text)
        self.assertTrue(withdrawn.json()['data']['legacy_authoring_read_only'])
        self.assertNotIn(clause,withdrawn.text)
        self.assertNotIn(context,withdrawn.text)
        lift_old_form_freeze(self)
        redacted=self.client().get(self.path(draft)).json()['data']
        self.assertNotIn(clause,json.dumps(redacted,ensure_ascii=False));self.assertNotIn(context,json.dumps(redacted,ensure_ascii=False))
        self.assertTrue(self.question(redacted,'G1.unit')['source_unavailable'])
        replay=self.group_confirm(redacted,'G1.task',payload)
        self.assertNotIn(clause,json.dumps(replay,ensure_ascii=False));self.assertEqual(self.question(replay,'G1.unit')['status'],'stale')
        # An explicitly authored replacement remains writable after removing the unreadable binding.
        decision['answer']=author_answer('来源撤回后的独立作者规定，仅用于合成工程核对。')
        plan['decisions']=[decision];plan['group']['members'][0]['replaces_resolution_ref']=self.question(replay,'G1.unit')['resolution_ref']
        replacement=self.edit(replay,[plan],form={**replay['form'],'basis_file_ids':[]})
        replacement=self.group_confirm(replacement,'G1.task')
        self.assertEqual(self.question(replacement,'G1.unit')['status'],'confirmed_author')
        self.assertNotIn(clause,json.dumps(replacement,ensure_ascii=False));self.assertNotIn(context,json.dumps(replacement,ensure_ascii=False))

    def test_t24_t26_old_direct_receipt_upgrades_without_fake_group_and_output_requires_readback(self):
        old_draft=self.confirm(self.answer(self.registered(),'G1.unit'),'G1.unit');history=deepcopy(old_draft['confirmation_history'])
        upgraded=self.edit(old_draft,[dict(action='upgrade_groups')])
        self.assertEqual(upgraded['confirmation_history'],history);self.assertEqual(upgraded['group_confirmation_history'],[])
        self.assertEqual(self.question(upgraded,'G1.unit')['status'],'confirmed_author')
        self.assertEqual(upgraded['questionnaire']['confirmation_count'],0)
        self.assertEqual(upgraded['questionnaire']['legacy_confirmation_receipt_count'],1)
        response=self.client().post(self.path(upgraded)+'/shape-confirm',json=dict(expected_revision=upgraded['revision'],shape=dict(kind='row',show='all',fields=[dict(key='x',label='内容',type='text')])))
        self.assertEqual(response.status_code,422);self.assertIn('output_readback_required',response.text)

    def test_explicit_scope_revision_keeps_old_denominator_until_approval(self):
        draft,items=self.v2();draft=self.group_confirm(self.save_plan(draft,self.plan(draft,items)),'G6.availability')
        old_ids={r['question_id'] for r in draft['questionnaire']['questions']}
        field=deepcopy(items['quantity']);field['scenario_ids']=[items['inside']['id']]
        row={**field,'scope':dict(state='selected',reason='',impact='')}
        proposed=self.edit(draft,[dict(action='request_item_update',registration_row=row,reason='合成作者明确将本字段仅关联当前选中情形，保留原范围直至本次核对。')])
        self.assertTrue(old_ids<={r['question_id'] for r in proposed['questionnaire']['questions']})
        scope=next(r for r in proposed['questionnaire']['questions'] if r['template_id'].startswith('scope.'))
        saved=self.confirm(proposed,scope['template_id'])
        self.assertEqual(next(i for i in saved['registered_items'] if i['id']==field['id'])['scenario_ids'],field['scenario_ids'])
        self.assertEqual(len(self.state(saved)['scope_change_history']),1)
        self.assertTrue(all(r['status']=='stale' for r in saved['questionnaire']['questions'] if r['template_id']=='G6.missing' and field['id'] in r['bindings']))
        self.assertTrue(all(r['status']=='confirmed_author' for r in saved['questionnaire']['questions'] if r['template_id']=='G6.missing' and items['rate']['id'] in r['bindings']))

    def test_group_source_version_writer_waits_and_then_expires_members(self):
        draft,file_id,_,_=self.sourced();draft=self.edit(draft,[dict(action='upgrade_groups')])
        row=self.question(draft,'G1.unit');answer=deepcopy(row['answer']);answer['sources'][0]['context_checked']=False
        decision=dict(decision_id=str(uuid4()),template_id='G1.unit',answer=answer,dependency_decision_ids=[],dependencies_complete=True,empty_inventory_kinds=[])
        draft=self.edit(draft,[dict(action='save_group',group=dict(group_id='G1.task',family_id='G1.task',members=[dict(question_id=row['question_id'],decision_id=decision['decision_id'],replaces_resolution_ref=row['resolution_ref'],replace_independent=True)]),decisions=[decision])])
        pinned,release,started=Event(),Event(),Event();original=forms._question_sources
        def hold(conn,row,**kwargs):
            result=original(conn,row,**kwargs)
            if kwargs.get('lock') and not pinned.is_set():
                pinned.set()
                if not release.wait(5):raise AssertionError('source lock test timed out')
            return result
        def writer():
            with self.connection() as conn:
                started.set();conn.execute("UPDATE kb_chunks SET chunk_text=chunk_text||'合成新版本' WHERE doc_id=(SELECT doc_id FROM kb_documents WHERE source_file_id=%s)",(file_id,))
        with ThreadPoolExecutor(max_workers=2) as pool,patch.object(forms,'_question_sources',side_effect=hold):
            confirming=pool.submit(lambda:self.group_confirm(draft,'G1.task'))
            self.assertTrue(pinned.wait(5));updating=pool.submit(writer);self.assertTrue(started.wait(5));time.sleep(.1)
            self.assertFalse(updating.done());release.set();confirming.result(timeout=20);updating.result(timeout=20)
        stale=self.client().get(self.path(draft)).json()['data'];self.assertEqual(self.question(stale,'G1.unit')['status'],'stale')
        self.group_confirm(stale,'G1.task',status=409)

    def test_t29_v2_model_runtime_and_owner_guards_still_fail_before_calls(self):
        draft,_=self.v2()
        for endpoint,payload in [('prepare',dict(expected_revision=draft['revision'])),
            ('generate',dict(expected_revision=draft['revision'],prepared_hash='x',checks_review_hash='x')),
            ('requirement-review',dict(expected_revision=draft['revision'])),('shape-proposal',dict(expected_revision=draft['revision'])),
            ('trial-diagnose',dict(run_id='synthetic',kind='other',text='示意')),
            ('analyses',dict(expected_revision=draft['revision'],request_id='synthetic',mode='ability'))]:
            # requirement-review, shape-proposal, the old diagnosis body and analyses retired with the old form (batch 3).
            self.assertIn(self.client().post(self.path(draft)+'/'+endpoint,json=payload).status_code,(404,409,422))
        self.assertEqual(self.client(role='viewer').post(self.path(draft)+'/complete',json=dict(expected_revision=draft['revision'],request_id='guest',readback_hash=draft['questionnaire']['readback_hash'])).status_code,403)
        for spy in self.model_spies:spy.assert_not_called()

    def test_registered_parameter_dependency_is_host_enforced_and_member_specific(self):
        draft,items=self.v2();condition=self.plan(draft,items,family='G2.conditions');parameter=self.plan(draft,items,family='G7.parameters')
        draft=self.save_plan(draft,condition);self.group_confirm(draft,'G2.conditions',status=422)
        draft=self.group_confirm(self.save_plan(draft,parameter),'G7.parameters')
        plans=fixture['package']('ppi',draft['form_draft_id'],self.state(draft),items)
        for candidate in (p for p in plans if p['group']['group_id']=='G2.conditions'):
            draft=self.group_confirm(self.save_plan(draft,candidate),'G2.conditions')
        parameter=self.plan(draft,items,family='G7.parameters')
        next(d for d in parameter['decisions'] if d['template_id']=='G7.value')['answer']=author_answer('本合成参数口径更新，不填默认业务值。')
        changed=self.save_plan(draft,parameter)
        linked=[r for r in changed['questionnaire']['questions'] if r['family_id']=='G2.conditions' and items['threshold']['id'] in r['bindings']]
        other=[r for r in changed['questionnaire']['questions'] if r['family_id']=='G2.conditions' and items['single']['id'] in r['bindings']]
        self.assertTrue(all(r['status']=='stale' for r in linked));self.assertTrue(all(r['status']=='confirmed_author' for r in other))
        state=self.state(changed)
        self.assertTrue(all(state['shared_decisions'][m['decision_id']]['dependencies_complete'] for group in state['group_confirmations'] if group['family_id']=='G2.conditions' for m in group['members']))

    def test_t28_two_full_synthetic_packages_real_roundtrip_and_revision(self):
        evidence=[]
        for name,n,expected in [('ppi',696,36),('lab',578,38)]:
            source_draft,file_id,clause,context=self.sourced() if name=='ppi' else (None,None,None,None)
            draft,items=self.v2(name,basis=[file_id] if file_id else []);initial_ids={r['question_id'] for r in draft['questionnaire']['questions']}
            plans=fixture['package'](name,draft['form_draft_id'],self.state(draft),items)
            if file_id:
                decision=next(d for plan in plans if plan['group']['group_id']=='G3.provenance' for d in plan['decisions'] if d['template_id']=='G3.locator')
                decision['answer']=deepcopy(self.question(source_draft,'G1.unit')['answer'])
                decision['answer']['sources'][0]['context_checked']=False
            self.assertEqual(len(plans),expected)
            by_group={};by_answers={};counts=0
            for plan in plans:
                draft=self.save_plan(draft,plan);gid=plan['group']['group_id']
                if gid=='G8.shape':
                    response=self.client().post(self.path(draft)+'/shape-confirm',json=dict(expected_revision=draft['revision'],
                        shape=dict(kind='row',show='all',fields=[dict(key='content',label='合成内容',type='text')]),group_confirmation=self.group_payload(draft,gid)))
                    self.assertEqual(response.status_code,200,response.text);draft=response.json()['data']
                else:draft=self.group_confirm(draft,gid)
                counts+=1;by_group[gid[:2]]=by_group.get(gid[:2],0)+1
            self.assertTrue(draft['questionnaire']['requirements_complete'])
            self.assertEqual(draft['questionnaire']['total'],n);self.assertEqual(draft['questionnaire']['resolved_count'],n)
            self.assertEqual({r['question_id'] for r in draft['questionnaire']['questions']},initial_ids)
            self.assertEqual(draft['questionnaire']['confirmation_count'],counts)
            self.assertEqual(len(draft['confirmation_history']),0)
            self.assertEqual(len(draft['group_confirmation_history']),expected)
            state=self.state(draft);receipts=g.receipts(state)
            for group in g.FAMILIES:
                dids={receipts[r['question_id']]['decision_id'] for r in draft['questionnaire']['questions'] if r['template_id'] in group['template_ids']}
                by_answers[group['group']]=by_answers.get(group['group'],0)+len(dids)
            self.assertEqual(sum(by_answers.values()),draft['questionnaire']['independent_answer_count'])
            payload=dict(expected_revision=draft['revision'],request_id=str(uuid4()),readback_hash=draft['questionnaire']['readback_hash'])
            with patch('app.services.authoring_runtime_bridge.project_bridge',
                       side_effect=AssertionError('v2 questionnaire must not enter the light bridge')) as bridge:
                response=self.client().post(self.path(draft)+'/complete',json=payload)
                self.assertEqual(response.status_code,200,response.text)
                draft=response.json()['data']
                bridge.assert_not_called()
            self.assertNotIn('runtime_bridge',draft)
            self.assertEqual(len(draft['authoring_checkpoint']['resolution_map']),n)
            if file_id:self.assertEqual(len(draft['authoring_checkpoint']['source_bindings']),1)
            reopened=self.client().get(self.path(draft)).json()['data'];self.assertEqual(reopened,draft)
            evidence.append(dict(kind=name,content_confirmations=counts,complete_saves=1,independent_answers=sum(by_answers.values()),
                by_group_confirmations=by_group,by_group_answers=by_answers,total=n,resolved_count=n,
                resolution_map=draft['authoring_checkpoint']['resolution_map'],body_hash=draft['questionnaire']['body_hash'],
                adopted_body=draft['questionnaire']['sections'],decision_catalog=list(state['shared_decisions'].values()),
                group_receipts=deepcopy(state['group_confirmations']),
                full_roundtrip=True,clinical_validation=False))
            change=self.plan(draft,items,name);changed=next(d for d in change['decisions'] if d['template_id']=='G6.unread')
            changed['answer']=author_answer('共用未读完说明修订：只说明未读范围，其他缺口与独立记录保持原义。')
            change['group']['members']=[m for m in change['group']['members'] if m['decision_id']==changed['decision_id']]
            candidate=self.save_plan(draft,change)
            self.assertIsNone(candidate['authoring_checkpoint']);self.assertEqual(self.question(candidate,'G6.missing')['status'],'confirmed_author')
            revised=self.group_confirm(candidate,'G6.availability')
            self.assertTrue(revised['questionnaire']['requirements_complete'])
            self.assertEqual(revised['questionnaire']['confirmation_count'],expected+1)
            retry_payload=dict(expected_revision=revised['revision'],request_id=str(uuid4()),readback_hash=revised['questionnaire']['readback_hash'])
            response=self.client().post(self.path(revised)+'/complete',json=retry_payload);self.assertEqual(response.status_code,200,response.text)
            final=response.json()['data'];self.assertEqual(len(final['authoring_checkpoints']),2)
            self.assertFalse(final['authoring_checkpoints'][0]['valid']);self.assertTrue(final['authoring_checkpoints'][1]['valid'])
            self.assertEqual(self.client().get(self.path(final)).json()['data'],final)
            if file_id:
                with self.connection() as conn:conn.execute("UPDATE files SET owner_user_id=%s,visibility_scope='user' WHERE file_id=%s",(self.other,file_id))
                withdrawn=self.client().get(self.path(final)).json()['data']
                self.assertIsNone(withdrawn['authoring_checkpoint'])
                self.assertNotIn(clause,json.dumps(withdrawn,ensure_ascii=False));self.assertNotIn(context,json.dumps(withdrawn,ensure_ascii=False))
            evidence[-1]['revision_content_confirmations']=expected+1
            with self.connection() as conn:
                for table in ('skills','skill_versions','authoring_drafts','general_runs'):
                    self.assertEqual(conn.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n'],0)
                self.assertEqual(forms._owned(conn,draft['form_draft_id'],self.owner)['generation_json']['generations'],[])
        for spy in self.model_spies:spy.assert_not_called()
        # Evidence refresh is an explicit opt-in; ordinary tests never rewrite
        # a reviewed, committed artifact in the checkout.
        import os
        if os.environ.get('B1_BURDEN_EVIDENCE_PATH'):
            Path(os.environ['B1_BURDEN_EVIDENCE_PATH']).write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
