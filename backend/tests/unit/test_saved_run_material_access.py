"""Saved output survives unavailable bytes; execution still validates its inputs."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase, mock
from pathlib import Path
import hashlib
import tempfile
import sqlite3

from fastapi import HTTPException
from app.services import table_review_service as table
from app.services.material_blocks import supplements
from app.services import document_section_organize as document


class SavedTableAccess(TestCase):
    def context(self, *, role='member', actor='owner'):
        stack = ExitStack()
        marker = dict(kind='user_table_review/v1', inputs=dict(file='f'), sources=[])
        stack.enter_context(mock.patch.object(table, 'marker_for', return_value=(dict(user_id='owner'), marker)))
        stack.enter_context(mock.patch('app.services.patient_record_run_context.load_user',
            return_value=SimpleNamespace(user_id=actor, role=role)))
        stack.enter_context(mock.patch('app.services.table_review_entry_service.file_path',
            side_effect=ValueError('original_file_unavailable')))
        stack.enter_context(mock.patch.object(table, 'cited_sources', return_value=[]))
        return stack

    def test_missing_input_does_not_deny_saved_result_to_owner_or_admin(self):
        for role, actor in [('member', 'owner'), ('admin', 'admin')]:
            with self.subTest(role=role), self.context(role=role, actor=actor):
                self.assertEqual(table.read_access(object(), 'run', actor), (True, None))

    def test_other_user_stays_denied(self):
        with self.context(actor='other'):
            self.assertEqual(table.read_access(object(), 'run', 'other'), (True, 'TABLE_REVIEW_ACCESS_DENIED'))

    def test_execution_still_rejects_missing_input(self):
        with self.context():
            self.assertEqual(table.execution_access(object(), 'run', 'owner'), (True, 'TABLE_REVIEW_ACCESS_DENIED'))

    def test_running_table_objects_revalidate_through_execution_gate(self):
        from app.services.check_items_contract import table_host_input, ItemIdentityError
        with mock.patch('app.core.database.fetch_one', return_value={'parent_run_id': 'parent', 'user_id': 'owner'}), \
                mock.patch.object(table, 'read_access', side_effect=AssertionError('execution must not use history read ACL')), \
                mock.patch.object(table, 'execution_access', return_value=(True, 'TABLE_REVIEW_ACCESS_DENIED')) as strict:
            with self.assertRaisesRegex(ItemIdentityError, 'check_items_table_access_invalid'):
                table_host_input(object(), 'child', '', {'parent_run_id': 'parent', 'item_key': 'item'})
            strict.assert_called_once_with(mock.ANY, 'parent', 'owner')

    def test_missing_original_has_a_plain_language_notice(self):
        with mock.patch.object(table, 'fetch_one', return_value=None):
            self.assertEqual(table.original_material_notice(object(), {'inputs': {'file': 'gone'}}), '原始表格文件已不可用')

    def test_real_originals_availability_is_independent_of_viewer_visibility(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'synthetic.csv'
            path.write_bytes(b'original')
            row = dict(lifecycle_status='active', source_channel='legacy', file_sha256=hashlib.sha256(b'original').hexdigest())
            with mock.patch.object(table, 'fetch_one', return_value=row), \
                    mock.patch('app.core.storage.require_local_path', return_value=path):
                self.assertIsNone(table.original_material_notice(object(), {'inputs': {'file': 'f'}}))
                path.write_bytes(b'changed')
                self.assertEqual(table.original_material_notice(object(), {'inputs': {'file': 'f'}}), '原始表格文件已不可用')

    def test_revoked_kb_reference_still_denies_history(self):
        from app.services.general_workflow_v2_service import DependencyUnavailable
        with self.context(), mock.patch.object(table, 'cited_sources', return_value=[dict(document_id='kb', skill_version_id='v')]), \
                mock.patch('app.services.general_workflow_v2_service.DbDependencyResolver') as resolver:
            resolver.return_value._readable_document.side_effect = DependencyUnavailable('workflow_knowledge_unreadable', 'kb')
            self.assertEqual(table.read_access(object(), 'run', 'owner'), (True, 'TABLE_REVIEW_ACCESS_DENIED'))


class SupplementReportAccess(TestCase):
    def test_permission_only_read_survives_missing_bytes_but_source_read_does_not(self):
        user = SimpleNamespace(user_id='owner', role='member')
        row = {'file_id': 'f', 'source_channel': 'legacy', 'lifecycle_status': 'active'}
        with mock.patch('app.services.library_file_service._visibility_where', return_value=('TRUE', [])), \
                mock.patch.object(supplements, 'fetch_one', return_value=row), \
                mock.patch.object(supplements, 'require_local_path', side_effect=OSError('missing bytes')) as path:
            self.assertEqual(supplements.readable_file(object(), 'f', user, verify_content=False), (row, None))
            path.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'SUPPLEMENT_FILE_UNAVAILABLE'):
                supplements.readable_file(object(), 'f', user)

    def test_report_permission_does_not_read_or_hash_original_bytes(self):
        report = {'facts': [{'record_refs': [{'channel': 'supplemental_patient_data', 'file_id': 'f'}]}]}
        user = SimpleNamespace(user_id='owner', role='member')
        with mock.patch.object(supplements, 'fetch_one', return_value={'output_object_json': report}), \
                mock.patch.object(supplements, 'frozen_inputs', return_value=[]), \
                mock.patch.object(supplements, 'load_user', return_value=user), \
                mock.patch.object(supplements, 'readable_file', return_value=({}, None)) as readable:
            self.assertIsNone(supplements.check_report_access(object(), 'run', 'owner'))
        readable.assert_called_once_with(mock.ANY, 'f', user, verify_content=False)

    def test_revoked_supplement_permission_still_denies_saved_report(self):
        with mock.patch.object(supplements, 'fetch_one', return_value={'output_object_json': {'facts': []}}), \
                mock.patch.object(supplements, 'frozen_inputs', return_value=[{'file_id': 'f'}]), \
                mock.patch.object(supplements, 'load_user', return_value=SimpleNamespace(user_id='other', role='member')), \
                mock.patch.object(supplements, 'readable_file', side_effect=HTTPException(403, 'denied')):
            self.assertIn('SUPPLEMENT_REPORT_ACCESS_DENIED', supplements.check_report_access(object(), 'run', 'other'))


class SavedDocumentAccess(TestCase):
    def frozen_section(self):
        return {'identity': {'exact': {'doc_id': 'doc', 'active_projection_id': 'original'}}, 'primary': [{'end': 2}]}

    def run_row(self, frozen):
        marker = {'material_hash': document.digest([frozen])}
        return {'user_id': 'owner', 'skill_id': 'skill', 'inputs_json': {'_document_sections': marker}}

    def context(self, source=None, *, frozen=None):
        stack = ExitStack()
        if frozen is None:
            frozen = self.frozen_section()
        row = self.run_row(frozen)
        stack.enter_context(mock.patch.object(document, 'fetch_one', side_effect=[row, source, {'allowed': True}]))
        stack.enter_context(mock.patch('app.services.patient_record_run_context.load_user',
            return_value=SimpleNamespace(user_id='owner', role='member')))
        stack.enter_context(mock.patch('app.services.library_access_service._lookup_user_department', return_value=None))
        stack.enter_context(mock.patch('app.services.workflow_v2_iteration_store.items', return_value=[{'frozen_input_json': frozen}]))
        stack.enter_context(mock.patch.object(document, 'freeze_document', side_effect=ValueError('source_unavailable')))
        return stack

    def test_deleted_document_does_not_hide_saved_result_but_cannot_resume(self):
        with self.context():
            self.assertEqual(document.read_access(object(), 'run', 'owner'), (True, None))
        with self.context():
            self.assertEqual(document.execution_access(object(), 'run', 'owner'),
                (True, 'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE'))

    def test_existing_revoked_source_stays_denied(self):
        source = {'saved_doc_id': 'doc', 'file_id': 'f', 'lifecycle_status': 'active', 'source_channel': 'legacy'}
        with self.context(source), mock.patch('app.services.object_access_policy.check_object_read_access', return_value='access_denied'):
            self.assertEqual(document.read_access(object(), 'run', 'owner'), (True, 'DOCUMENT_SECTION_ACCESS_DENIED'))

    def test_revoked_document_tier_denies_even_if_backing_file_is_still_readable(self):
        source = {'saved_doc_id': 'doc', 'file_id': 'f', 'lifecycle_status': 'active', 'source_channel': 'legacy'}
        row = self.run_row(self.frozen_section())
        with self.context(source), mock.patch.object(document, 'fetch_one', side_effect=[row, source, None]), \
                mock.patch('app.services.object_access_policy.check_object_read_access', return_value=None):
            self.assertEqual(document.read_access(object(), 'run', 'owner'), (True, 'DOCUMENT_SECTION_ACCESS_DENIED'))

    def test_missing_frozen_source_id_is_not_treated_as_deleted(self):
        with self.context(frozen={'identity': None}):
            self.assertEqual(document.read_access(object(), 'run', 'owner'), (True, 'DOCUMENT_SECTION_ACCESS_DENIED'))

    def test_department_document_uses_live_reader_department(self):
        source = {'saved_doc_id': 'doc', 'file_id': 'f', 'lifecycle_status': 'active', 'source_channel': 'legacy'}
        row = self.run_row(self.frozen_section())
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE kb_documents(doc_id TEXT,kb_tier TEXT,department_id TEXT,owner_user_id TEXT,visibility_scope TEXT)')
            db.execute("INSERT INTO kb_documents VALUES ('doc','department','same-dept','other','user')")
            for department, expected in [('same-dept', None), ('other-dept', 'DOCUMENT_SECTION_ACCESS_DENIED')]:
                def fetch(conn, sql, params):
                    if 'FROM general_runs' in sql: return row
                    if 'LEFT JOIN files' in sql: return source
                    value = db.execute(sql.replace('%s', '?'), params).fetchone()
                    return {'doc_id': value[0]} if value else None
                with self.subTest(department=department), self.context(source), \
                        mock.patch.object(document, 'fetch_one', side_effect=fetch), \
                        mock.patch('app.services.library_access_service._lookup_user_department', return_value=department), \
                        mock.patch('app.services.object_access_policy.check_object_read_access', return_value=None):
                    self.assertEqual(document.read_access(object(), 'run', 'owner'), (True, expected))

    def test_saved_result_read_visits_current_acl_without_refreezing(self):
        source = {'saved_doc_id': 'doc', 'file_id': 'f', 'lifecycle_status': 'active', 'source_channel': 'legacy'}
        conn = object()
        with self.context(source), \
                mock.patch.object(document, 'freeze_document') as freeze, \
                mock.patch('app.services.object_access_policy.check_object_read_access', return_value=None) as file_access:
            self.assertEqual(document.read_access(conn, 'run', 'owner'), (True, None))
        freeze.assert_not_called()
        file_access.assert_called_once_with(conn, table_name='files', id_column='file_id', id_value='f', user_id='owner', role='member')

    def test_changed_frozen_content_or_source_is_rejected_before_lookup(self):
        for field, changed in [('primary', [{'end': 3}]), ('identity', {'exact': {'doc_id': 'other'}})]:
            with self.subTest(field=field):
                frozen = self.frozen_section()
                with self.context(frozen=frozen):
                    frozen[field] = changed
                    self.assertEqual(document.read_access(object(), 'run', 'owner'),
                        (True, 'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE'))
                    document.fetch_one.assert_called_once()
