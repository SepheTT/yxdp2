"""The assistant's look and the author's choices are kept beside the draft, never inside the form."""
from tests.support import test_env  # noqa: F401
from tests.support.old_form_freeze import lift_old_form_freeze

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import execute, get_conn, utc_now_iso
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_assist_store as store
from app.services import authoring_form_service as forms
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

REVIEW = dict(status='done', issues=[dict(id='issue_1', key='k-issue', kind='复制残留')],
              questions=[dict(id='question_1', key='k-question', gap='判断标准')])


class AssistStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='assist_store')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        lift_old_form_freeze(self)
        patcher = patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(False, None))
        patcher.start()
        self.addCleanup(patcher.stop)
        # An independent single-file draft is retired; the old assistant still serves kept forms.
        with get_conn() as conn:
            self.draft = forms.create_form(conn, create_request_id=str(uuid4()), user_id='u1',
                                           form=AuthoringFormInput(name='激素点评', purpose='点评激素', processing='encounter'))
        self.id = self.draft['form_draft_id']

    def read(self):
        with get_conn() as conn:
            return forms.get_form(conn, form_draft_id=self.id, user_id='u1')

    def test_adopt_replay_and_withdraw_change_text_once(self):
        with get_conn() as conn:
            saved = store.save_review(conn, form_draft_id=self.id, user_id='u1', revision=0,
                review=dict(status='done', questions=[dict(key='k', section='input')]))
            request = dict(form_draft_id=self.id, user_id='u1', is_admin=False,
                           key='k', review_at=saved['review']['at'])
            adopt = dict(**request, choice='apply', expected_revision=0, text='使用作者指定的资料')
            applied = store.change_adopted_text(conn, **adopt)
            self.assertEqual(applied['revision'], 1)
            self.assertEqual(applied['form']['input'], '使用作者指定的资料')
            replay = store.change_adopted_text(conn, **adopt)
            self.assertEqual(replay['form']['input'], '使用作者指定的资料')
            self.assertEqual(replay['revision'], 1)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_revision_conflict'):
                store.change_adopted_text(conn, **{**adopt, 'text': '等待中的旧答案'})
            with self.assertRaises(forms.AuthoringFormError):
                store.set_choice(conn, **{k: v for k, v in request.items() if k != 'is_admin'}, choice='skip')
            for revision in (0, 1):
                with self.assertRaises(forms.AuthoringFormError):
                    store.set_choice(conn, **{k: v for k, v in request.items() if k != 'is_admin'},
                                     choice='skip', expected_revision=revision)
            undo = dict(**request, choice=None, expected_revision=1)
            current = store.change_adopted_text(conn, **undo)
            self.assertEqual(current['form']['input'], '')
            self.assertEqual(current['assist']['choices'], {})
            self.assertEqual(store.change_adopted_text(conn, **undo)['revision'], 2)

    def generation(self, **fields):
        with get_conn() as conn:
            execute(conn, 'UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',
                    (json.dumps(dict(generations=[dict(source_revision=self.draft['revision'], **fields)])), self.id))
            conn.commit()

    def trial(self, user='u1', version=None):
        skill, version, run, now = str(uuid4()), version or str(uuid4()), str(uuid4()), utc_now_iso()
        with get_conn() as conn:
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status,
                created_at, updated_at) VALUES (%s,'s',%s,'drug','general','draft',%s,%s)''', (skill, 's_' + skill[:8], now, now))
            execute(conn, 'INSERT INTO skill_versions(skill_version_id, skill_id, version_label, created_at) VALUES (%s,%s,%s,%s)',
                    (version, skill, 'v', now))
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, status, created_at,
                run_purpose) VALUES (%s,%s,%s,%s,'','success',%s,'studio_eval')''', (run, skill, version, user, now))
            conn.commit()
        return skill, version, run

    def test_a_look_stays_with_the_revision_it_saw_and_a_form_save_keeps_it(self):
        with get_conn() as conn:
            store.save_review(conn, form_draft_id=self.id, user_id='u1', revision=self.draft['revision'], review=REVIEW)
        reread = self.read()
        self.assertEqual((reread['assist']['review']['revision'], reread['assist']['review']['result']), (self.draft['revision'], REVIEW))
        with get_conn() as conn:
            saved = forms.update_form(conn, form_draft_id=self.id, expected_revision=reread['revision'], user_id='u1',
                                      form=AuthoringFormInput(name='激素点评', purpose='点评糖皮质激素', processing='encounter'))
            # A look started before the edit finishes after it: it must not pass for a look at the new text.
            store.save_review(conn, form_draft_id=self.id, user_id='u1', revision=self.draft['revision'],
                              review=dict(REVIEW, status='late'))
        after = self.read()
        self.assertEqual(saved['revision'], self.draft['revision'] + 1)
        self.assertEqual(after['revision'], saved['revision'])
        self.assertEqual(after['assist']['review']['result']['status'], 'done')

    def test_a_choice_answers_one_suggestion_of_the_current_look(self):
        with get_conn() as conn:
            at = store.save_review(conn, form_draft_id=self.id, user_id='u1', revision=self.draft['revision'], review=REVIEW)['review']['at']
            store.set_choice(conn, form_draft_id=self.id, user_id='u1', key='k-issue', choice='apply', review_at=at)
            assist = store.set_choice(conn, form_draft_id=self.id, user_id='u1', key='k-question', choice='skip', review_at=at)
            self.assertEqual({k: v['choice'] for k, v in assist['choices'].items()}, {'k-issue': 'apply', 'k-question': 'skip'})
            assist = store.set_choice(conn, form_draft_id=self.id, user_id='u1', key='k-issue', choice=None, review_at=at)
            self.assertEqual(list(assist['choices']), ['k-question'])
            for key, choice, review_at, code in (('k-issue', 'later', at, 'assist_choice_invalid'),
                                                 ('nope', 'skip', at, 'assist_item_not_found'),
                                                 ('k-issue', 'skip', 'an-older-look', 'assist_review_changed')):
                with self.subTest(code=code), self.assertRaises(forms.AuthoringFormError) as caught:
                    store.set_choice(conn, form_draft_id=self.id, user_id='u1', key=key, choice=choice, review_at=review_at)
                self.assertEqual(caught.exception.code, code)
        # Saving choices never changes the form's revision.
        self.assertEqual(self.read()['revision'], self.draft['revision'])

    def test_the_understanding_is_the_checklist_the_platform_organized_at_this_revision(self):
        with get_conn() as conn, self.assertRaises(forms.AuthoringFormError) as caught:
            store.confirm_understanding(conn, form_draft_id=self.id, user_id='u1', revision=self.draft['revision'])
        self.assertEqual(caught.exception.code, 'form_prepare_required')
        self.generation(checks_review_hash='a' * 64)
        with get_conn() as conn:
            assist = store.confirm_understanding(conn, form_draft_id=self.id, user_id='u1', revision=self.draft['revision'])
            self.assertEqual(assist['understanding']['hash'], 'a' * 64)
            with self.assertRaises(forms.AuthoringFormError) as caught:
                store.confirm_understanding(conn, form_draft_id=self.id, user_id='u1', revision=self.draft['revision'] + 1)
            self.assertEqual(caught.exception.code, 'form_revision_conflict')

    def test_trial_rounds_keep_only_the_owner_s_own_trials_of_this_draft(self):
        skill, version, run = self.trial()
        _, _, foreign = self.trial(user='u2')
        _, elsewhere_version, elsewhere = self.trial()
        self.generation(apply_result=dict(skill_id=skill, version_id=version))
        rounds = [dict(version_id=version, runs=[dict(run_id=run, label='病历 A', verdict='wrong',
                                                      feedback=dict(kind='not_a_problem', text='疗程只有 4 天'))])]
        with get_conn() as conn:
            assist = store.save_trial_rounds(conn, form_draft_id=self.id, user_id='u1', rounds=rounds)
            self.assertEqual(assist['trial_rounds'][0]['runs'][0]['feedback']['text'], '疗程只有 4 天')
            for bad, code in (([dict(version_id=version, runs=[dict(run_id='x')])], 'assist_trial_invalid'),
                              ([dict(version_id=version, runs=[dict(run_id=run, verdict='maybe')])], 'assist_trial_invalid'),
                              ([dict(runs=[])], 'assist_trial_invalid'),
                              ([dict(version_id=version, runs=[dict(run_id=foreign)])], 'trial_run_not_found'),
                              ([dict(version_id=elsewhere_version, runs=[dict(run_id=elsewhere)])], 'trial_run_not_from_draft'),
                              ([dict(version_id=version, runs=[dict(run_id=run), dict(run_id=str(uuid4()))])], 'trial_run_not_found')):
                with self.subTest(code=code, bad=bad), self.assertRaises(forms.AuthoringFormError) as caught:
                    store.save_trial_rounds(conn, form_draft_id=self.id, user_id='u1', rounds=bad)
                self.assertEqual(caught.exception.code, code)
            # A run already on record cannot be moved under another version.
            with self.assertRaises(forms.AuthoringFormError) as caught:
                store.save_trial_rounds(conn, form_draft_id=self.id, user_id='u1', rounds=rounds + [dict(version_id='v2', runs=[dict(run_id=run)])])
            self.assertEqual(caught.exception.code, 'assist_trial_invalid')
            with self.assertRaises(forms.AuthoringFormError) as caught:
                store.save_trial_rounds(conn, form_draft_id=self.id, user_id='someone-else', rounds=rounds)
            self.assertEqual(caught.exception.code, 'form_not_found')


if __name__ == '__main__':
    unittest.main()
