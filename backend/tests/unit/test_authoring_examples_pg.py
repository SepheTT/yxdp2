"""Judged materials are kept per skill and owner, saved only from the draft's own trials."""
from tests.support import test_env  # noqa: F401
from tests.support.old_form_freeze import lift_old_form_freeze

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from psycopg.types.json import Jsonb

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

    def test_legacy_workspace_expectations_stay_out_of_user_examples_and_decision_gates(self):
        from app.services import decision_rules_lifecycle as lifecycle
        from app.services import decision_trial_authoring_service as decision
        from app.services import run_process_retention as retention

        self.generated()
        workspace_key = dict(root=str(uuid4()), material='frozen-material')
        legacy_run = str(uuid4())
        archived_shapes = [workspace_key, dict(workspace_key, run_id=legacy_run)]
        legacy_ids = []
        with get_conn() as conn:
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, skill_version_id, user_id, input_text, status,
                created_at, run_purpose) VALUES (%s,%s,%s,'u1','','success',%s,'studio_eval')''',
                (legacy_run, self.skill, self.version, utc_now_iso()))
            for key in archived_shapes:
                legacy_id = str(uuid4())
                legacy_ids.append(legacy_id)
                execute(conn, '''INSERT INTO authoring_examples
                    (example_id,skill_id,owner_user_id,label,input_json,expected_json,source_run_id)
                    VALUES (%s,%s,'u1','历史工作台期望',%s,%s,%s)''', (legacy_id, self.skill,
                    Jsonb({'workspace_review': key}), Jsonb({'items': {'one': {'contains': ['旧期望']}}}), legacy_run))
            conn.commit()
        self.assertEqual(self.listed(), [])
        with patch.object(examples, 'MAX_EXAMPLES', 1):
            ordinary = self.save()
        self.assertEqual([item['example_id'] for item in self.listed()], [ordinary['example_id']])

        version = dict(skill_id=self.skill, skill_version_id=self.version)
        with get_conn() as conn, patch.object(decision, 'context', return_value=({'revision': 1}, {}, version)), \
                patch.object(decision, 'rules_hash', return_value='rules'), \
                patch.object(decision, 'replay_input', return_value=None), \
                patch.object(decision, 'recomputed', return_value={'status': 'unchanged'}):
            self.assertFalse(retention.protected(conn, [legacy_run], []))
            self.assertTrue(retention.protected(conn, [self.run], []))
            args = dict(user_id='u1', version_id=self.version, form_draft_id=self.id)
            read = decision.recompute_examples(conn, **args)
            self.assertEqual([item['example_id'] for item in read['examples']], [ordinary['example_id']])
            for legacy_id in legacy_ids:
                with self.assertRaisesRegex(forms.AuthoringFormError, 'example_not_found'):
                    examples.archive_example(conn, form_draft_id=self.id, user_id='u1', example_id=legacy_id)
                with self.assertRaisesRegex(forms.AuthoringFormError, 'example_not_found'):
                    decision.accept_example(conn, example_id=legacy_id, expected_rules_hash='rules', **args)
            examples.archive_example(conn, form_draft_id=self.id, user_id='u1', example_id=ordinary['example_id'])
            with patch.object(lifecycle, 'declaration', return_value={'sha256': 'rules'}), \
                    patch.object(lifecycle, 'read_bundle_rules', return_value={}):
                gate = lifecycle.publish_gate(conn, version)
            self.assertEqual(gate['mismatched_example_ids'], [])
            saved = conn.execute('SELECT example_id, archived_at, source_run_id FROM authoring_examples WHERE '
                                 'skill_id=%s AND archived_at IS NULL', (self.skill,)).fetchall()
            self.assertEqual({str(row['example_id']): str(row['source_run_id']) for row in saved},
                             dict.fromkeys(legacy_ids, legacy_run))


if __name__ == '__main__':
    unittest.main()
