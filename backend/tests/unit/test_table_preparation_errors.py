from tests.support import test_env  # noqa: F401
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from fastapi import HTTPException
from app.services.table_prescription_material import prepare_table_prescriptions
from app.api.v1.skill_runs import preview_table_review_endpoint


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
