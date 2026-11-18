"""Executing a table batch checks the workbook bytes its objects were frozen from, never re-parses the workbook."""
from tests.support import test_env  # noqa: F401

import hashlib
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app.core.database import execute, get_conn, utc_now_iso
from app.services import table_review_service as service
from app.services.general_workflow_v2_service import DependencyUnavailable
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema

VERSION = 'version-1'
WORKBOOK = b'workbook bytes'


class TableReadAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='table_access')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def setUp(self):
        self.run_id = str(uuid.uuid4())
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'table.xlsx'
        self.file.write_bytes(WORKBOOK)
        marker = dict(kind='user_table_review/v1', inputs=dict(file='file-1', mapping='{}'), material_hash='h', sources=[])
        now = utc_now_iso()
        skill_id = str(uuid.uuid4())
        with get_conn() as conn:
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status,
                created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                (skill_id, 's', 's_' + skill_id[:8], 'drug', 'general', 'published', now, now))
            execute(conn, '''INSERT INTO general_runs(run_id, skill_id, user_id, input_text, inputs_json, status, created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)''', (self.run_id, skill_id, 'u1', '', json.dumps({'_table_review': marker}), 'success', now))
            conn.commit()

    def add_item(self, index, *, source_refs=(), file_hash=None, frozen=None):
        ref = dict(file_id='file-1', file_hash=file_hash or hashlib.sha256(WORKBOOK).hexdigest(), coordinate=f'A{index + 2}')
        frozen = dict(cell_refs={f'r{index}': ref}) if frozen is None else frozen
        now = utc_now_iso()
        with get_conn() as conn:
            execute(conn, '''INSERT INTO workflow_v2_iteration_items(parent_run_id, iteration_node_id, item_index, status,
                created_at, updated_at, profile, item_key, frozen_input_json, result_json)
                VALUES (%s,'review_objects',%s,'success',%s,%s,'user_table_review/v1',%s,%s,%s)''',
                (self.run_id, index, now, now, f'k{index}', json.dumps(frozen),
                 json.dumps(dict(child_run=dict(skill_version_id=VERSION, source_refs=list(source_refs))))))
            conn.commit()

    def read(self):
        resolver = mock.Mock()
        resolver._readable_document.side_effect = lambda doc_id: (
            {} if doc_id == 'kb-doc' else (_ for _ in ()).throw(DependencyUnavailable('workflow_knowledge_unreadable', doc_id)))
        with get_conn() as conn, \
                mock.patch('app.services.patient_record_run_context.load_user',
                           return_value=SimpleNamespace(user_id='u1', role='member')), \
                mock.patch('app.services.table_review_entry_service.file_path', return_value=self.file), \
                mock.patch('app.services.general_workflow_v2_service.DbDependencyResolver', return_value=resolver), \
                mock.patch('app.services.user_table_review.read_material', side_effect=AssertionError('workbook re-parsed')):
            return service.execution_access(conn, self.run_id, 'u1'), resolver

    def test_an_unchanged_workbook_is_readable_and_its_own_rules_are_not_kb_documents(self):
        self.add_item(0, source_refs=[dict(document_id='kb-doc'), dict(document_id=f'skill_rule:{VERSION}')])
        self.add_item(1, source_refs=[dict(document_id='kb-doc')])
        result, resolver = self.read()
        self.assertEqual(result, (True, None))
        resolver._readable_document.assert_called_once_with('kb-doc')

    def test_changed_bytes_or_an_object_from_other_bytes_deny(self):
        self.add_item(0)
        self.file.write_bytes(b'edited')
        self.assertEqual(self.read()[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))
        self.file.write_bytes(WORKBOOK)
        self.add_item(1, file_hash='other')
        self.assertEqual(self.read()[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))

    def test_no_objects_or_an_object_without_valid_cell_references_deny_instead_of_failing(self):
        self.assertEqual(self.read()[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))
        for frozen in (dict(cell_refs=None), dict(cell_refs=[1]), dict(cell_refs='x'), dict(cell_refs={}), {},
                       dict(cell_refs=dict(r='x')), dict(cell_refs=dict(r=dict(file_id='file-1')))):
            with self.subTest(frozen=frozen):
                self.setUp()
                self.add_item(0)
                self.add_item(1, frozen=frozen)
                self.assertEqual(self.read()[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))

    def test_a_malformed_cited_source_denies_instead_of_failing(self):
        for refs in (['kb-doc'], [dict(title='no id')]):
            with self.subTest(refs=refs):
                self.setUp()
                self.add_item(0, source_refs=refs)
                self.assertEqual(self.read()[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))

    def test_rules_of_another_version_or_an_unreadable_kb_document_deny(self):
        for index, refs in enumerate(([dict(document_id='skill_rule:other-version')], [dict(document_id='gone-doc')])):
            with self.subTest(refs=refs):
                self.setUp()
                self.add_item(index, source_refs=refs)
                self.assertEqual(self.read()[0], (True, 'TABLE_REVIEW_ACCESS_DENIED'))


if __name__ == '__main__':
    unittest.main()
