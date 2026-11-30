"""Raw form attachments: isolated PostgreSQL transport, ACL and DOM regression."""
from tests.support import test_env  # noqa: F401
from tests.support.old_form_freeze import lift_old_form_freeze
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import library
from app.schemas.auth import CurrentUser
from app.services import library_file_service as files
from app.services.authoring_bundle_asset_service import authorized_upload, _load_upload, BundleAssetError
from app.schemas.authoring_form import AuthoringFormInput
from app.services.authoring_form_service import create_form
from app.services.document_ingest_request_service import create_ingest_request
from tests.unit import test_authoring_form_pg as form_pg_fixture


class AuthoringAttachmentPGTests(unittest.TestCase):
    # Reuse the existing private full-schema fixture, without inheriting its tests.
    setUpClass = classmethod(form_pg_fixture.AuthoringFormPGTests.setUpClass.__func__)
    tearDownClass = classmethod(form_pg_fixture.AuthoringFormPGTests.tearDownClass.__func__)
    connection = form_pg_fixture.AuthoringFormPGTests.connection

    def setUp(self):
        lift_old_form_freeze(self)
        self.owner = 'attachment-' + uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','member','test','test')", (self.owner, self.owner))
        app = FastAPI()
        app.include_router(library.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.owner, 'member', 'test', 'test', 'standard')
        def connect():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = connect
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.raw = b'\x89PNG\r\n\x1a\noriginal\x00\xff'

    def upload(self, name='sample.png', raw=None, origin='authoring_form'):
        response = self.client.post('/api/v1/library/files/upload',
            data={'upload_origin': origin, 'library_category': 'my_files', 'visibility_scope': 'user'},
            files=[('files', (name, self.raw if raw is None else raw, 'application/octet-stream'))])
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']['files'][0]['file_id']

    def test_upload_creates_only_file_and_reads_exact_bytes_after_commit(self):
        with ExitStack() as guards:
            for name in ('create_pending_kb_document', 'enqueue_library_ingest', 'extract_inline_context'):
                guards.enter_context(patch.object(library, name, side_effect=AssertionError('raw asset must not parse')))
            for name, raw in [('sample.png', self.raw), ('guide.pdf', b'%PDF-original'),
                              ('example.md', b'original\r\n'), ('script.py', b'print(1)\r\n')]:
                fid = self.upload(name, raw)
                with self.connection() as conn:
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM kb_documents WHERE source_file_id=%s', (fid,)).fetchone()['n'], 0)
                    row = files.get_file_or_raise(conn, file_id=fid, user_id=self.owner)
                    self.assertEqual(row['source_channel'], 'authoring_form_upload')
                    self.assertEqual(_load_upload(authorized_upload(conn, file_id=fid, role='input_sample', user_id=self.owner)), raw)
        result = self.client.get('/api/v1/library/files', params={'category': 'my_files'})
        self.assertEqual(result.status_code, 200, result.text)
        items = result.json()['data']['items']
        self.assertEqual(len(items), 4)
        self.assertTrue(all(r['is_authoring_attachment'] for r in items))
        self.assertTrue(all(r['doc_id'] is None and r['parse_status'] is None and not r['is_searchable'] for r in items))

    def test_acl_and_archive_remain_live_byte_read_gates(self):
        fid = self.upload()
        with self.connection() as conn:
            with self.assertRaises(BundleAssetError):
                authorized_upload(conn, file_id=fid, role='input_sample', user_id='other-user')
            files.patch_library_file(conn, file_id=fid, user_id=self.owner, lifecycle_action='archive')
            with self.assertRaises(BundleAssetError):
                authorized_upload(conn, file_id=fid, role='input_sample', user_id=self.owner)
            files.patch_library_file(conn, file_id=fid, user_id=self.owner, lifecycle_action='restore')
            self.assertEqual(_load_upload(authorized_upload(conn, file_id=fid, role='input_sample', user_id=self.owner)), self.raw)

    def test_explicit_reprocess_is_available_and_restores_document_status(self):
        fid = self.upload('example.md', b'Explicit knowledge document')
        with patch('app.services.ingest_service.enqueue_library_ingest', return_value='pending') as enqueue:
            with self.connection() as conn:
                result = files.reprocess_file(conn, file_id=fid, user_id=self.owner)
            enqueue.assert_called_once()
        self.assertTrue(result['doc_id'])
        listing = self.client.get('/api/v1/library/files', params={'category': 'my_files'}).json()['data']['items']
        row = next(r for r in listing if r['file_id'] == fid)
        self.assertFalse(row['is_authoring_attachment'])
        self.assertEqual(row['parse_status'], 'pending')

    def test_same_bytes_can_be_explicitly_uploaded_as_library_knowledge(self):
        raw = b'Same bytes, separate explicit purpose'
        attachment = self.upload('same.md', raw)
        with patch.object(library, 'enqueue_library_ingest') as enqueue, \
                patch('app.services.ingest_service._is_worker_alive', return_value=True):
            document_file = self.upload('same.md', raw, origin='library')
            enqueue.assert_called_once()
        self.assertNotEqual(attachment, document_file)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM kb_documents WHERE source_file_id=%s', (attachment,)).fetchone()['n'], 0)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM kb_documents WHERE source_file_id=%s', (document_file,)).fetchone()['n'], 1)
            self.assertEqual(_load_upload(authorized_upload(conn, file_id=attachment, role='input_sample', user_id=self.owner)), raw)

    def legacy_file(self, *, referenced=True, reason='unsupported_source_type: .png', origin='library'):
        with patch.object(library, 'enqueue_library_ingest'), patch('app.services.ingest_service._is_worker_alive', return_value=True):
            fid = self.upload('legacy-' + uuid4().hex + '.png', self.raw + uuid4().bytes, origin=origin)
        with self.connection() as conn:
            conn.execute("UPDATE kb_documents SET parse_status='failed',index_status='failed',availability_state='failed',last_parse_error_text=%s WHERE source_file_id=%s", (reason, fid))
            if referenced:
                create_form(conn, create_request_id=str(uuid4()), user_id=self.owner,
                    form=AuthoringFormInput(assets=[dict(file_id=fid, role='input_sample')]))
        return fid

    def test_historical_failure_is_neutral_without_rewriting_document_or_requests(self):
        fid = self.legacy_file()
        with self.connection() as conn:
            before = conn.execute('SELECT * FROM kb_documents WHERE source_file_id=%s', (fid,)).fetchone()
            request = create_ingest_request(conn, doc_id=before['doc_id'], created_by='startup_repair')
            conn.execute("UPDATE document_ingest_requests SET request_status='failed',failure_code='unsupported_source_type' WHERE request_id=%s", (request['request_id'],))
            before = conn.execute('SELECT * FROM kb_documents WHERE source_file_id=%s', (fid,)).fetchone()
            requests_before = conn.execute('SELECT * FROM document_ingest_requests WHERE source_document_id=%s', (before['doc_id'],)).fetchall()
        listing = self.client.get('/api/v1/library/files', params={'category': 'my_files'}).json()['data']['items']
        row = next(r for r in listing if r['file_id'] == fid)
        self.assertTrue(row['is_authoring_attachment'])
        self.assertEqual(row['parse_status'], 'failed', 'retain the raw audit state')
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT * FROM kb_documents WHERE source_file_id=%s', (fid,)).fetchone(), before)
            self.assertEqual(conn.execute('SELECT * FROM document_ingest_requests WHERE source_document_id=%s', (before['doc_id'],)).fetchall(), requests_before)

    def test_ordinary_failed_uploads_and_explicit_reparse_keep_failure_status(self):
        ordinary = self.legacy_file(referenced=False)
        parse_error = self.legacy_file(reason='parser_failed')
        explicit = self.legacy_file()
        with self.connection() as conn:
            doc = conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s', (explicit,)).fetchone()
            request = create_ingest_request(conn, doc_id=doc['doc_id'], operation_kind='reparse', created_by='library_reprocess:' + self.owner)
            conn.execute("UPDATE document_ingest_requests SET request_status='failed' WHERE request_id=%s", (request['request_id'],))
        listing = self.client.get('/api/v1/library/files', params={'category': 'my_files'}).json()['data']['items']
        for fid in (ordinary, parse_error, explicit):
            row = next(r for r in listing if r['file_id'] == fid)
            self.assertFalse(row['is_authoring_attachment'])
            self.assertEqual(row['parse_status'], 'failed')


class AuthoringAttachmentDOMTests(unittest.TestCase):
    def test_file_table_neutral_attachments_and_ordinary_failures(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run([str(deps / '.bin/tsx'), 'src/components/library/FileTable.documentKnowledgeColumn.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('FileTable 文档知识 column DOM test: passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
