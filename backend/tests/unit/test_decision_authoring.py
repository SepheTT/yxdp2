"""PR4a: exact-route fake model + real isolated form CAS, no real model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from tests.unit import test_authoring_form_compile_pg as harness
from tests.unit.test_authoring_assist_service import FakeClient
from app.schemas.authoring_form import AuthoringFormInput, DecisionQuestion
from app.schemas.decision import Decision
from app.schemas.decision_authoring import CalculateRequest
from app.services import decision_authoring_service as service
from app.services import authoring_form_service as forms
from app.services.decision_rules import validate

STANDARD = '本院评分标准：总分达到70分为通过，不足70分为不通过，资料不足待人工判断。'


def rules(overlap=False):
    basis = dict(quote=STANDARD)
    compare = lambda op, v: dict(op=op, left=dict(ref='score'), right=dict(literal=v))
    return dict(schema_version='decision/v1', title='本院评分',
        inputs=[dict(id='score', label='总分', instruction='填写已核对的总分', type='number',
                     domain=dict(min=0, max=100), group='评分资料', basis=basis)],
        calculations=[], checks=[], manual=[], conclusion=dict(label='建议',mode='disjoint',unmatched='manual',
            options=[dict(id='yes',label='通过'),dict(id='no',label='不通过')], rows=[
                dict(id='low',label='较低分数',when=compare('lte' if overlap else 'lt',70),result='no',basis=basis),
                dict(id='high',label='较高分数',when=compare('gte',70),result='yes',basis=basis)]))


class DecisionAuthoringTests(unittest.TestCase):
    setUpClass = classmethod(harness.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(harness.FormCompilePGTests.tearDownClass.__func__)
    connection = harness.FormCompilePGTests.connection
    setUp = harness.FormCompilePGTests.setUp
    create = harness.FormCompilePGTests.create

    def draft(self, created=None, output=None, **kwargs):
        if created is None:
            created = self.create()
        # Existing local-edit/lifecycle fixtures exercise PR1 output handling directly;
        # background outline/part execution has its own end-to-end tests below.
        from app.schemas.decision_authoring import DraftOutput
        with self.connection() as conn:
            out, error = service._call(conn, DraftOutput, dict(author_text='用户能力', standard_text=STANDARD),
                user_id=self.user, task='draft', llm_client=kwargs.pop('llm_client', None) or FakeClient(output or dict(decision=rules(),questions=[])))
            if not out:
                return dict(status='failed')
            form = forms.get_form(conn, form_draft_id=created['form_draft_id'], user_id=self.user)['form']
            questions, _ = service.finish_questions(Decision.model_validate(out['decision']), out['questions'], AuthoringFormInput.model_validate(form))
            saved = service.save(conn, form_draft_id=created['form_draft_id'], expected_revision=created['revision'],
                decision=Decision.model_validate(out['decision']), questions=questions, user_id=self.user, is_admin=True)
            return dict(status='done', draft=saved)

    def test_identify_on_existing_exact_route_and_filter_invented_sources(self):
        created=self.create()
        client=FakeClient(dict(has_fixed_rules=True,reason='有固定评分范围',source_file_ids=['invented']))
        with self.connection() as conn, patch.object(service.assistant,'match_documents',return_value=[]):
            result=service.identify(conn,form_draft_id=created['form_draft_id'],expected_revision=0,user_id=self.user,llm_client=client)
            self.assertTrue(result['has_fixed_rules'])
            self.assertEqual(result['source_file_ids'],[])
            self.assertEqual(client.contexts[0]['object_type'],'identify')
            self.assertEqual(forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)['revision'],0)
        with self.connection() as conn, patch.object(service.assistant,'match_documents',return_value=[]):
            result=service.identify(conn,form_draft_id=created['form_draft_id'],expected_revision=0,user_id=self.user,
                llm_client=FakeClient(dict(has_fixed_rules=False,reason='只是归纳材料',source_file_ids=[])))
            self.assertFalse(result['has_fixed_rules'])

    def test_identify_not_needed_records_author_choice_without_model_on_this_revision(self):
        created=self.create();client=FakeClient(dict(has_fixed_rules=True,reason='结论三选一',source_file_ids=[]))
        with self.connection() as conn:
            result=service.identify(conn,form_draft_id=created['form_draft_id'],expected_revision=0,user_id=self.user,
                llm_client=client,not_needed=True)
            self.assertEqual(client.contexts,[])
            self.assertFalse(result['has_fixed_rules'])
            self.assertTrue(result['author_declined'])
            stored=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            self.assertEqual(stored['revision'],0)
            self.assertEqual(stored['assist']['decision_identification']['revision'],0)
            self.assertTrue(stored['assist']['decision_identification']['author_declined'])
            with self.assertRaises(forms.AuthoringFormError) as error:
                service.identify(conn,form_draft_id=created['form_draft_id'],expected_revision=1,user_id=self.user,not_needed=True)
            self.assertEqual(error.exception.status_code,409)

    def test_cancel_proposal_persists_without_changing_rules_and_checks_revision(self):
        saved=self.draft()['draft'];node=deepcopy(saved['form']['decision']['inputs'][0]);node['instruction']='只填核对过的分值'
        with self.connection() as conn:
            service.proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,target_id='score',
                instruction='只填核对过的分值',user_id=self.user,llm_client=FakeClient(dict(node=node)))
            with self.assertRaises(forms.AuthoringFormError) as error:
                service.cancel_proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=0,user_id=self.user)
            self.assertEqual(error.exception.status_code,409)
            conn.rollback()
            self.assertIn('decision_proposal',forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)['assist'])
            result=service.cancel_proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,user_id=self.user)
            self.assertEqual(result['revision'],1);self.assertNotIn('decision_proposal',result['assist'])
            self.assertEqual(result['form']['decision'],saved['form']['decision'])
        with self.connection() as conn:
            reread=forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)
            self.assertNotIn('decision_proposal',reread['assist'])

    def test_applied_answer_clears_old_proposal_and_returns_fresh_question_counts(self):
        saved=self.draft()['draft']
        with self.connection() as conn:
            service.remember(conn,form_draft_id=saved['form_draft_id'],user_id=self.user,revision=1,
                key='decision_proposal',value=dict(revision=1,instruction='旧建议'))
            q=next(q for q in saved['form']['questions'] if q['id']=='missing_global_policy')
            result=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,question_id=q['id'],
                answer='待人工判断',user_id=self.user)
            self.assertEqual(result['status'],'applied');self.assertEqual(result['draft']['revision'],2)
            self.assertEqual(next(q for q in result['draft']['form']['questions'] if q['id']=='missing_global_policy')['status'],'answered')
            self.assertNotIn('decision_proposal',result['draft']['assist'])
            self.assertNotIn('decision_proposal',forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)['assist'])

    def test_business_boundaries_remain_unanswered_and_block_confirmation(self):
        result=self.draft(output=dict(decision=rules(True),questions=[]))
        self.assertEqual(result['status'],'done')
        saved=result['draft'];self.assertEqual(saved['revision'],1)
        self.assertFalse(saved['decision_validation']['valid'])
        pending=saved['form']['questions']
        self.assertTrue(any(q['id'].startswith('boundary_') for q in pending))
        self.assertTrue(any(q['id']=='missing_global_policy' for q in pending))
        self.assertTrue(all(q['status']=='open' and len(q['options'])>=2 for q in pending))
        with self.connection() as conn:
            with self.assertRaises(forms.AuthoringFormError):
                forms.confirm_decision(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,rules_hash=saved['decision_hash'],user_id=self.user)

    def test_format_retry_and_failure_preserve_author_input(self):
        created=self.create()
        fake=FakeClient(ValueError('bad format'),dict(decision=rules(),questions=[]))
        with self.connection() as conn:
            out=self.draft(created, llm_client=fake)
            self.assertEqual(out['status'],'done')
            self.assertIn('previous_format_error',fake.contexts[1])
        created=self.create()
        with self.connection() as conn:
            with patch.object(service, '_submit_draft', side_effect=lambda args, progress, client: service.run_draft(conn,args,progress,llm_client=client)):
                service.draft(conn,form_draft_id=created['form_draft_id'],expected_revision=0,source='text',file_ids=[],text=STANDARD,user_id=self.user,llm_client=FakeClient({},{}))
            saved=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            self.assertEqual(saved['assist']['decision_draft']['text'],STANDARD)
            self.assertEqual(saved['revision'],0)
            self.assertNotIn('decision',saved['form'])

    def test_fabricated_basis_is_retried_then_rejected(self):
        created=self.create();bad=rules();bad['inputs'][0]['basis']['quote']='编造的原文'
        fake=FakeClient(dict(decision=bad,questions=[]),dict(decision=bad,questions=[]))
        with self.connection() as conn:
            out=self.draft(created, llm_client=fake)
            self.assertEqual(out['status'],'failed');self.assertEqual(len(fake.contexts),2)

    def test_local_change_is_proposal_only_and_rejects_unrelated_changes(self):
        saved=self.draft()['draft'];after=deepcopy(saved['form']['decision']);after['inputs'][0]['instruction']='只填医院确认的总分'
        with self.connection() as conn:
            out=service.proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,target_id='score',instruction='只填医院确认的总分',user_id=self.user,llm_client=FakeClient(dict(node=after['inputs'][0])))
            self.assertEqual(out['status'],'done');self.assertIn('只填医院确认的总分',out['after'])
            current=forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)
            self.assertEqual(current['revision'],1)
            self.assertNotEqual(current['form']['decision']['inputs'][0]['instruction'],after['inputs'][0]['instruction'])
            after['inputs'][0]['id']='another_part'
            with self.assertRaisesRegex(forms.AuthoringFormError,'超出'):
                service.proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,target_id='score',instruction='改总分',user_id=self.user,llm_client=FakeClient(dict(node=after['inputs'][0])))

    def test_deterministic_answer_applies_and_free_answer_requires_confirmation(self):
        saved=self.draft()['draft']
        with self.connection() as conn:
            out=service.answer(conn,form_draft_id=saved['form_draft_id'],question_id='missing_global_policy',expected_revision=1,answer='待人工判断',user_id=self.user)
            self.assertEqual(out['status'],'applied');saved=out['draft'];self.assertEqual(saved['revision'],2)
            self.assertEqual(saved['form']['questions'][0]['status'],'answered')
            for chapter in saved['decision_chapters']:
                saved=forms.review_decision_chapter(conn,form_draft_id=saved['form_draft_id'],expected_revision=saved['revision'],user_id=self.user,
                    chapter_id=chapter['id'],content_hash=chapter['content_hash'],reviewed=True)
            confirmed=forms.confirm_decision(conn,form_draft_id=saved['form_draft_id'],expected_revision=saved['revision'],rules_hash=saved['decision_hash'],user_id=self.user)
            self.assertTrue(confirmed['decision_confirmed'])
            after=deepcopy(saved['form']['decision']);after['inputs'][0]['label']='医院总分'
            proposed=service.answer(conn,form_draft_id=saved['form_draft_id'],question_id='missing_global_policy',expected_revision=confirmed['revision'],answer='名称改为医院总分',user_id=self.user,llm_client=FakeClient(dict(node=after['inputs'][0])))
            self.assertEqual(proposed['status'],'done')
            applied=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=confirmed['revision'],decision=Decision.model_validate(proposed['decision']),
                questions=[DecisionQuestion.model_validate(q) for q in saved['form']['questions']],user_id=self.user)
            self.assertFalse(applied['decision_confirmed']);self.assertIn('score',applied['assist']['decision_edited_ids'])
            with self.assertRaises(forms.AuthoringFormError) as caught:
                service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=3,decision=Decision.model_validate(after),questions=[],user_id=self.user)
            self.assertEqual(caught.exception.status_code,409)

    def test_keeping_rules_answers_without_model_or_proposal(self):
        saved=self.draft()['draft']
        q=DecisionQuestion(id='keep',rule_id='conclusion',topic='score_thresholds',question='是否维持？',
            quote='',options=['维持原样','另行说明'])
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                decision=Decision.model_validate(saved['form']['decision']),questions=[q],user_id=self.user)
            with patch.object(service,'_call',side_effect=AssertionError('must not call model')):
                result=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,
                    question_id='keep',answer='维持原样',user_id=self.user)
            self.assertEqual(result['status'],'applied')
            self.assertEqual(result['draft']['form']['questions'][0]['status'],'answered')
            self.assertEqual(result['draft']['decision_hash'],saved['decision_hash'])
            self.assertNotIn('decision_proposal',result['draft']['assist'])

    def test_unchanged_model_answer_requires_confirmation_and_can_be_cancelled(self):
        saved=self.draft()['draft']
        q=DecisionQuestion(id='confirm',rule_id='score',question='核对输入',quote='',options=['确认医院总分','另行说明'])
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                decision=Decision.model_validate(saved['form']['decision']),questions=[q],user_id=self.user)
            result=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,
                question_id='confirm',answer='确认医院总分',user_id=self.user,
                llm_client=FakeClient(dict(node=saved['form']['decision']['inputs'][0])))
            self.assertEqual(result['status'],'done');self.assertTrue(result['unchanged'])
            self.assertEqual(result['before'],result['after']);self.assertTrue(result['before'])
            pending=forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)
            self.assertEqual(pending['revision'],2)
            self.assertEqual(pending['form']['questions'][0]['status'],'open')
            self.assertTrue(pending['assist']['decision_proposal']['unchanged'])
            cancelled=service.cancel_proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,user_id=self.user)
            self.assertEqual(cancelled['form']['questions'][0]['status'],'open')
            self.assertEqual(cancelled['decision_hash'],saved['decision_hash'])
            self.assertNotIn('decision_proposal',cancelled['assist'])

    def test_answer_that_only_rewrites_basis_is_proposed_and_confirmed_without_rule_changes(self):
        # Real qwen3.8-27b: answering a boundary question replaced every row's quote with the answer text.
        saved=self.draft()['draft']
        q=DecisionQuestion(id='confirm',rule_id='score',question='核对输入',quote='',options=['确认医院总分','另行说明'])
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                decision=Decision.model_validate(saved['form']['decision']),questions=[q],user_id=self.user)
            node=deepcopy(saved['form']['decision']['inputs'][0]);node['basis']=dict(author_text='确认医院总分')
            result=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,
                question_id='confirm',answer='确认医院总分',user_id=self.user,llm_client=FakeClient(dict(node=node)))
            self.assertEqual(result['status'],'done');self.assertTrue(result['unchanged'])
            self.assertEqual(result['decision'],saved['form']['decision'])
            accepted=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,
                decision=Decision.model_validate(result['decision']),
                questions=[q.model_copy(update=dict(status='answered',answer=result['instruction']))],user_id=self.user)
            self.assertEqual(accepted['decision_hash'],saved['decision_hash'])
            self.assertEqual(accepted['form']['questions'][0]['answer'],'确认医院总分')
            self.assertEqual(accepted['form']['questions'][0]['status'],'answered')
            self.assertNotIn('decision_proposal',accepted['assist'])

    def test_answer_changing_rules_cannot_rewrite_existing_basis(self):
        saved=self.draft()['draft']
        q=DecisionQuestion(id='confirm',rule_id='score',question='核对输入',quote='',options=['改名为医院总分','另行说明'])
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                decision=Decision.model_validate(saved['form']['decision']),questions=[q],user_id=self.user)
            original=deepcopy(saved['form']['decision']['inputs'][0].get('basis'))
            node=deepcopy(saved['form']['decision']['inputs'][0]);node['label']='医院总分';node['basis']=dict(author_text='改名为医院总分')
            result=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,
                question_id='confirm',answer='改名为医院总分',user_id=self.user,llm_client=FakeClient(dict(node=node)))
            self.assertEqual(result['status'],'done')
            changed=result['decision']['inputs'][0]
            self.assertEqual(changed['label'],'医院总分')
            self.assertEqual(changed.get('basis'),original)

    def test_blocking_question_disappears_only_when_its_cause_is_fixed(self):
        saved=self.draft(output=dict(decision=rules(True),questions=[]))['draft']
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,decision=Decision.model_validate(rules()),
                questions=[DecisionQuestion.model_validate(q) for q in saved['form']['questions']],user_id=self.user)
        self.assertTrue(saved['decision_validation']['valid'])
        self.assertFalse(any(q['id'].startswith('boundary_') for q in saved['form']['questions']))


    def test_grouped_question_changes_all_targets_in_one_reviewable_proposal(self):
        saved=self.draft()['draft'];decision=deepcopy(saved['form']['decision'])
        second=deepcopy(decision['inputs'][0]);second.update(id='second_score',label='第二项总分')
        decision['inputs'].append(second)
        question=DecisionQuestion(id='shared_time',rule_id='score',related_rule_ids=['second_score'],
            topic='same_rule',question='两项采用同一时刻吗？',quote='本院标准',options=['统一','分别确认'])
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                decision=Decision.model_validate(decision),questions=[question],user_id=self.user)
        class GroupClient:
            def __init__(inner):inner.targets=[]
            def call_structured_exact(inner,**kwargs):
                c=kwargs['context'];node=deepcopy(c['target']);inner.targets.append(node['id'])
                node['instruction']='统一按医院核对的时刻填写'
                return dict(node=node),{}
        client=GroupClient()
        with self.connection() as conn:
            out=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=2,
                question_id='shared_time',answer='统一按医院核对的时刻填写',user_id=self.user,llm_client=client)
            current=forms.get_form(conn,form_draft_id=saved['form_draft_id'],user_id=self.user)
        self.assertEqual(out['status'],'done');self.assertEqual(client.targets,['score','second_score'])
        self.assertEqual(current['revision'],2) # Still a proposal, not silently applied.
        self.assertTrue(all(n['instruction']=='统一按医院核对的时刻填写' for n in out['decision']['inputs']))

    def test_answer_global_minimum_updates_all_scoring_inputs_once(self):
        from tests.unit.test_decision_authoring_repair import same_score_rules
        from app.services.decision_authoring_policy import GLOBAL_MISSING_ID,LOWEST
        created=self.create();decision=Decision.model_validate(same_score_rules())
        questions,_=service.finish_questions(decision,[],AuthoringFormInput(name='用户能力'))
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                decision=decision,questions=questions,user_id=self.user)
            result=service.answer(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,
                question_id=GLOBAL_MISSING_ID,answer=LOWEST,user_id=self.user)
        self.assertEqual(result['status'],'applied');saved=result['draft']
        self.assertEqual(saved['form']['decision']['inputs'][0]['missing']['value'],'theory')
        self.assertEqual(saved['form']['questions'][0]['status'],'answered')
        self.assertEqual(len(saved['form']['questions']),1)

    def test_revision_change_during_model_work_does_not_apply_old_proposal(self):
        saved=self.draft()['draft']
        class ConcurrentClient:
            def call_structured_exact(inner,**kwargs):
                with self.connection() as another:
                    forms.save_decision(another,form_draft_id=saved['form_draft_id'],expected_revision=1,decision=Decision.model_validate(rules()),questions=[],user_id=self.user)
                return dict(node=rules()['inputs'][0]),{}
        with self.connection() as conn:
            with self.assertRaises(forms.AuthoringFormError) as caught:
                service.proposal(conn,form_draft_id=saved['form_draft_id'],expected_revision=1,target_id='score',instruction='保留总分',user_id=self.user,llm_client=ConcurrentClient())
            self.assertEqual(caught.exception.status_code,409)

    def test_readonly_calculate_interface_and_unknown_states(self):
        created=self.create()
        from app.api.v1.general_authoring import calculate_decision_endpoint
        with self.connection() as conn:
            for facts,label in [({'score':dict(status='value',value=70)},'通过'),({'score':dict(status='incomplete')},'待人工判断')]:
                payload=CalculateRequest(expected_revision=0,decision=rules(),facts=facts)
                result=calculate_decision_endpoint(created['form_draft_id'],payload,conn=conn,current_user=SimpleNamespace(user_id=self.user,role='member'))
                self.assertEqual(result['data']['conclusion']['label'],label)
                self.assertTrue(result['data']['explanation'])
            self.assertEqual(forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)['revision'],0)
            with self.assertRaises(forms.AuthoringFormError):
                service.calculate(conn,form_draft_id=created['form_draft_id'],expected_revision=1,decision=rules(),facts={},user_id=self.user)

    def test_http_assistant_tasks_cas_and_proposal_acceptance(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        app=FastAPI();app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'admin','test','test','standard')
        def connect():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db]=connect
        client=TestClient(app);created=self.create()
        url='/api/v1/general-authoring/forms/'+created['form_draft_id']+'/decision'
        with patch.object(service.assistant,'LLMClient',return_value=FakeClient(dict(has_fixed_rules=True,reason='按总分定级',source_file_ids=[]))), \
             patch.object(service.assistant,'match_documents',return_value=[]):
            response=client.post(url+'/identify',json=dict(expected_revision=0))
            self.assertEqual(response.status_code,200,response.text)
        response=client.post(url+'/identify',json=dict(expected_revision=0,not_needed=True))
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['data']['author_declined'])
        with patch.object(service, '_submit_draft') as submit:
            response=client.post(url+'/draft',json=dict(expected_revision=0,source='text',text=STANDARD))
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['data']['status'],'running')
            submit.assert_called_once()
        saved=self.draft(created)['draft']
        self.assertEqual(client.post(url+'/draft',json=dict(expected_revision=0,source='text',text=STANDARD)).status_code,409)
        self.assertEqual(client.post(url+'/draft',json=dict(expected_revision=1,source='text',text='字'*24001)).status_code,422)
        after=deepcopy(saved['form']['decision']);after['inputs'][0]['instruction']='填写医院总分'
        with patch.object(service.assistant,'LLMClient',return_value=FakeClient(dict(node=after['inputs'][0]))):
            response=client.post(url+'/proposal',json=dict(expected_revision=1,target_id='score',instruction='填写医院总分'))
            self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(client.get(url.rsplit('/decision',1)[0]).json()['data']['revision'],1)
        proposed=response.json()['data']['decision']
        self.assertEqual(client.post(url+'/proposal/cancel',json=dict(expected_revision=0)).status_code,409)
        cancelled=client.post(url+'/proposal/cancel',json=dict(expected_revision=1))
        self.assertEqual(cancelled.status_code,200,cancelled.text)
        self.assertEqual(cancelled.json()['data']['revision'],1)
        self.assertNotIn('decision_proposal',cancelled.json()['data']['assist'])
        response=client.put(url,json=dict(expected_revision=1,decision=proposed,questions=saved['form']['questions']))
        self.assertEqual(response.status_code,200,response.text)
        response=client.post(url+'/questions/missing_global_policy/answer',json=dict(expected_revision=2,answer='待人工判断'))
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['data']['status'],'applied')
        response=client.post(url+'/calculate',json=dict(expected_revision=3,decision=after,facts={'score':dict(status='value',value=70)}))
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn('70',response.json()['data']['explanation'])
        app.dependency_overrides[get_current_user]=lambda:CurrentUser('other','member','test','test','standard')
        self.assertEqual(client.post(url+'/calculate',json=dict(expected_revision=3,decision=after,facts={})).status_code,404)
        self.assertEqual(client.post(url+'/proposal/cancel',json=dict(expected_revision=3)).status_code,404)

    def test_calculation_explains_the_selected_condition_and_used_default(self):
        created=self.create();decision=rules()
        decision['inputs'][0]['missing']=dict(action='use_value',statuses=['incomplete'],value=70,basis=dict(quote=STANDARD))
        # Two conditions share a recommendation. Only the condition actually
        # selected by the executor may be shown as the reason.
        decision['conclusion']['rows'][0]['result']='yes'
        with self.connection() as conn:
            result=service.calculate(conn,form_draft_id=created['form_draft_id'],expected_revision=0,decision=decision,facts=dict(score=dict(status='incomplete')),user_id=self.user)
        self.assertIn('达到或超过70',result['explanation'])
        self.assertIn('按已确认标准使用 70',result['explanation'])
        self.assertNotIn('不足70',result['explanation'])

    def test_standard_reading_is_acl_checked_bounded_and_does_not_reparse(self):
        row=dict(file_id='f',original_name='标准.pdf',lifecycle_status='active')
        form=AuthoringFormInput(name='评分',assets=[dict(file_id='f',role='reference')])
        with patch('app.services.library_file_service.get_file_or_raise',return_value=row) as acl, \
             patch('app.services.document_parsed_content_service.list_parsed_content',return_value=dict(items=[dict(kind='text',text=STANDARD)],next_cursor=None)):
            self.assertIn(STANDARD,service.source_text(object(),form,source='attachment',file_ids=['f'],text='',user_id='u',is_admin=False))
            self.assertEqual(acl.call_args.kwargs['user_id'],'u')
        with patch('app.services.library_file_service.get_file_or_raise',return_value=row), \
             patch('app.services.document_parsed_content_service.list_parsed_content',return_value=dict(items=[dict(kind='text',text='字'*24001)],next_cursor=None)):
            with self.assertRaisesRegex(forms.AuthoringFormError,'24000'):
                service.source_text(object(),form,source='attachment',file_ids=['f'],text='',user_id='u',is_admin=False)
        with patch('app.services.library_file_service.get_file_or_raise',return_value=row), \
             patch('app.services.document_parsed_content_service.list_parsed_content',return_value=dict(items=[dict(kind='table',id='t')],next_cursor=None)), \
             patch('app.services.document_parsed_content_service.get_table_content',return_value=dict(matrix_status='matrix_safe',cells=[dict(row_index=0,column_index=0,text='评分标准'),dict(row_index=0,column_index=1,text='70分通过')])):
            text=service.source_text(object(),form,source='attachment',file_ids=['f'],text='',user_id='u',is_admin=False)
            self.assertIn('评分标准\t70分通过',text);self.assertNotIn('matrix_status',text)



    def test_answer_splits_conclusion_rows_once_and_retires_scoped_manual_on_accept(self):
        quote='60～70分区间，有替代药时给什么建议？'
        answer='有替代药→不推荐/调出，无替代药→弱推荐/暂时保留'
        created=self.create(notes=quote)
        decision=rules()
        decision['inputs'].append(dict(id='global_has_alternative',label='有替代药',instruction='确认有无替代药',
            type='boolean',source='user_field',evidence='user_value',basis=dict(author_text=quote)))
        decision['conclusion']['options'][0]['label']='弱推荐/暂时保留'
        decision['conclusion']['options'][1]['label']='不推荐/调出'
        mid=dict(all=[dict(op='gte',left=dict(ref='score'),right=dict(literal=60)),
                      dict(op='lt',left=dict(ref='score'),right=dict(literal=70))])
        decision['conclusion']['rows'][0]['when']['right']['literal']=60
        decision['conclusion']['rows'].insert(1,dict(id='global_mid',label='60～70分',when=mid,result='yes',basis=dict(quote=STANDARD)))
        decision['manual']=[dict(id='global_manual_mid_range',label='中间档临时转人工',when=mid,reason='待作者说明替代药口径',basis=dict(quote=STANDARD))]
        question=DecisionQuestion(id='global_q_mid',rule_id='global_mid',related_rule_ids=['high','global_mid','global_manual_mid_range'],
            question=quote,quote=quote,options=[answer,'另行说明'])
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                decision=Decision.model_validate(decision),questions=[question],user_id=self.user)
            changed=deepcopy(saved['form']['decision']['conclusion'])
            changed['rows']=[r for r in changed['rows'] if r['id']!='global_mid']
            for has_alternative,result in ((True,'no'),(False,'yes')):
                changed['rows'].append(dict(id='global_mid_'+str(has_alternative),label='中间档按替代药判断',
                    when=dict(all=[mid,dict(op='eq',left=dict(ref='global_has_alternative'),right=dict(literal=has_alternative))]),
                    result=result,basis=dict(author_text=answer)))
            client=FakeClient(dict(node=changed,remove_manual=['global_manual_mid_range']))
            result=service.answer(conn,form_draft_id=created['form_draft_id'],expected_revision=1,
                question_id=question.id,answer=answer,user_id=self.user,llm_client=client)
            self.assertEqual(len(client.contexts),1)
            context=client.contexts[0]
            self.assertEqual(context['target_id'],'conclusion')
            self.assertIn('问题：'+quote,context['author_change_request'])
            self.assertIn('原文：'+quote,context['author_change_request'])
            self.assertIn('作者回答：'+answer,context['author_change_request'])
            self.assertEqual(result['instruction'],answer)
            self.assertFalse(result['unchanged']);self.assertTrue(result['validation']['valid'],result['validation'])
            self.assertTrue(any('中间档临时转人工' in line for line in result['before']))
            self.assertFalse(any('中间档临时转人工' in line for line in result['after']))
            pending=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            self.assertEqual(len(pending['form']['decision']['manual']),1)
            self.assertEqual(pending['form']['questions'][0]['status'],'open')
            for row in result['decision']['conclusion']['rows'][-2:]:
                self.assertEqual(row['basis'],dict(author_text=answer))
            accepted=service.save(conn,form_draft_id=created['form_draft_id'],expected_revision=1,
                decision=Decision.model_validate(result['decision']),
                questions=[question.model_copy(update=dict(status='answered',answer=answer))],user_id=self.user)
            self.assertEqual(accepted['form']['decision']['manual'],[])
            q=accepted['form']['questions'][0]
            self.assertEqual(q['answer'],answer);self.assertEqual(q['status'],'answered')
            self.assertEqual(q['rule_id'],'conclusion');self.assertEqual(q['related_rule_ids'],['high','conclusion'])
            for has_alternative,expected in ((True,'no'),(False,'yes')):
                execution=service.execute(accepted['form']['decision'],dict(score=dict(status='value',value=65,sources=[dict(quote='合成总分65')]),
                    global_has_alternative=dict(status='value',value=has_alternative)))
                self.assertEqual(execution['conclusion']['id'],expected)

    def test_select_row_targets_map_to_parent_and_deduplicate_in_order(self):
        decision=rules()
        select=dict(id='global_select',label='分档',op='select',mode='disjoint',basis=dict(quote=STANDARD),rows=[
            dict(id='global_select_low',label='低档',when=deepcopy(decision['conclusion']['rows'][0]['when']),value=0,basis=dict(quote=STANDARD)),
            dict(id='global_select_high',label='高档',when=deepcopy(decision['conclusion']['rows'][1]['when']),value=1,basis=dict(quote=STANDARD))])
        decision['calculations']=[select]
        created=self.create()
        q=DecisionQuestion(id='split',rule_id='global_select_low',related_rule_ids=['global_select_high','score','global_select_low'],
            question='调整分档吗？',quote='',options=['低档改为2分','另行说明'])
        class Client:
            def __init__(inner):inner.targets=[]
            def call_structured_exact(inner,**kwargs):
                c=kwargs['context'];inner.targets.append(c['target_id']);node=deepcopy(c['target'])
                if node.get('rows'):node['rows'][0]['value']=2
                return dict(node=node),{}
        client=Client()
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                decision=Decision.model_validate(decision),questions=[q],user_id=self.user)
            result=service.answer(conn,form_draft_id=created['form_draft_id'],expected_revision=1,
                question_id=q.id,answer=q.options[0],user_id=self.user,llm_client=client)
            self.assertEqual(client.targets,['global_select','score'])
            self.assertEqual(result['target_id'],'global_select')
            self.assertEqual(result['decision']['calculations'][0]['rows'][0]['value'],2)

    def test_remove_manual_rejects_unknown_nonmanual_and_other_part_ids(self):
        decision=rules()
        for key in ('global_placeholder','other_placeholder'):
            decision['manual'].append(dict(id=key,label=key,when=deepcopy(decision['conclusion']['rows'][0]['when']),
                reason='占位待确认',basis=dict(quote=STANDARD)))
        created=self.create()
        with self.connection() as conn:
            saved=service.save(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                decision=Decision.model_validate(decision),questions=[],user_id=self.user)
            for removed in ('invented','score','other_placeholder','/not-a-rule-id'):
                with self.subTest(removed=removed),self.assertRaisesRegex(forms.AuthoringFormError,'助手改动超出了这一部分'):
                    service.proposal(conn,form_draft_id=created['form_draft_id'],expected_revision=1,target_id='conclusion',
                        instruction='补充中间档口径',user_id=self.user,
                        llm_client=FakeClient(dict(node=saved['form']['decision']['conclusion'],remove_manual=[removed])))
            reread=forms.get_form(conn,form_draft_id=created['form_draft_id'],user_id=self.user)
            self.assertEqual(reread['form']['decision'],saved['form']['decision'])
            self.assertNotIn('decision_proposal',reread['assist'])

if __name__=='__main__':
    unittest.main()

    def test_ratio_calculate_endpoint_and_plain_language_change_description(self):
        import json
        from pathlib import Path
        decision=json.loads((Path(__file__).resolve().parents[1]/'fixtures/decision_rules/economy_ratio.json').read_text())
        created=self.create()
        with self.connection() as conn:
            for denominator,expected in ((200,1.5),(0,None)):
                result=service.calculate(conn,form_draft_id=created['form_draft_id'],expected_revision=0,
                    decision=decision,facts=dict(lowest_cost=dict(status='value',value=100),drug_cost=dict(status='value',value=denominator)),user_id=self.user)
                self.assertEqual(result['calculations']['economy_score'],expected)
                self.assertEqual(result['scores'][0]['value'],expected)
                self.assertIn('最低治疗费用 ÷ 评价药品治疗费用 × 3',result['explanation'])
                if denominator==0:
                    self.assertEqual(result['conclusion']['id'],'manual')
                    self.assertIn('分母为 0',result['explanation'])
        text='；'.join(service.describe_node(decision['calculations'][0],decision))
        self.assertIn('最高 3 分',text)


class BooleanQuestionLabelTests(unittest.TestCase):
    def test_question_label_reads_as_answer(self):
        from app.services.decision_authoring_service import describe_condition
        decision = {'inputs': [{'id': 'alt', 'label': '临床是否有替代治疗药物', 'type': 'boolean'}],
                    'calculations': [], 'checks': [], 'manual': [], 'conclusion': {'rows': []}}
        cond = {'op': 'eq', 'left': {'ref': 'alt'}, 'right': {'literal': False}}
        self.assertEqual(describe_condition(cond, decision), '临床是否有替代治疗药物：否')
        cond['right']['literal'] = True
        self.assertEqual(describe_condition(cond, decision), '临床是否有替代治疗药物：是')
