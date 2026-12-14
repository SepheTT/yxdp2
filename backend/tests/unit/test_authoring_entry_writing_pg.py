"""Saved synthetic writing drafts and confirmation freshness in isolated PostgreSQL."""
from tests.support import test_env  # noqa: F401
from tests.support.old_form_freeze import keep_old_form_freeze

from copy import deepcopy
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_compile_service as compile
from app.services import authoring_form_service as forms
from app.services import authoring_assist_service as assist
from app.services.authoring_workspace_writing import retires_form
from tests.unit.test_authoring_entry_writing import writing_form
from tests.unit import test_authoring_form_pg as fixture


def create_workflow_writing_child(conn, raw, *, user_id, is_admin=False):
    # Old flows are read-only stored data now; their pending child stays editable.
    from tests.unit.legacy_workflow_fixture import legacy_workflow_form, pending_child

    child, _ = pending_child(conn, owner=user_id, is_admin=is_admin, step_id='report',
        form=AuthoringFormInput(purpose='准备报告', processing='material'),
        parent_form=legacy_workflow_form(cards=dict(schema_version='workflow_cards/v1', form_revision=0,
            steps=[dict(step_id='report', description='准备报告')])))
    return forms.update_form(conn, form_draft_id=child['form_draft_id'], expected_revision=child['revision'],
        form=AuthoringFormInput.model_validate(raw), user_id=user_id, is_admin=is_admin)


class WritingDraftPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.AuthoringFormPGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.AuthoringFormPGTests.tearDownClass.__func__)
    setUp = fixture.AuthoringFormPGTests.setUp
    connection = fixture.AuthoringFormPGTests.connection
    client = fixture.AuthoringFormPGTests.client
    path = fixture.AuthoringFormPGTests.path

    def create(self, form=None, client=None, request_id=None):
        if not retires_form(form or {}):
            return fixture.AuthoringFormPGTests.create(self, form, client, request_id)
        with self.connection() as conn:
            return create_workflow_writing_child(conn, form, user_id=self.owner)

    def test_ordinary_writing_create_is_read_only(self):
        keep_old_form_freeze(self)
        response = self.client().post('/api/v1/general-authoring/forms',
            json={'create_request_id': str(uuid4()), 'form': writing_form().model_dump()})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail']['code'], 'legacy_writing_read_only')

    def save(self, draft, form):
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=AuthoringFormInput.model_validate(form), user_id=self.owner)

    def confirm(self, draft):
        with self.connection() as conn:
            return assist.confirm_form_shape(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                shape=draft['form']['author_shape'], user_id=self.owner)

    def test_two_shapes_save_confirm_refresh_and_put_cannot_forge_receipt(self):
        for titles in (('基础资料', '用药经过', '后续事项'), ('住院过程', '出院情况')):
            draft = self.create(writing_form(titles).model_dump(), request_id=str(uuid4()))
            self.assertNotIn('author_shape_confirmation', draft['form'])
            confirmed = self.confirm(draft)
            receipt = confirmed['form']['author_shape_confirmation']
            with self.connection() as conn:
                loaded = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.owner)
            self.assertEqual(loaded['form'], confirmed['form'])
            forged = deepcopy(confirmed['form'])
            forged['writing_section_requirements']['writing_0'] += ' 多写一段。'
            forged['author_shape_confirmation'] = receipt
            saved = self.save(confirmed, forged)
            self.assertNotIn('author_shape_confirmation', saved['form'])
            self.assertNotEqual(saved['form']['output'], confirmed['form']['output'])

    def test_material_missing_policy_intent_and_original_words_changes_clear_confirmation(self):
        for key, value in (('input', '另一个材料范围'), ('notes', '保留全部缺失说明'),
                           ('basis', '新的作者参考要求'), ('creation_intent', {'kind': 'checking'}),
                           ('authoring_entry', {'original_text': '修改后的完整原话', 'route': 'encounter'})):
            draft = self.create(writing_form().model_dump(), request_id=str(uuid4()))
            draft = self.confirm(draft)
            changed = deepcopy(draft['form'])
            changed[key] = value
            saved = self.save(draft, changed)
            self.assertNotIn('author_shape_confirmation', saved['form'], key)

    def test_member_priority_edit_reorder_and_delete_clear_confirmation_and_stale_trial(self):
        from psycopg.types.json import Jsonb

        client = self.client()
        field = 'writing_section_source_priorities'
        priorities = {'writing_0': ['COURSE_RECORD', 'ADMISSION_RECORD']}
        draft = self.confirm(self.create({**writing_form().model_dump(), field: priorities}, client=client))
        self.assertEqual(draft['form'][field], priorities)
        available = {item['id']: item['label'] for item in draft['writing_source_options']}
        self.assertEqual(available['COURSE_RECORD'], '日常病程记录')
        self.assertNotIn('SUMMARY', available)
        self.assertNotIn('writing_source_options', draft['form'])
        item = next(item for item in client.get('/api/v1/general-authoring/forms').json()['data']['items']
            if item['form_draft_id'] == draft['form_draft_id'])
        self.assertNotIn('writing_source_options', item)
        with self.connection() as conn:
            conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                (Jsonb({'trial_rounds': [{'runs': [{'run_id': 'prior-trial', 'stale': False}]}]}), draft['form_draft_id']))
        changed = {**draft['form'], field: {'writing_0': list(reversed(priorities['writing_0']))}}
        response = client.put(self.path(draft), json={'expected_revision': draft['revision'], 'form': changed})
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()['data']
        self.assertEqual(saved['form'][field], changed[field])
        self.assertEqual(saved['form']['output'], draft['form']['output'])
        self.assertNotIn('author_shape_confirmation', saved['form'])
        self.assertTrue(saved['assist']['trial_rounds'][0]['runs'][0]['stale'])
        loaded = client.get(self.path(draft)).json()['data']
        self.assertEqual(loaded['form'], saved['form'])
        self.assertEqual(loaded['writing_source_options'], draft['writing_source_options'])
        saved = self.confirm(saved)
        form = {**saved['form'], field: {'writing_0': []}}
        cleared = self.save(saved, form)
        self.assertNotIn(field, cleared['form'])
        self.assertNotIn('author_shape_confirmation', cleared['form'])

    def test_invalid_priority_and_injected_catalogue_are_rejected_at_api(self):
        client = self.client()
        draft = self.create(writing_form().model_dump(), client=client)
        field = 'writing_section_source_priorities'
        for value in ({'unknown_chapter': ['COURSE_RECORD']}, {'writing_0': ['made_up']}, {'writing_0': 'CASE_COVER'}):
            response = client.put(self.path(draft), json={'expected_revision': draft['revision'],
                'form': {**draft['form'], field: value}})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()['detail'], 'writing_section_source_priorities_invalid')
        response = client.put(self.path(draft), json={'expected_revision': draft['revision'],
            'form': draft['form'], 'writing_source_options': [{'id': 'untrusted', 'label': '假来源'}]})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(client.get(self.path(draft)).json()['data']['revision'], draft['revision'])

    def test_date_slice_window_change_clears_confirmation_and_catalogue_is_downlinked(self):
        client = self.client()
        field = 'writing_section_date_slices'
        slices = {'writing_0': [dict(categories=['TEMPORARY_ORDER:MEDICATION', 'LONGTERM_ORDER:MEDICATION'],
            start='admission_day', from_day=0, to_day=0)]}
        draft = self.confirm(self.create({**writing_form().model_dump(), field: slices}, client=client))
        stored = draft['form'][field]['writing_0'][0]
        self.assertEqual(stored['categories'], ['LONGTERM_ORDER:MEDICATION', 'TEMPORARY_ORDER:MEDICATION'])
        self.assertIn('author_shape_confirmation', draft['form'])
        offered = {item['id']: item['label'] for item in draft['writing_slice_source_options']}
        self.assertEqual(offered['LONGTERM_ORDER:MEDICATION'], '长期医嘱里的用药')
        self.assertNotIn('writing_slice_source_options', draft['form'])
        # Same boxes in another order: the receipt stays.
        same = {**draft['form'], field: {'writing_0': [dict(stored, categories=list(reversed(stored['categories'])))]}}
        kept = self.save(draft, same)
        self.assertEqual(kept['form']['author_shape_confirmation'], draft['form']['author_shape_confirmation'])
        moved = {**kept['form'], field: {'writing_0': [dict(stored, to_day=1)]}}
        response = client.put(self.path(kept), json={'expected_revision': kept['revision'], 'form': moved})
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()['data']
        self.assertEqual(saved['form'][field]['writing_0'][0]['to_day'], 1)
        self.assertNotIn('author_shape_confirmation', saved['form'])
        self.assertEqual(client.get(self.path(saved)).json()['data']['form'], saved['form'])

    def test_invalid_date_slices_are_rejected_at_api(self):
        client = self.client()
        draft = self.create(writing_form().model_dump(), client=client)
        field = 'writing_section_date_slices'
        good = dict(categories=['LONGTERM_ORDER:MEDICATION'], start='admission_day', from_day=0, to_day=0)
        for value in ({'unknown_chapter': [good]}, {'writing_0': [dict(good, categories=['MADE:UP'])]},
                      {'writing_0': [dict(good, to_day=31)]}, {'writing_0': good},
                      {'writing_0': [dict(good, categories=[['LONGTERM_ORDER:MEDICATION']])]},
                      {'writing_0': [dict(good, categories=[{'id': 'LONGTERM_ORDER:MEDICATION'}])]}):
            response = client.put(self.path(draft), json={'expected_revision': draft['revision'],
                'form': {**draft['form'], field: value}})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()['detail'], 'writing_section_date_slices_invalid')
        self.assertEqual(client.get(self.path(draft)).json()['data']['revision'], draft['revision'])

    def test_create_cannot_forge_confirmation_and_empty_drafts_are_saveable(self):
        form = writing_form().model_dump()
        form['author_shape_confirmation'] = dict(shape_hash='a'*64, output_hash='b'*64)
        draft = self.create(form)
        self.assertNotIn('author_shape_confirmation', draft['form'])
        empty = self.save(draft, dict(creation_intent={'kind': 'writing'}, writing_section_requirements={}))
        self.assertEqual(empty['form']['writing_section_requirements'], {})

    def test_confirm_rejects_missing_extra_and_empty_requirements(self):
        for requirements in ({}, {'writing_0': '内容'}, {'writing_0': '内容', 'writing_1': ' '},
                             {'writing_0': '内容', 'writing_1': '内容', 'extra': '多余'}):
            draft = self.create(writing_form(requirements=requirements).model_dump(), request_id=str(uuid4()))
            with self.assertRaisesRegex(ValueError, 'writing_section_requirements'):
                self.confirm(draft)

    def test_unconfirmed_prepare_and_generation_reject_before_model_session_or_version_work(self):
        draft = self.create(writing_form().model_dump())
        with self.connection() as conn, patch.object(compile.sessions, '_brief_catalog', side_effect=AssertionError('no catalog/model work')):
            prepared = compile.prepare_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'], user_id=self.owner)
            self.assertEqual(prepared['issues'][0]['code'], 'form_shape_unconfirmed')
            self.assertIsNone(prepared.get('candidate'))
            with self.assertRaisesRegex(ValueError, 'form_shape_unconfirmed'):
                compile.generate_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                    prepared_hash='fake', checks_review_hash='fake', user_id=self.owner)

    def test_clarification_is_saveable_but_cannot_prepare_a_check(self):
        draft = self.create(dict(creation_intent={'kind': 'clarify'}))
        with self.connection() as conn:
            result = compile.prepare_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'], user_id=self.owner)
        self.assertEqual(result['issues'][0]['code'], 'writing_intent_required')

    def test_author_edit_invalidates_saved_trial_and_generation_revision(self):
        from psycopg.types.json import Jsonb
        draft = self.confirm(self.create(writing_form().model_dump()))
        assist_state = dict(trial_rounds=[dict(runs=[dict(run_id='synthetic-trial', stale=False)])])
        with self.connection() as conn:
            conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s',
                (Jsonb(assist_state), draft['form_draft_id']))
        changed = {**draft['form'], 'notes': '新缺失表达要求'}
        saved = self.save(draft, changed)
        self.assertTrue(saved['assist']['trial_rounds'][0]['runs'][0]['stale'])
        self.assertEqual(saved['revision'], draft['revision'] + 1)
        self.assertNotIn('generation', saved)

    def test_extra_describe_columns_survive_save_refresh_and_chapter_edit_once(self):
        raw = writing_form().model_dump()
        raw.update(notes='原来的缺失表达。', checks='每种药写监护指标。', steps='按时间顺序整理。')
        expected = raw['notes'] + '\n\n' + raw['checks'] + '\n\n' + raw['steps']
        draft = self.create(raw)
        self.assertEqual(draft['form']['notes'], expected)
        self.assertEqual((draft['form']['checks'], draft['form']['steps']), ('', ''))
        with self.connection() as conn:
            loaded = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.owner)
        self.assertEqual(loaded['form']['notes'], expected)
        loaded['form']['author_shape']['sections'][0]['title'] = '新的章名'
        saved = self.save(loaded, loaded['form'])
        self.assertEqual(saved['form']['notes'], expected)


if __name__ == '__main__':
    unittest.main()
