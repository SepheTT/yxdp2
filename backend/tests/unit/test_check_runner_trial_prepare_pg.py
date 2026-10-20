"""Private trial preparation against persisted versions; synthetic files only."""
from tests.support import test_env  # noqa: F401
import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
from app.api.v1 import skill_test as api
from app.schemas.auth import CurrentUser
from tests.unit import test_authoring_form_compile_pg as fixture


# Table skills compile to the item ledger by default (71ed333f8); the checker
# trial path only exists for the explicit CHECK_RUNNER_AUTHORING=1 fallback.
@patch.dict(os.environ, {'CHECK_RUNNER_AUTHORING': '1'})
class TrialPreparePGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp
    create = fixture.FormCompilePGTests.create
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate

    def test_exact_generated_version_owner_admin_and_legacy_boundaries(self):
        draft = self.create('table')
        result = self.generate(draft, self.prepare(draft))
        with self.connection() as conn:
            for role, user, allowed in [('member', self.user, True), ('admin', 'admin1', True), ('member', 'other1', False)]:
                actor = CurrentUser(user_id=user, role=role, display_name='名称', auth_method='debug')
                with self.subTest(role=role, user=user):
                    if allowed:
                        value = api._require_check_runner_trial_version(conn, result['skill_id'], result['version_id'], actor)
                        self.assertEqual(value['skill_version_id'], result['version_id'])
                    else:
                        with self.assertRaises(HTTPException):
                            api._require_check_runner_trial_version(conn, result['skill_id'], result['version_id'], actor)
            with self.assertRaises(HTTPException):
                api._require_check_runner_trial_version(conn, result['skill_id'], 'other-version',
                    CurrentUser(user_id=self.user, role='member', display_name='名称', auth_method='debug'))
        legacy = self.create('material')
        old = self.generate(legacy, self.prepare(legacy))
        with self.connection() as conn, self.assertRaises(HTTPException):
            api._require_check_runner_trial_version(conn, old['skill_id'], old['version_id'],
                CurrentUser(user_id=self.user, role='member', display_name='名称', auth_method='debug'))

    def test_inspect_preview_and_resource_revocation(self):
        draft = self.create('table')
        result = self.generate(draft, self.prepare(draft))
        actor = CurrentUser(user_id=self.user, role='member', display_name='名称', auth_method='debug')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sample.csv'
            with path.open('w', newline='', encoding='utf-8') as handle:
                csv.writer(handle).writerows([['编号', '名称'], ['组1', '名称1'], ['', '名称2']])
            with self.connection() as conn, patch('app.services.table_review_entry_service.file_path', return_value=path):
                inspected = api.api_inspect_check_runner_trial(result['skill_id'], result['version_id'],
                    api.CheckRunnerTrialInspectRequest(file_id='file1'), conn, actor)
                mapping = inspected['mapping']
                mapping.update(group_key_field='编号', group_continuation='previous')
                preview = api.api_preview_check_runner_trial(result['skill_id'], result['version_id'],
                    api.CheckRunnerTrialPreviewRequest(file_id='file1', mapping=mapping), conn, actor)
                self.assertEqual(preview['counts']['rows'], 2)
                self.assertEqual(preview['counts']['objects'], 1)
                self.assertTrue(preview['mapping_hash'])
            with self.connection() as conn, patch('app.services.table_review_entry_service.file_path', side_effect=HTTPException(403, 'file_unavailable')):
                for request in (lambda: api.api_inspect_check_runner_trial(result['skill_id'], result['version_id'],
                    api.CheckRunnerTrialInspectRequest(file_id='file1'), conn, actor),
                    lambda: api.api_preview_check_runner_trial(result['skill_id'], result['version_id'],
                    api.CheckRunnerTrialPreviewRequest(file_id='file1', mapping=mapping), conn, actor)):
                    with self.assertRaises(HTTPException) as error:
                        request()
                    self.assertEqual(error.exception.status_code, 403)
