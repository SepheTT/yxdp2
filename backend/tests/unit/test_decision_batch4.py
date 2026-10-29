"""Fourth walkthrough: deduction direction, shared facts, and persisted author review."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
import json

from app.schemas.authoring_form import AuthoringFormInput, DecisionQuestion
from app.schemas.decision import Decision
from app.schemas.decision_authoring import PartOutput
from app.services import authoring_form_service as forms
from app.services import decision_authoring_service as service, decision_authoring_chunks as chunks
from app.services import decision_authoring_policy as policy
from app.services.decision_rules import validate, execute
from tests.unit import test_authoring_form_compile_pg as harness
from tests.unit.test_decision_authoring_chunks import outline, part_output, STANDARD, ChunkClient


def rules():
    return json.loads((Path(__file__).resolve().parents[1] / 'fixtures/decision_rules/b_record_quality.json').read_text())


class Batch4MechanicalTests(TestCase):
    def test_negative_deduction_cap_rejected_but_real_floor_and_positive_scores_work(self):
        # Includes event count * negative weight and select rows [-5, 0].
        raw = rules()
        raw['calculations'][2]['terms'][0]['weight']=-2
        report=validate(raw)
        self.assertTrue(any(e['code']=='deduction_cap' and e['id']=='copy_penalty' for e in report['errors']),report)
        # Standalone known domains make each sign case independent of labels.
        for term, inputs in [({'ref': 'n', 'weight': -2}, [dict(id='n',label='次数',type='number',instruction='查次数',domain=dict(min=0))]),
                             ({'ref': 'n'}, [dict(id='n',label='负分',type='number',instruction='查分',domain=dict(max=0))]),
                             ({'ref': 'n.value'}, [dict(id='n',label='档位',type='choice',instruction='查档位',options=[dict(id='bad',label='扣分',value=-5),dict(id='ok',label='正常',value=0)])])]:
            probe=dict(schema_version='decision/v1', title='封顶',inputs=inputs,
                calculations=[dict(id='subtotal',label='小计',op='sum',terms=[term],max=15)], checks=[],manual=[],
                conclusion=dict(label='等级',mode='first_match',options=[dict(id='ok',label='通过')],rows=[dict(id='row',label='其他',when=dict(op='eq',left=dict(literal=True),right=dict(literal=True)),result='ok')]))
            report=validate(probe)
            self.assertEqual([e['code'] for e in report['errors']],['deduction_cap'],report)
            self.assertIn('最低 -15 分',report['errors'][0]['message'])
            probe['calculations'][0].update(min=-15);probe['calculations'][0].pop('max')
            self.assertTrue(validate(probe)['valid'],validate(probe))
        probe['inputs']=[dict(id='n',label='得分',type='number',instruction='查得分',domain=dict(min=0,max=10))]
        probe['calculations'][0].update(terms=[dict(ref='n')],max=15);probe['calculations'][0].pop('min')
        self.assertTrue(validate(probe)['valid'])
        probe['inputs'][0].pop('domain')
        self.assertTrue(validate(probe)['valid'])  # unknown sign must not be guessed

    def test_cap_error_is_returned_to_model_and_corrected_without_author_question(self):
        out=outline();part=chunks.plan_parts(out,STANDARD)[0]
        bad=part_output(dict(part=part,standard_text=part['standard_text']))
        score=bad['calculations'][0]
        score['rows'][0]['value']=-5
        bad['calculations'].append(dict(id=part['prefix']+'cap',label='最多扣15分',op='sum',terms=[dict(ref=score['id'])],max=15,basis=dict(quote=part['items'][0]['quote'])))
        bad['subtotal']['terms']=[dict(ref=part['prefix']+'cap')]
        good=deepcopy(bad);good['calculations'][-1].pop('max');good['calculations'][-1]['min']=-15
        client=MagicMock();client.call_structured_exact.side_effect=[(bad,{}),(good,{})]
        with patch.object(service.assistant.sessions,'_assert_route_stable',return_value=SimpleNamespace()):
            result,error=service._call(MagicMock(),PartOutput,dict(author_text='作者',standard_text=part['standard_text'],part=part,outline=out),user_id='author',task='part',llm_client=client)
        self.assertIsNone(error);self.assertIsNotNone(result)
        self.assertEqual(client.call_structured_exact.call_count,2)
        self.assertIn('最低 -15',client.call_structured_exact.call_args.kwargs['context']['previous_format_error'])
        self.assertFalse(any(q.get('kind')=='format' for q in result['questions']))

    def test_assembly_preserves_negative_section_floor(self):
        out=outline();parts=chunks.plan_parts(out,STANDARD)
        results={p['prefix']:part_output(dict(part=p,standard_text=p['standard_text'])) for p in parts}
        for section in out['sections']:
            section.pop('max_score');section['max_deduction']=15
        for result in results.values():
            result['calculations'][0]['rows'][0]['value']=-20
        out['total'].update(init=100,max=100)
        for row in out['conclusion']['rows']:
            row['when']['right']['literal']=80
        raw,_=chunks.assemble(out,parts,results)
        self.assertEqual([n['min'] for n in raw['calculations'] if n['id'] in ('a_subtotal','b_subtotal')],[-15,-15])
        facts={n['id']:dict(status='value',value=True) for n in raw['inputs']}
        self.assertEqual(execute(raw,facts)['calculations']['global_total'],70)

    def test_shared_inputs_merge_rewrites_all_reference_kinds_and_keeps_first_id(self):
        part=chunks.plan_parts(outline(),STANDARD)[0]
        candidate=part_output(dict(part=part,standard_text=part['standard_text']))
        shared={**candidate['inputs'][0],'id':'global_fact'}
        old_id=candidate['inputs'][0]['id']
        candidate['inputs']=[];candidate['questions']=[]
        candidate=json.loads(json.dumps(candidate).replace(old_id,'global_fact'))
        chunks.check_part(candidate,part,[shared])  # shared facts need no duplicate local input
        fact=dict(id='global_admit',label='入院时间',meaning='入院时间',type='datetime',instruction='查时间',source='material')
        local={**fact,'id':'b_admit','group':'乙章','instruction':'核对入院时刻'}
        raw=dict(inputs=[fact,local], calculations=[dict(id='elapsed',op='elapsed',**{'from':dict(ref='b_admit'),'to':dict(ref='global_admit')})],
            checks=[],manual=[dict(when=dict(state_is='b_admit',status='conflict'))],conclusion=dict(rows=[dict(when=dict(op='eq',left=dict(ref='b_admit'),right=dict(literal='b_admit')))]))
        q=[dict(rule_id='b_admit',path='b_admit.meaning',related_rule_ids=['b_admit','global_admit'])]
        chunks.merge_shared_inputs(raw,q)
        self.assertEqual([n['id'] for n in raw['inputs']],['global_admit'])
        self.assertEqual(raw['calculations'][0]['from']['ref'],'global_admit')
        self.assertEqual(raw['manual'][0]['when']['state_is'],'global_admit')
        self.assertEqual(q[0],dict(rule_id='global_admit',path='global_admit.meaning',related_rule_ids=['global_admit']))
        self.assertEqual(raw['conclusion']['rows'][0]['when']['right']['literal'],'b_admit')
        for field,value in [('meaning','实际入住病区时间'),('type','number'),('precision','second'),('source','user_field')]:
            other={**fact,'id':'other',field:value};different=dict(inputs=[deepcopy(fact),other])
            chunks.merge_shared_inputs(different,[]);self.assertEqual(len(different['inputs']),2)
        first=dict(inputs=[{**fact,'id':'a_admit','group':'甲章'},deepcopy(local)])
        chunks.merge_shared_inputs(first,[]);self.assertEqual(first['inputs'][0]['id'],'a_admit');self.assertNotIn('group',first['inputs'][0])

    def test_explicit_time_and_manual_policy_do_not_generate_redundant_questions(self):
        statement='看不清、找不到或前后矛盾的项目，该项交人工判断，不按缺陷扣分。'
        self.assertEqual(policy.author_missing_policy(statement)['action'],'manual')
        self.assertIsNone(policy.author_missing_policy('找不到的项目，是否交人工判断？'))
        self.assertIsNone(policy.author_missing_policy('找不到的项目，不得交人工判断'))
        for source in ('author','standard'):
            decision=Decision.model_validate(rules())
            times=[n for n in decision.inputs if n.type=='datetime']
            text=statement+'时间从“'+times[0].meaning+'”算到“'+times[1].label+'”。'
            form=AuthoringFormInput(checks=text if source=='author' else '')
            questions,_=service.finish_questions(decision,[],form,standard_text=text if source=='standard' else '')
            self.assertFalse(any(q.id.startswith('time_') or q.id==policy.GLOBAL_MISSING_ID for q in questions),questions)
        decision=Decision.model_validate(rules())
        for n in decision.inputs:
            if n.type=='datetime':n.basis=None
        questions,_=service.finish_questions(decision,[],AuthoringFormInput(checks=statement))
        self.assertEqual(len([q for q in questions if q.id.startswith('time_')]),2)


class ChapterReviewPGTests(TestCase):
    setUpClass=classmethod(harness.FormCompilePGTests.setUpClass.__func__)
    tearDownClass=classmethod(harness.FormCompilePGTests.tearDownClass.__func__)
    connection=harness.FormCompilePGTests.connection
    setUp=harness.FormCompilePGTests.setUp
    create=harness.FormCompilePGTests.create

    def draft(self):
        created=self.create()
        with self.connection() as conn:
            return forms.save_decision(conn,form_draft_id=created['form_draft_id'],user_id=self.user,
                expected_revision=created['revision'],decision=Decision.model_validate(rules()),questions=[])

    def review_all(self,conn,draft):
        for c in draft['decision_chapters']:
            draft=forms.review_decision_chapter(conn,form_draft_id=draft['form_draft_id'],user_id=self.user,
                expected_revision=draft['revision'],chapter_id=c['id'],content_hash=c['content_hash'],reviewed=True)
        return draft

    def test_confirm_requires_every_chapter_refresh_retains_reviews_and_unchecking_revokes(self):
        d=self.draft()
        with self.connection() as conn:
            with self.assertRaisesRegex(forms.AuthoringFormError,'逐章'):
                forms.confirm_decision(conn,form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'],rules_hash=d['decision_hash'])
            d=self.review_all(conn,d)
            fresh=forms.get_form(conn,form_draft_id=d['form_draft_id'],user_id=self.user)
            self.assertTrue(all(c['reviewed'] for c in fresh['decision_chapters']))
            self.assertEqual(d['form']['decision_chapter_reviews'],fresh['form']['decision_chapter_reviews'])
            d=forms.confirm_decision(conn,form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'],rules_hash=d['decision_hash'])
            self.assertTrue(d['decision_confirmed'])
            c=d['decision_chapters'][0]
            d=forms.review_decision_chapter(conn,form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'],chapter_id=c['id'],content_hash=c['content_hash'],reviewed=False)
            self.assertFalse(d['decision_confirmed']);self.assertNotIn('decision_confirmation',d['form'])

    def test_all_save_paths_invalidate_hash_bound_reviews_and_cannot_forge_or_resurrect(self):
        for channel in ('full_form','direct','proposal'):
            d=self.draft()
            with self.connection() as conn:
                d=self.review_all(conn,d);original=deepcopy(d['form']['decision']);changed=deepcopy(original)
                changed['inputs'][0]['instruction']+='；逐字对照'
                args=dict(form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'])
                if channel=='full_form':
                    form=AuthoringFormInput.model_validate({**d['form'],'decision':changed})
                    d=forms.update_form(conn,form=form,**args)
                else:
                    call=service.save if channel=='proposal' else forms.save_decision
                    d=call(conn,decision=Decision.model_validate(changed),questions=[],**args)
                invalid=[c for c in d['decision_chapters'] if not c['reviewed']]
                self.assertTrue(invalid)
                self.assertFalse(d['decision_confirmed'])
                # A public PUT carrying every correct hash must not create any review.
                forged=AuthoringFormInput.model_validate({**d['form'],'decision_chapter_reviews':{c['id']:c['content_hash'] for c in d['decision_chapters']}})
                d=forms.update_form(conn,form=forged,form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'])
                self.assertEqual([c['id'] for c in d['decision_chapters'] if not c['reviewed']],[c['id'] for c in invalid])
                d=forms.save_decision(conn,decision=Decision.model_validate(original),questions=[],form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'])
                self.assertTrue(any(not c['reviewed'] for c in d['decision_chapters']))

    def test_stale_revision_hash_and_unknown_chapter_are_rejected(self):
        d=self.draft();c=d['decision_chapters'][0]
        with self.connection() as conn:
            for change in (dict(expected_revision=0),dict(content_hash='0'*64),dict(chapter_id='并不存在')):
                args=dict(form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'],chapter_id=c['id'],content_hash=c['content_hash'],reviewed=True)
                args.update(change)
                with self.assertRaises(forms.AuthoringFormError) as error:forms.review_decision_chapter(conn,**args)
                self.assertEqual(error.exception.status_code,409)

    def test_answer_that_changes_rule_and_complete_redraft_clear_affected_reviews(self):
        d=self.draft()
        with self.connection() as conn:
            raw=deepcopy(d['form']['decision'])
            raw['inputs'][2]['missing']=dict(action='use_value',statuses=['absent'],value=False,basis=dict(author_text='合成例外'))
            q=DecisionQuestion(id='missing_surgery',rule_id='surgery',question='资料不足时怎样处理？',options=['资料不足时待人工判断','其他'])
            d=forms.save_decision(conn,form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'],decision=Decision.model_validate(raw),questions=[q])
            d=self.review_all(conn,d)
            d=service.answer(conn,form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'],question_id=q.id,answer=q.options[0])['draft']
            self.assertEqual(d['form']['decision']['inputs'][2]['missing']['action'],'unknown')
            self.assertTrue(any(not c['reviewed'] for c in d['decision_chapters']))
            d=self.review_all(conn,d)
            with patch.object(service,'_submit_draft') as submit:
                service.draft(conn,form_draft_id=d['form_draft_id'],expected_revision=d['revision'],source='text',file_ids=[],text=STANDARD,user_id=self.user,is_admin=True,llm_client=ChunkClient())
            args,progress,fake=submit.call_args.args
            result=service.run_draft(conn,args,progress,llm_client=fake)
            self.assertEqual(result['status'],'done',result)
            fresh=result['draft']
            self.assertTrue(any(not c['reviewed'] for c in fresh['decision_chapters']))
            self.assertFalse(fresh['decision_confirmed'])
