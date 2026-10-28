"""Rerun mapping is lossless and retains the existing run/resource access boundary."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException
from app.api.v1.skill_runs import reuse_table_review_mapping_endpoint
from app.schemas.auth import CurrentUser
from app.services import table_review_service as table


class ReuseMappingTests(TestCase):
    def setUp(self):
        self.mapping = {'sheet': '原表', 'header_rows': [2, 3], 'data_start_row': 4,
                        'column_mapping': {'序号': 'B', '名称': 'A'},
                        'mapping_version': 'user-table-coordinates/v1',
                        'group_key_field': '序号', 'group_continuation': 'previous',
                        'supply_days_mapping': {'raw_name': '名称'},
                        'tool_inputs': {'lookup': {'name': {'extract_from': '名称'}}}}
        self.marker = {'kind': 'user_table_review/v1',
                       'inputs': {'file': 'synthetic-file', 'mapping': json.dumps(self.mapping)}}
        self.user = CurrentUser(user_id='owner', display_name='synthetic', role='member', auth_method='debug')

    def read(self, skill_id='wrapper', actor=None, resource_error=None, marker=True):
        actor = actor or self.user
        row = {'user_id': 'owner', 'skill_id': skill_id,
               'inputs_json': json.dumps({'_table_review': self.marker} if marker else {})}
        with patch.object(table, 'fetch_one', return_value=row), \
                patch('app.services.patient_record_run_context.load_user',
                      return_value=SimpleNamespace(user_id=actor.user_id, role=actor.role)), \
                patch.object(table, 'read_access', return_value=(True, resource_error)) as access:
            response = reuse_table_review_mapping_endpoint('prior', None, actor)
            access.assert_called_once_with(None, 'prior', actor.user_id)
            return response['data']

    def test_complete_mapping_for_wrapper_and_direct_table_workflow(self):
        for skill_id in ('wrapper', 'direct-table-workflow'):
            with self.subTest(skill_id=skill_id):
                self.assertEqual(self.read(skill_id), self.mapping)

    def test_other_member_cannot_read_mapping(self):
        other = CurrentUser(user_id='other', display_name='other', role='member', auth_method='debug')
        with self.assertRaises(HTTPException) as error:
            self.read(actor=other)
        self.assertEqual(error.exception.status_code, 403)

    def test_admin_still_requires_current_resource_access(self):
        admin = CurrentUser(user_id='admin', display_name='admin', role='admin', auth_method='debug')
        self.assertEqual(self.read(actor=admin), self.mapping)
        with self.assertRaises(HTTPException) as error:
            self.read(actor=admin, resource_error='TABLE_REVIEW_ACCESS_DENIED')
        self.assertEqual(error.exception.status_code, 403)

    def test_legacy_run_without_table_marker_is_rejected(self):
        with self.assertRaises(HTTPException) as error:
            self.read(marker=False)
        self.assertEqual(error.exception.status_code, 409)
