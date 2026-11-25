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

    def test_saved_trial_keeps_published_issue_when_other_items_are_unfinished(self):
        from app.services.check_runner import report as checker
        from app.services.check_runner.model import Cell, CheckItem, Group, Scope, ScopeDecision, Unit
        from app.services.common_result_exit_service import seal_submission
        from tests.unit.test_check_runner_report import object_input

        _, result = self.setup_version()
        run_id = self.trial(result)
        obj = object_input()
        binding = checker.binding_for(run_id=run_id, version_id=result['version_id'], obj=obj)
        report = checker.object_report(binding=binding, group=Group('g1', '样例一', ('u1',)),
            units=[Unit('u1', 'g1', '合成条目', obj['rows'][0]['fields'], {'row': 2})],
            scopes=[Scope('s1', '所有条目', 'each')],
            checks=[CheckItem('a', '登记单位', '核对单位', 's1'), CheckItem('b', '核对类别', '核对类别', 's1')],
            decisions=[ScopeDecision('u1', ['s1'], '已纳入', '在范围内')],
            cells=[Cell('a', 'u1', 'issue', '存在合成问题', unit_ids=['u1']),
                   Cell('b', 'u1', 'not_checked', '缺少原文', origin='host', gap='not_submitted')],
            pairs=[], basis=[], basis_gaps={}, ddi_package=None, result_scope='all')
        sealed = seal_submission(dict(output='synthetic output', output_object=report,
            trace=dict(evidence_floor=checker.evidence_floor(report))),
            run_id=run_id, version={'skill_version_id': result['version_id']}, original_input={})
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET output_object_json=%s,trace_json=%s WHERE run_id=%s",
                (json.dumps(report), json.dumps(sealed['trace']), run_id))
            detail = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)
            facts = detail['result_status_facts']
            self.assertEqual({key: value for key, value in facts.items() if key != 'summary'}, {
                'kind': 'check', 'state': 'incomplete', 'has_issues': True, 'needs_manual': False,
                'can_claim_clear': False, 'status_key': 'issue',
            })
            self.assertTrue(detail['result_completion']['pending'])
            conn.execute("UPDATE general_runs SET trace_json='{}' WHERE run_id=%s", (run_id,))
            detail = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)
            self.assertFalse(detail['result_status_facts']['has_issues'])
            self.assertFalse(detail['result_status_facts']['can_claim_clear'])

    def test_saved_current_item_report_with_scope_only_does_not_claim_clear(self):
        from app.services.check_result_completion import derive
        from app.services.common_result_exit_service import seal_submission
        from app.services.record_per_object_fanout import aggregate
        from app.services.saved_run_status import _project_saved_run
        from tests.unit.test_per_object_scope_service import ScopeValidation

        decisions, snapshot, _ = ScopeValidation().validate(n=21)
        result = seal_submission(aggregate(snapshot, {}, {}, scope_decisions=decisions),
                                 run_id='r', version={'skill_version_id': 'v'}, original_input={})
        report = result['output_object']
        completion = derive(report, status='success')
        self.assertEqual(report['completion']['assessed_pairs'], 0)
        self.assertEqual(completion['checked'], 84)
        self.assertTrue(completion['can_claim_clear'])
        row = dict(run_id='r', skill_version_id='v', status='success', output=result['output'],
                   trace_json=result['trace'], inputs_json={}, output_object_json=report, is_batch=False,
                   encounter_id='e', record_version_id='ev')
        facts = _project_saved_run(row)
        self.assertEqual(facts['kind'], 'check')
        self.assertEqual(facts['state'], 'complete')
        self.assertFalse(facts['can_claim_clear'])

    def test_writing_trial_status_uses_the_body_verification_downgrade(self):
        _, result = self.setup_version()
        run_id = self.trial(result)
        report = {'record_writing': {'checkpoint_version': 'fixture'}}
        before = dict(state='complete', label='已完成', record_writing=report['record_writing'])
        after = dict(state='incomplete', label='未完成',
                     record_writing=dict(reading={'completed': False}, sections={'expected': 1, 'completed': 1},
                                         segments={'unreviewed': 1}),
                     pending=[{'label': '正文', 'reason': '缺少已核对的正文', 'next_step': '人工核对'}])
        verified_author = dict(kind='sections', state='not_checked', sections=[], result_completion=after)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET output_object_json=%s,author_result_json=%s WHERE run_id=%s",
                         (json.dumps(report), json.dumps({'shape': {'kind': 'sections'}}), run_id))
            with patch('app.services.runtime_limit_visibility.safe_for_saved_run', return_value=before), \
                    patch('app.services.skill_result_view_service.author_view', return_value=verified_author):
                detail = _project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)
        self.assertEqual(detail['result_completion']['state'], 'incomplete')
        self.assertEqual(detail['result_view']['result_completion']['state'], 'incomplete')
        self.assertEqual(detail['result_status_facts']['kind'], 'other')
        self.assertEqual(detail['result_status_facts']['state'], 'incomplete')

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
