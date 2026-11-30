"""Judged materials are kept per skill and owner, saved only from the draft's own trials."""
from tests.support import test_env  # noqa: F401
from tests.support.old_form_freeze import lift_old_form_freeze

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import execute, get_conn, utc_now_iso
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_examples_service as examples
from app.services import authoring_form_service as forms
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

RECORD = dict(inputs=dict(encounter=dict(encounter_id='e1', version_id='ev1')))


class ExamplesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='authoring_examples')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        lift_old_form_freeze(self)
        patcher = patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(False, None))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.skill, self.version, self.run = str(uuid4()), str(uuid4()), str(uuid4())
        now = utc_now_iso()
        with get_conn() as conn:
            draft = forms.create_form(conn, create_request_id=str(uuid4()), user_id='u1', form=AuthoringFormInput(name='激素点评'))
            self.id = draft['form_draft_id']
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status,
                created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                (self.skill, '激素点评', 's_' + self.skill[:8], 'drug', 'general', 'draft', now, now))
            self.version_row(conn, self.version)
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, status,
                created_at, run_purpose) VALUES (%s,%s,%s,'u1','','success',%s,'studio_eval')''', (self.run, self.skill, self.version, now))
            conn.commit()

    def version_row(self, conn, version):
        execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, created_at)
            VALUES (%s,%s,%s,%s)''', (version, self.skill, 'v', utc_now_iso()))

    def generated(self):
        with get_conn() as conn:
            execute(conn, 'UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s', (json.dumps(dict(
                generations=[dict(source_revision=0, apply_result=dict(skill_id=self.skill, version_id=self.version))])), self.id))
            conn.commit()

    def save(self, **overrides):
        args = dict(form_draft_id=self.id, user_id='u1', is_admin=False, run_id=self.run, label='病历 B',
                    input=RECORD, conclusion='合理', note='疗程 4 天，短程可直接停')
        args.update(overrides)
        with get_conn() as conn:
            return examples.save_example(conn, **args)

    def listed(self):
        with get_conn() as conn:
            return examples.list_examples(conn, form_draft_id=self.id, user_id='u1')['examples']

    def test_judging_the_same_material_again_replaces_the_verdict_and_archived_ones_leave(self):
        with self.assertRaises(forms.AuthoringFormError) as caught:
            self.listed()
        self.assertEqual(caught.exception.code, 'examples_need_trial')
        self.generated()
        first = self.save()
        again = self.save(conclusion='部分合理')
        self.assertEqual(first['example_id'], again['example_id'])
        self.assertEqual([(e['label'], e['expected']['conclusion']) for e in self.listed()], [('病历 B', '部分合理')])
        with get_conn() as conn:
            examples.archive_example(conn, form_draft_id=self.id, user_id='u1', example_id=first['example_id'])
        self.assertEqual(self.listed(), [])

    def test_only_the_owner_s_trials_of_this_draft_with_a_verdict(self):
        self.generated()
        other, other_version = str(uuid4()), str(uuid4())
        with get_conn() as conn:
            self.version_row(conn, other_version)
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, status,
                created_at, run_purpose) VALUES (%s,%s,%s,'u1','','success',%s,'studio_eval')''', (other, self.skill, other_version, utc_now_iso()))
            conn.commit()
        for overrides, code in ((dict(run_id=other), 'trial_run_not_from_draft'),
                                (dict(user_id='u2'), 'form_not_found'),
                                (dict(conclusion='', note=''), 'example_invalid'),
                                (dict(input={}), 'example_invalid')):
            with self.subTest(code=code), self.assertRaises(forms.AuthoringFormError) as caught:
                self.save(**overrides)
            self.assertEqual(caught.exception.code, code)


if __name__ == '__main__':
    unittest.main()
