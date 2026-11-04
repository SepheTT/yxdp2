"""PR4 pointer/recovery and unchanged gate, in an isolated PG schema. No real model."""
from tests.support import test_env  # noqa: F401
import json
from pathlib import Path
import unittest
from uuid import uuid4
from unittest.mock import patch

from app.api.v1.skill_test import _project_saved_version_preview
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_service as forms, authoring_form_compile_service as compile
from app.services.skill_service import publish_version
from tests.unit import test_authoring_form_compile_pg as fixture


class AuthoringFormTrialPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp
    create = fixture.FormCompilePGTests.create
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    row = fixture.FormCompilePGTests.row

    def setup_version(self, processing='material'):
        draft = self.create(processing)
        return draft, self.generate(draft, self.prepare(draft))

    def trial(self, result, *, owner=None, purpose='studio_eval', status='success'):
        run_id = uuid4().hex
        with self.connection() as conn:
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,
                status,run_purpose,output,output_artifacts_json,created_at,ended_at)
                VALUES(%s,%s,%s,%s,'synthetic input',%s,%s,'synthetic output','[]','fixture','fixture')''',
                (run_id, result['skill_id'], result['version_id'], owner or self.user, status, purpose))
        return run_id

    def attach(self, draft, run_id, **overrides):
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=AuthoringFormInput(**draft['form']), user_id=self.user, is_admin=True, preview_run_id=run_id, **overrides)

    def test_three_processing_versions_recover_exact_studio_pointer_without_fake_verdict(self):
        for processing in ('material', 'table', 'encounter'):
            with self.subTest(processing=processing):
                draft, result = self.setup_version(processing)
                run_id = self.trial(result)
                saved = self.attach(draft, run_id)
                self.assertEqual(saved['revision'], 0)
                self.assertEqual(saved['generation']['preview_run_id'], run_id)
                self.assertNotIn('success', saved['generation'])
                with self.connection() as conn:
                    resumed = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
                    detail = _project_saved_version_preview(conn, resumed['generation']['preview_run_id'], user_id=self.user, is_admin=False)
                    self.assertEqual(detail['skill_id'], result['skill_id'])
                    self.assertEqual(detail['skill_version_id'], result['version_id'])
                    self.assertEqual(detail['run_purpose'], 'studio_eval')
                    self.assertEqual(detail['output'], 'synthetic output')
                    self.assertIsNone(conn.execute('SELECT run_id FROM production_skill_runs_view WHERE run_id=%s', (run_id,)).fetchone())
                    conn.execute("UPDATE general_runs SET status='failed',error_text='authoring_result_text_empty' WHERE run_id=%s", (run_id,))
                with self.connection() as conn:
                    self.assertEqual(_project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)['status'], 'failed')

    def test_historical_incomplete_projection_is_preserved_in_current_studio_preview(self):
        draft, result = self.setup_version()
        run_id = self.trial(result)
        cases=json.loads((Path(__file__).parents[1]/'fixtures/runtime_limit_history.json').read_text())
        for case in cases:
            with self.subTest(historical_run=case['run_id']), self.connection() as conn:
                conn.execute("""UPDATE general_runs SET output_object_json=%s,trace_json=%s,
                    skill_version_snapshot_json=%s WHERE run_id=%s""",
                    (json.dumps(case['output_object']),json.dumps(case['trace']),
                     json.dumps(case['skill_version_snapshot']),run_id))
                detail=_project_saved_version_preview(conn,run_id,user_id=self.user,is_admin=False)
                self.assertEqual(detail['result_completion']['state'],'incomplete')
                self.assertEqual(detail['result_completion']['runtime_limits']['message'],case['expected_message'])

    def test_pointer_rejects_other_owner_production_and_other_version_even_for_admin(self):
        draft, result = self.setup_version()
        _, other = self.setup_version()
        for run_id in (self.trial(result, owner='another-user'), self.trial(result, purpose='production_review'), self.trial(other)):
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_preview_mismatch'):
                self.attach(draft, run_id)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_preview_mismatch'):
            self.attach(draft, 'missing')

    def test_pointer_cannot_attach_to_modified_input_or_new_revision(self):
        draft, result = self.setup_version()
        run_id = self.trial(result)
        form = AuthoringFormInput(**draft['form'])
        form.notes = 'new text'
        with self.connection() as conn, self.assertRaisesRegex(forms.AuthoringFormError, 'form_source_changed'):
            forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0,
                form=form, user_id=self.user, preview_run_id=run_id)
        self.attach(draft, run_id)
        with self.connection() as conn:
            updated = forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, form=form, user_id=self.user)
        self.assertNotIn('generation', updated)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_revision_conflict'):
            self.attach(draft, run_id)
        with self.connection() as conn:
            old = compile._generation(forms._owned(conn, draft['form_draft_id'], self.user), 0)
            self.assertEqual(old['preview_run_id'], run_id)
            self.assertNotIn('generation', forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user))

    def test_pointer_keeps_bound_report_acl(self):
        draft, result = self.setup_version()
        run_id = self.trial(result)
        with patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(True, 'access_denied')):
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_preview_unavailable'):
                self.attach(draft, run_id)

    def test_material_publish_preserves_generated_bytes_and_encounter_gate_still_rejects(self):
        draft, result = self.setup_version()
        original = self.row(result)
        path = Path(original['bundle_root_path']) / 'SKILL.md'
        content = path.read_bytes()
        run_id = self.trial(result)
        self.attach(draft, run_id)
        with self.connection() as conn:
            publish_version(conn, result['skill_id'], result['version_id'], 'offline gate check', user_id=self.user, is_admin=True)
            row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()
            self.assertTrue(row['is_published'])
            self.assertTrue(row['snapshot_digest'])
            self.assertEqual(row['logic_notes'], original['logic_notes'])
        self.assertEqual(path.read_bytes(), content)
        record_draft, record_result = self.setup_version('encounter')
        self.attach(record_draft, self.trial(record_result))
        with self.connection() as conn, self.assertRaisesRegex(ValueError, 'encounter_trial_'):
            publish_version(conn, record_result['skill_id'], record_result['version_id'], None, user_id=self.user, is_admin=True)
        self.assertFalse(self.row(record_result)['is_published'])
