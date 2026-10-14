"""Storage guard regressions: logical keys survive obsolete shadow paths."""
import hashlib
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fitz

from app.core.storage import LocalStorageBackend, StorageKeyError
from app.services import content_deployment_service as deployment
from app.services import table_review_entry_service as tables
from app.services import terminology_collection as terminology
from app.services import upload_service as uploads
from app.services.content_release_contract import ContentReleaseError, canonical_json_bytes, sha256_uri


class StorageKeyConsumerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = LocalStorageBackend(Path(tmp.name))
        self.key = 'uploads/example.pdf'
        with fitz.open() as pdf:
            pdf.new_page()
            self.data = pdf.tobytes()
        self.storage.save(self.key, self.data)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.row = dict(file_id='file', storage_backend='local', storage_key=self.key,
                        stored_path='/obsolete/storage/example.pdf', file_sha256=self.sha,
                        file_lifecycle='active', file_scope='system', visibility_scope='system',
                        kb_tier='system', doc_id='doc')
        for target, value in [('app.core.storage.get_settings', SimpleNamespace(file_resolver_mode='strict')),
                              ('app.core.storage.get_storage', self.storage)]:
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_knowledge_target_uses_key_and_preserves_hash_drift_error(self):
        refs = dict(kb_doc_id='doc', file_id='file', source_sha256='sha256:' + self.sha,
                    knowledge_metadata={})
        with patch.object(deployment, 'fetch_one', return_value=self.row) as fetch:
            deployment._check_general_knowledge_refs(None, refs)
            self.assertIn('f.storage_key', fetch.call_args.args[1])
            self.storage.save(self.key, b'drift')
            with self.assertRaisesRegex(ContentReleaseError, 'general_knowledge_target_file_drift'):
                deployment._check_general_knowledge_refs(None, refs)

    def test_document_reuse_uses_key_and_keeps_system_scope_boundary(self):
        metadata = dict(source_sha256='sha256:' + self.sha)
        with patch.object(deployment, 'fetch_all', return_value=[self.row]) as fetch:
            self.assertEqual(deployment._general_document_candidate(None, metadata, 'actor'), self.row)
            self.assertIn('f.storage_key', fetch.call_args.args[1])
            self.row['file_scope'] = 'user'
            self.assertIsNone(deployment._general_document_candidate(None, metadata, 'actor'))

    def test_knowledge_consumers_reject_unsafe_key_with_existing_error_codes(self):
        self.row['storage_key'] = '../outside.pdf'
        with patch.object(deployment, 'fetch_one', return_value=self.row), \
             patch.object(deployment, 'fetch_all', return_value=[self.row]):
            with self.assertRaisesRegex(ContentReleaseError, 'general_knowledge_target_file_drift'):
                deployment._check_general_knowledge_refs(None, dict(kb_doc_id='doc', file_id='file',
                    source_sha256='sha256:' + self.sha, knowledge_metadata={}))
            with self.assertRaisesRegex(ContentReleaseError, 'general_knowledge_file_unreadable'):
                deployment._general_document_candidate(None, dict(source_sha256='sha256:' + self.sha), 'actor')

    def test_material_fingerprint_uses_key_and_preserves_fingerprint_shape(self):
        inputs = dict(input_files=['file'], input_text='synthetic', _table_review={})
        expected = sha256_uri(canonical_json_bytes(dict(inputs={k: v for k, v in inputs.items() if k != '_table_review'},
            files=[dict(file_id='file', sha256='sha256:' + self.sha)])))
        with patch.object(deployment, 'fetch_one', return_value=self.row) as fetch:
            self.assertEqual(deployment._general_material_fingerprint(None, inputs), expected)
            self.assertIn('storage_key', fetch.call_args.args[1])
            self.row['storage_key'] = '../outside.pdf'
            with self.assertRaisesRegex(ContentReleaseError, 'general_proof_material_unreadable'):
                deployment._general_material_fingerprint(None, inputs)

    def test_table_entry_keeps_acl_resolver_and_uses_key(self):
        from app.services import general_task_service
        with patch.object(general_task_service, 'fetch_all', return_value=[self.row]) as fetch:
            self.assertEqual(tables.file_path(None, 'file', 'actor', False), self.storage.local_path(self.key))
            self.assertIn("lifecycle_status = 'active'", fetch.call_args.args[1])
            self.assertIn('actor', fetch.call_args.args[2])
            fetch.return_value = []
            with self.assertRaisesRegex(ValueError, 'not found or is not visible'):
                tables.file_path(None, 'file', 'other', False)

    def test_terminology_hash_and_pdf_read_use_same_resolved_key(self):
        version = dict(self.row, version_id='version', document_id='document', parse_run_id='parse', uploaded_by='actor')
        inv = MagicMock(coverage=Counter())
        with patch.object(terminology, '_version', return_value=version), \
             patch.object(terminology, 'fetch_one', side_effect=[dict(parse_run_id='parse'), None]), \
             patch.object(terminology, 'fetch_all', return_value=[]), \
             patch.object(terminology.vocabulary, 'select_for_version', return_value=dict(
                 identity=dict(scope_id='public'), snapshot={})), \
             patch.object(terminology, '_scan_unmapped_units'):
            terminology.scan_patient(None, inv, dict(version_id='version'), None)
        self.assertEqual(inv.coverage['requested_pages'], 1)
        self.assertEqual(inv.coverage['requested_versions'], 1)
        self.assertIn('generation_missing', [call.args[0] for call in inv.gap.call_args_list])
        self.assertNotIn('source_file_unavailable', [call.args[0] for call in inv.gap.call_args_list])

    def test_terminology_rejects_unsafe_key_before_reading_or_selecting_vocabulary(self):
        version = dict(self.row, version_id='version', parse_run_id='parse', storage_key='../outside.pdf')
        inv = MagicMock(coverage=Counter())
        with patch.object(terminology, '_version', return_value=version), \
             patch.object(terminology.vocabulary, 'select_for_version') as select:
            terminology.scan_patient(None, inv, dict(version_id='version'), None)
            select.assert_not_called()
        self.assertEqual(inv.gap.call_args.args[0], 'STORAGE_KEY_PATH_TRAVERSAL')

    def test_stored_registration_preserves_snapshot_location_identity_and_bytes(self):
        key = 'patient_record_snapshots/version/original.json'
        data = b'{"synthetic":true}'
        self.storage.save(key, data)
        with patch.object(uploads, 'get_storage', return_value=self.storage), patch.object(uploads, 'execute') as execute:
            row = uploads.register_stored_file(None, file_id='file', storage_key=key,
                original_name='hospital-record.json', file_sha256=hashlib.sha256(data).hexdigest(),
                file_size_bytes=len(data), user_id='actor', source_channel='patient_record_snapshot', created_at='now')
        self.assertEqual(row['file_id'], 'file')
        self.assertEqual(row['storage_key'], key)
        self.assertEqual(row['owner_user_id'], 'actor')
        self.assertEqual(row['visibility_scope'], 'user')
        self.assertIsNone(row['storage_last_checked_at'])
        self.assertEqual(self.storage.local_path(key).read_bytes(), data)
        self.assertEqual(execute.call_count, 1)

    def test_stored_registration_rejects_absolute_and_traversal_keys_before_insert(self):
        with patch.object(uploads, 'execute') as execute:
            for key in ['/outside.json', '../outside.json']:
                with self.subTest(key=key), self.assertRaises(StorageKeyError):
                    uploads.register_stored_file(None, file_id='file', storage_key=key,
                        original_name='hospital-record.json', file_sha256=self.sha, file_size_bytes=1,
                        user_id='actor', source_channel='patient_record_snapshot', created_at='now')
            execute.assert_not_called()

    def test_copied_registration_failure_cleans_only_new_copy(self):
        source = self.storage.local_path(self.key)
        with patch.object(uploads, 'get_storage', return_value=self.storage), \
             patch.object(uploads, 'execute', side_effect=RuntimeError('registration failed')):
            with self.assertRaisesRegex(RuntimeError, 'registration failed'):
                uploads.register_copied_file(None, source_path=source, original_name='copy.pdf',
                    user_id='actor', source_channel='content_release')
        self.assertEqual(source.read_bytes(), self.data)
        self.assertEqual(list(source.parent.iterdir()), [source])
