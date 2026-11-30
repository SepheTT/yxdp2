"""Exact-version form recovery through real isolated PG and existing mocked apply."""
from tests.support import test_env  # noqa: F401

from pathlib import Path
import unittest
from uuid import uuid4

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_service as forms
from app.services import capability_library_service as library
from tests.unit import test_authoring_form_compile_pg as fixture


class ContinueEditFormPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp

    # Reopening a published version to revise it in the old form stays open for kinds
    # that are not retired; an independent single-file version reopens read-only.
    def create(self, processing='encounter', **fields):
        return fixture.FormCompilePGTests.create(self, processing, **fields)
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    row = fixture.FormCompilePGTests.row

    def reopen(self, result, **kwargs):
        with self.connection() as conn:
            return forms.reopen_version_form(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                create_request_id=kwargs.pop('request_id', str(uuid4())), user_id=kwargs.pop('user_id', self.user),
                is_admin=kwargs.pop('is_admin', True), **kwargs)

    def edit(self, draft, notes):
        form = AuthoringFormInput(**draft['form'])
        form.notes = notes
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                                     form=form, user_id=self.user)

    def test_current_editing_and_generated_drafts_resume_without_copy(self):
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        editing = self.edit(draft, '尚未生成的填写')
        self.assertEqual(self.reopen(first)['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(self.reopen(first)['form']['notes'], '尚未生成的填写')
        self.prepare(editing)
        resumed = self.reopen(first)
        self.assertEqual(resumed['state'], 'generated')
        self.assertEqual(resumed['form_draft_id'], draft['form_draft_id'])

    def test_published_baseline_revision_keeps_entire_old_row_and_directory(self):
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        # Synthetic test-schema publication state; no product publish endpoint.
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (first['version_id'],))
            conn.commit()
        before = self.row(first)
        old_bytes = (Path(before['bundle_root_path']) / 'SKILL.md').read_bytes()
        resumed = self.reopen(first)
        updated = self.edit(resumed, '发布后修订原文')
        second = self.generate(updated, self.prepare(updated))
        self.assertEqual(second['skill_id'], first['skill_id'])
        self.assertNotEqual(second['version_id'], first['version_id'])
        self.assertFalse(self.row(second)['is_published'])
        self.assertEqual(self.row(first), before)
        self.assertEqual((Path(before['bundle_root_path']) / 'SKILL.md').read_bytes(), old_bytes)

    def test_historical_version_forks_exact_source_and_retains_other_branch(self):
        draft = self.create(notes='最初版本的原文')
        first = self.generate(draft, self.prepare(draft))
        updated = self.edit(draft, '第二版本的原文')
        second = self.generate(updated, self.prepare(updated))
        request_id = str(uuid4())
        fork = self.reopen(first, request_id=request_id)
        self.assertNotEqual(fork['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(fork['form']['notes'], '最初版本的原文')
        self.assertEqual(self.reopen(first, request_id=request_id)['form_draft_id'], fork['form_draft_id'])
        revised = self.edit(fork, '基于最初版本另修')
        third = self.generate(revised, self.prepare(revised))
        self.assertEqual(third['skill_id'], first['skill_id'])
        self.assertNotIn(third['version_id'], [first['version_id'], second['version_id']])
        self.assertIn('第二版本的原文', self.row(second)['logic_notes'])
        with self.connection() as conn:
            other = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user)
        self.assertEqual(other['form']['notes'], '第二版本的原文')

    def test_admin_reopens_others_published_and_draft_as_own_revision(self):
        for published in (False, True):
            with self.subTest(published=published):
                author = self.user
                draft = self.create(notes='精确版本原文')
                first = self.generate(draft, self.prepare(draft))
                if published:
                    with self.connection() as conn:
                        conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (first['version_id'],))
                        conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (first['skill_id'],))
                        conn.commit()
                # Unfinished owner prose must not become the admin's baseline.
                self.edit(draft, '原作者尚未生成的修改')
                before = self.row(first)
                old_bytes = (Path(before['bundle_root_path']) / 'SKILL.md').read_bytes()
                with self.connection() as conn:
                    original = forms._owned(conn, draft['form_draft_id'], author)
                    contract = library.get_capability_editor(conn, skill_id=first['skill_id'], version_id=first['version_id'],
                        subject={'user_id': 'other-admin', 'role': 'admin'})
                self.assertEqual(contract['blocked_reason'], 'legacy_authoring_read_only')  # batch 3
                with self.connection() as conn:
                    for admin_id in ('other-admin', 'second-admin'):
                        conn.execute('''INSERT INTO users SELECT (jsonb_populate_record(NULL::users,
                            to_jsonb(u) || jsonb_build_object('user_id',%s::text,'username',%s::text,'email',NULL,'role','admin'))).*
                            FROM users u WHERE user_id=%s ON CONFLICT DO NOTHING''', (admin_id, admin_id, author))
                        conn.commit()
                request_id = original['create_request_id']
                fork = self.reopen(first, user_id='other-admin', request_id=request_id)
                self.assertNotEqual(fork['form_draft_id'], draft['form_draft_id'])
                self.assertEqual(fork['form']['notes'], '精确版本原文')
                self.assertEqual(self.reopen(first, user_id='other-admin', request_id=request_id)['form_draft_id'], fork['form_draft_id'])
                second_admin = self.reopen(first, user_id='second-admin', request_id=request_id)
                self.assertNotEqual(second_admin['form_draft_id'], fork['form_draft_id'])
                with self.connection() as conn:
                    self.assertEqual(forms._owned(conn, fork['form_draft_id'], 'other-admin')['owner_user_id'], 'other-admin')
                    with self.assertRaisesRegex(forms.AuthoringFormError, 'form_not_found'):
                        forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id='other-admin', is_admin=True)
                    with self.assertRaisesRegex(forms.AuthoringFormError, 'form_not_found'):
                        forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=original['revision'],
                            form=AuthoringFormInput(**draft['form']), user_id='other-admin', is_admin=True)
                try:
                    self.user = 'other-admin'
                    updated = self.edit(fork, '管理员修订')
                    prepared = self.prepare(updated)
                    second = self.generate(updated, prepared)
                    self.assertEqual(self.generate(updated, prepared), second)
                finally:
                    self.user = author
                self.assertEqual(second['skill_id'], first['skill_id'])
                self.assertNotEqual(second['version_id'], first['version_id'])
                self.assertFalse(self.row(second)['is_published'])
                self.assertEqual(self.row(first), before)
                self.assertEqual((Path(before['bundle_root_path']) / 'SKILL.md').read_bytes(), old_bytes)
                with self.connection() as conn:
                    self.assertEqual(forms._owned(conn, draft['form_draft_id'], author), original)
                    owner = conn.execute('SELECT owner_user_id FROM skills WHERE skill_id=%s', (first['skill_id'],)).fetchone()
                    self.assertEqual(owner['owner_user_id'], author)

    def test_nonadmin_nonowner_cannot_reopen_or_read_private_editor_version(self):
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_not_found'):
            self.reopen(first, user_id='other', is_admin=False)
        with self.connection() as conn:
            for version_id in (first['version_id'], 'private-version-does-not-exist'):
                contract = library.get_capability_editor(conn, skill_id=first['skill_id'], version_id=version_id,
                    subject={'user_id': 'other', 'role': 'member'})
                self.assertEqual(contract, {'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'not_owner'})

    def test_managed_asset_blocks_editor_and_form_reopen(self):
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET authoring_meta_json=(authoring_meta_json::jsonb || %s::jsonb)::text WHERE skill_version_id=%s",
                ('{"content_release":{"schema_version":"content_release_general_install/v1"}}', first['version_id']))
            conn.commit()
            contract = library.get_capability_editor(conn, skill_id=first['skill_id'], version_id=first['version_id'],
                subject={'user_id': self.user, 'role': 'admin'})
        self.assertEqual(contract['blocked_reason'], 'content_release_managed')
        with self.assertRaisesRegex(forms.AuthoringFormError, 'content_release_managed'):
            self.reopen(first)

    def test_http_editor_and_reopen_are_exact_version_and_owner_scoped(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router as form_router
        from app.api.v1.capability_library import router as editor_router
        from app.schemas.auth import CurrentUser
        app = FastAPI()
        app.include_router(form_router, prefix='/api/v1')
        app.include_router(editor_router, prefix='/api/v1')
        def connection():
            with self.connection() as conn:
                yield conn
                conn.commit()
        app.dependency_overrides[get_db] = connection
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'admin', 'test', 'test', 'standard')
        client = TestClient(app)
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        url = f"/api/v1/capability-library/{first['skill_id']}/editor?version_id={first['version_id']}"
        result = client.get(url)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['data']['blocked_reason'], 'legacy_authoring_read_only')  # batch 3
        payload = dict(skill_id=first['skill_id'], version_id=first['version_id'], create_request_id=str(uuid4()))
        response = client.post('/api/v1/general-authoring/forms/reopen', json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(client.post('/api/v1/general-authoring/forms/reopen', json={**payload, 'base': {}}).status_code, 422)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('other', 'admin', 'test', 'test', 'standard')
        self.assertEqual(client.get(url).json()['data']['blocked_reason'], 'legacy_authoring_read_only')
        admin_fork = client.post('/api/v1/general-authoring/forms/reopen', json=payload)
        self.assertEqual(admin_fork.status_code, 200)
        self.assertNotEqual(admin_fork.json()['data']['form_draft_id'], draft['form_draft_id'])
        self.assertEqual(client.get('/api/v1/general-authoring/forms/' + draft['form_draft_id']).status_code, 404)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('other', 'member', 'test', 'test', 'standard')
        self.assertEqual(client.get(url).json()['data'], {'editor_kind': 'none', 'editor_url': None, 'blocked_reason': 'not_owner'})
        self.assertEqual(client.post('/api/v1/general-authoring/forms/reopen', json=payload).status_code, 404)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'viewer', 'test', 'test', 'standard')
        self.assertEqual(client.post('/api/v1/general-authoring/forms/reopen', json=payload).status_code, 403)


if __name__ == '__main__':
    unittest.main()
