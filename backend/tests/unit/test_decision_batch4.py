"""Persisted deterministic chapter review, without model drafting."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from unittest import TestCase
import json
from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.decision import Decision
from app.services import authoring_form_service as forms, decision_authoring_service as service
from tests.unit import test_authoring_form_compile_pg as harness
from app.services.decision_rules import validate


def rules():
    return json.loads((Path(__file__).resolve().parents[1] / 'fixtures/decision_rules/b_record_quality.json').read_text())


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
        for channel in ('full_form','direct','editor'):
            d=self.draft()
            with self.connection() as conn:
                d=self.review_all(conn,d);original=deepcopy(d['form']['decision']);changed=deepcopy(original)
                changed['inputs'][0]['instruction']+='；逐字对照'
                args=dict(form_draft_id=d['form_draft_id'],user_id=self.user,expected_revision=d['revision'])
                if channel=='full_form':
                    form=AuthoringFormInput.model_validate({**d['form'],'decision':changed})
                    d=forms.update_form(conn,form=form,**args)
                else:
                    call=service.save if channel=='editor' else forms.save_decision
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
