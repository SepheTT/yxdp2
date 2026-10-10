"""Form-only script asset transport, using the existing member/library owner."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import library
from app.schemas.auth import CurrentUser
from app.services.upload_service import UploadBatchResult, ALLOWED_EXTENSIONS


class AuthoringFormUploadTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(library.router, prefix='/api/v1')
        self.user = CurrentUser('form-owner', 'member', 'Test', 'test', 'standard')
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.saved_bytes = []

        def save(conn, **kwargs):
            records = []
            for file in kwargs['files']:
                if kwargs['check_extension'] and Path(file.filename).suffix not in ALLOWED_EXTENSIONS:
                    return UploadBatchResult(skipped=[{'original_name': file.filename, 'reason': 'skipped_unsupported'}])
                self.saved_bytes.append((file.filename, file.file.read(), kwargs))
                records.append({'file_id': file.filename, 'original_name': file.filename})
            return UploadBatchResult(uploaded=records)

        self.save = self.stack.enter_context(patch.object(library, 'save_uploaded_files', side_effect=save))
        self.doc = self.stack.enter_context(patch.object(library, 'create_pending_kb_document', return_value={'doc_id': 'doc'}))
        self.enqueue = self.stack.enter_context(patch.object(library, 'enqueue_library_ingest'))
        self.worker = self.stack.enter_context(patch('app.services.ingest_service._is_worker_alive', return_value=True))
        self.inline = self.stack.enter_context(patch.object(library, 'extract_inline_context', side_effect=AssertionError('no inline execution')))
        self.stack.enter_context(patch.object(library, 'build_upload_response', side_effect=lambda conn, records: records))
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def upload(self, names, **data):
        return self.client.post('/api/v1/library/files/upload', data={'upload_origin': 'authoring_form', **data},
            files=[('files', (name, b'  original\r\nprint(1)\n', 'application/octet-stream')) for name in names])

    def test_four_script_extensions_are_original_private_library_assets_without_ingest(self):
        result = self.upload(['a.py', 'a.sh', 'a.js', 'a.mjs'])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(len(result.json()['data']['files']), 4)
        for name, raw, args in self.saved_bytes:
            self.assertEqual(raw, b'  original\r\nprint(1)\n')
            self.assertEqual(args['source_channel'], 'authoring_form_upload')
            self.assertEqual(args['owner_user_id'], 'form-owner')
            self.assertEqual(args['visibility_scope'], 'user')
            self.assertFalse(args['check_extension'])
        self.doc.assert_not_called(); self.enqueue.assert_not_called(); self.inline.assert_not_called(); self.worker.assert_not_called()

    def test_unsupported_type_is_refused_before_any_save_even_in_mixed_batch(self):
        for name in ['run.exe', 'database.sqlite', 'blob.bin']:
            result = self.upload(['ok.py', name])
            self.assertEqual(result.status_code, 400, result.text)
        self.save.assert_not_called()

    def test_ordinary_library_and_chat_upload_do_not_gain_script_support(self):
        for origin in ['library', 'chat']:
            result = self.upload(['a.py'], upload_origin=origin)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()['data']['files'], [])
            self.assertEqual(result.json()['data']['summary']['skipped_unsupported'], 1)
        self.assertTrue(all(call.kwargs['check_extension'] for call in self.save.call_args_list))

    def test_all_form_assets_skip_document_creation_parsing_and_worker_checks(self):
        result = self.upload(['a.py', 'example.md', 'sample.png', 'guide.pdf', 'template.docx'])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(len(result.json()['data']['files']), 5)
        self.doc.assert_not_called(); self.enqueue.assert_not_called()
        self.inline.assert_not_called(); self.worker.assert_not_called()

    def test_ordinary_library_document_still_creates_document_and_enqueues(self):
        result = self.upload(['example.md'], upload_origin='library')
        self.assertEqual(result.status_code, 200, result.text)
        self.doc.assert_called_once(); self.enqueue.assert_called_once()
        self.worker.assert_called_once(); self.inline.assert_not_called()

    def test_form_origin_cannot_write_system_scope_or_system_knowledge_category(self):
        for data in [{'visibility_scope': 'system'}, {'library_category': 'system_knowledge_base'}]:
            result = self.upload(['a.py'], **data)
            self.assertEqual(result.status_code, 400, result.text)
        self.save.assert_not_called()

    def test_member_permission_is_required_before_upload(self):
        self.user = CurrentUser('viewer', 'viewer', 'Test', 'test', 'standard')
        result = self.upload(['a.py'])
        self.assertEqual(result.status_code, 403, result.text)
        self.save.assert_not_called()
