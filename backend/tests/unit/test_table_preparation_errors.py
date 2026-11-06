from tests.support import test_env  # noqa: F401
import tempfile
import asyncio
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from fastapi import HTTPException
from app.services.table_prescription_material import prepare_table_prescriptions
from app.api.v1.skill_runs import preview_table_review_endpoint, start_table_review_endpoint, TableReviewStartRequest


class TablePreparationErrors(unittest.TestCase):
    def test_header_only_table_names_empty_data_instead_of_mapping(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'empty.csv'; path.write_text('名称\n')
            with self.assertRaisesRegex(ValueError, '^empty_data_rows$'):
                prepare_table_prescriptions(path,file_id='f',sheet='CSV',header_rows=[1],data_start_row=2,column_mapping={'名称':'A'},mapping_version='user-table-coordinates/v1')

    def test_preview_preserves_structural_error_code(self):
        with patch('app.services.table_review_entry_service.require_workflow', return_value={'version':{}}), \
             patch('app.services.table_review_entry_service.preview', side_effect=ValueError('empty_data_rows')):
            with self.assertRaises(HTTPException) as caught:
                preview_table_review_endpoint(SimpleNamespace(skill_id='s',skill_version_id='v',file_id='f',mapping={}),
                    conn=object(),current_user=SimpleNamespace(user_id='u',role='admin'))
        self.assertEqual(caught.exception.detail, 'empty_data_rows')

    def test_start_preserves_structural_error_with_and_without_chat_origin(self):
        for origin in (None, dict(session_id='session', client_request_id='00000000-0000-4000-8000-000000000001', user_text='检查表格')):
            with self.subTest(chat=bool(origin)):
                payload = TableReviewStartRequest(skill_id='s', skill_version_id='v', file_id='f',
                    mapping={}, material_hash='hash', chat_origin=origin)
                with patch('app.api.v1.skill_runs.get_settings', return_value=SimpleNamespace(skill_runs_create_accept=True)), \
                     patch('app.services.chat_skill_run_service.validate_chat_origin', return_value=object()), \
                     patch('app.services.chat_skill_run_service.lock_and_replay_chat_launch', return_value=None), \
                     patch('app.services.table_review_entry_service.require_workflow', return_value={'version': {}}), \
                     patch('app.services.table_review_entry_service.preview', side_effect=ValueError('empty_data_rows')), \
                     patch('app.api.v1.skill_runs.create_skill_run', new_callable=AsyncMock) as create:
                    with self.assertRaises(HTTPException) as caught:
                        asyncio.run(start_table_review_endpoint(payload, conn=object(),
                            current_user=SimpleNamespace(user_id='u', role='member')))
                    self.assertEqual((caught.exception.status_code, caught.exception.detail), (422, 'empty_data_rows'))
                    create.assert_not_awaited()

    def test_chat_start_keeps_confirmed_material_request_and_verified_origin(self):
        import json
        conn, verified = object(), object()
        actor = SimpleNamespace(user_id='u', role='member')
        payload = TableReviewStartRequest(skill_id='s', skill_version_id='v', file_id='f',
            mapping={'sheet': 'CSV'}, material_hash='hash',
            chat_origin=dict(session_id='session', client_request_id='00000000-0000-4000-8000-000000000001', user_text='检查表格'))
        with patch('app.api.v1.skill_runs.get_settings', return_value=SimpleNamespace(skill_runs_create_accept=True)), \
             patch('app.services.chat_skill_run_service.validate_chat_origin', return_value=verified) as validate, \
             patch('app.services.chat_skill_run_service.lock_and_replay_chat_launch', return_value=None), \
             patch('app.services.table_review_entry_service.require_workflow', return_value={'version': {}}), \
             patch('app.services.table_review_entry_service.preview', return_value={'ready': True, 'material_hash': 'hash'}), \
             patch('app.api.v1.skill_runs.create_skill_run', new_callable=AsyncMock, return_value={'run_id': 'r'}) as create:
            asyncio.run(start_table_review_endpoint(payload, conn=conn, current_user=actor))
        request = create.await_args.args[1]
        self.assertEqual(request.general_input, {'file': 'f', 'mapping': json.dumps(payload.mapping, ensure_ascii=False)})
        self.assertEqual(request.input_files, ['f'])
        self.assertEqual(request.runtime_options.options, {'table_material_hash': 'hash'})
        self.assertIs(create.await_args.kwargs['chat_launch'], verified)
        self.assertEqual(validate.call_args.kwargs['launch_kind'], 'table')
        self.assertNotIn('chat_origin', validate.call_args.kwargs['business_request'])
