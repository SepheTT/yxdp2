"""Trial preparation is private and requires the exact scoped contract."""
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.api.v1 import skill_test as api
from app.schemas.auth import CurrentUser
from backend.tests.unit.test_check_runner_report import version


class TrialPrepareTests(unittest.TestCase):
    def user(self, role='member', user_id='author'):
        return CurrentUser(user_id=user_id, display_name=user_id, role=role, auth_method='debug')

    def test_owner_and_admin_exact_version_only(self):
        for role, owner, allowed in [('member', 'author', True), ('admin', 'other', True), ('member', 'other', False)]:
            with self.subTest(role=role, owner=owner), patch.object(api, 'fetch_one', side_effect=[dict(owner_user_id=owner), version()]):
                if allowed:
                    self.assertEqual(api._require_check_runner_trial_version(None, 'skill1', 'version1', self.user(role))['skill_version_id'], 'version1')
                else:
                    with self.assertRaises(HTTPException) as error:
                        api._require_check_runner_trial_version(None, 'skill1', 'version1', self.user(role))
                    self.assertEqual(error.exception.status_code, 404)

    def test_missing_or_legacy_version_rejected(self):
        for value in (None, {'skill_version_id': 'version1'}):
            with self.subTest(value=value), patch.object(api, 'fetch_one', side_effect=[dict(owner_user_id='author'), value]):
                with self.assertRaises(HTTPException):
                    api._require_check_runner_trial_version(None, 'skill1', 'version1', self.user())

    def test_inspect_uses_resource_acl_and_returns_exact_scope(self):
        with patch.object(api, 'fetch_one', side_effect=[dict(owner_user_id='author'), version()]), \
             patch('app.services.table_review_entry_service.file_path', return_value='sample.csv') as file, \
             patch('app.services.table_review_entry_service.inspect_table', return_value={'fields': {'名称': '名称'}}) as inspect:
            value = api.api_inspect_check_runner_trial('skill1', 'version1', api.CheckRunnerTrialInspectRequest(file_id='file1'), None, self.user())
        file.assert_called_once_with(None, 'file1', 'author', False)
        inspect.assert_called_once_with('sample.csv', None, generic=True)
        self.assertEqual(value['scopes'][0]['text'], '所有条目')

    def test_preview_uses_the_same_material_and_mapping_hash_as_trial(self):
        from app.services.check_runner import _trial_digest
        from backend.tests.unit.test_check_runner_trial import mapping
        material = dict(file_hash='hash1', structure_preview=dict(rows=1, objects=1, missing_group_keys=0),
                        objects=[dict(row_indices=[2], group_key='组1', gaps=[], rows=[dict(row=2, fields={'名称': '名称1'})])])
        with patch.object(api, 'fetch_one', side_effect=[dict(owner_user_id='author'), version()]), \
             patch('app.services.check_runner._trial_material', return_value=material) as read:
            result = api.api_preview_check_runner_trial('skill1', 'version1',
                api.CheckRunnerTrialPreviewRequest(file_id='file1', mapping=mapping()), None, self.user())
        options = read.call_args.args[3]
        self.assertEqual(result['mapping_hash'], _trial_digest(options.mapping.model_dump()))
        self.assertEqual(result['file_hash'], 'hash1')
        self.assertTrue(result['ready'])
        self.assertEqual(result['samples'][0]['rows'], [2])

    def test_invalid_mapping_cannot_reach_material(self):
        with patch.object(api, 'fetch_one', side_effect=[dict(owner_user_id='author'), version()]), \
             patch('app.services.check_runner._trial_material') as read:
            with self.assertRaises(HTTPException) as error:
                api.api_preview_check_runner_trial('skill1', 'version1',
                    api.CheckRunnerTrialPreviewRequest(file_id='file1', mapping={}), None, self.user())
        self.assertEqual(error.exception.status_code, 422)
        read.assert_not_called()
