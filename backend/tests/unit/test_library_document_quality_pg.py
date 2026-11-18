"""Real SQL and closure on synthetic rows. Run through the shared PG test lock."""
from tests.support import test_env  # noqa: F401
import json
import unittest
import uuid
from unittest.mock import patch

from app.core.database import get_conn
from app.services.library_document_quality_service import quality_summaries, mark_reviewed
from app.services.library_file_service import list_library_files


class LibraryQualityPgTests(unittest.TestCase):
    def setUp(self):
        self.context = get_conn()
        self.conn = self.context.__enter__()
        self.user = 'quality-' + uuid.uuid4().hex
        for target, value in (
            ('refresh_storage_status_for_rows', lambda conn, rows: rows),
            ('resolve_document_knowledge_availability', lambda conn: {}),
            ('_attach_document_source_qa_summary', lambda *args, **kwargs: None),
        ):
            mock = patch('app.services.library_file_service.' + target, side_effect=value)
            mock.start()
            self.addCleanup(mock.stop)

    def tearDown(self):
        self.conn.rollback()
        self.context.__exit__(None, None, None)

    def file(self, warnings=(), owner=None):
        fid, did = uuid.uuid4().hex, uuid.uuid4().hex
        self.conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,
            file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope,
            storage_backend,storage_status,lifecycle_status)
            VALUES(%s,%s,'/tmp/synthetic-quality',%s,%s,20,'library_upload',
                   'test',%s,'user','local','available','active')''',
            (fid, self.user + '.pdf', f'docquality-test/{fid}.pdf', fid, owner or self.user))
        self.conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (did,))
        self.conn.execute('''INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
            source_channel,upload_status,parse_status,index_status,is_searchable,created_at,ingest_warning_codes_json)
            VALUES(%s,'合成质量资料','other',%s,'library_upload','success','success','success',TRUE,'test',%s)''',
            (did, fid, json.dumps(list(warnings))))
        return fid, did

    def listing(self, **kwargs):
        return list_library_files(self.conn, user_id=self.user, q=self.user, quality_state='needs_attention', **kwargs)

    def test_filter_total_pages_and_visibility_share_the_real_predicate(self):
        expected = {self.file(['table_structure_unverified'])[0] for _ in range(3)}
        self.file(); self.file(['program_recognized_unreviewed', 'figure_structure_unverified'])
        self.file(['table_structure_unverified'], owner='another-' + self.user)
        pages = [self.listing(page=n, page_size=2) for n in (1, 2)]
        self.assertEqual([p['total'] for p in pages], [3, 3])
        self.assertEqual([len(p['items']) for p in pages], [2, 1])
        self.assertEqual({i['file_id'] for p in pages for i in p['items']}, expected)
        self.assertTrue(all(i['document_quality']['state'] == 'needs_attention' for p in pages for i in p['items']))

    def test_review_reads_back_and_new_version_reopens_it(self):
        fid, did = self.file(['table_structure_unverified'])
        before = quality_summaries(self.conn, [fid])[fid]
        mark_reviewed(self.conn, file_id=fid, actor=self.user, fingerprint=before['fingerprint'])
        after = quality_summaries(self.conn, [fid])[fid]
        self.assertEqual(after['state'], 'reviewed_with_limits')
        self.assertEqual(after['issues'], before['issues'])
        self.assertEqual(self.listing()['total'], 0)
        self.conn.execute('UPDATE kb_documents SET identity_card_revision=identity_card_revision+1 WHERE doc_id=%s', (did,))
        self.assertEqual(self.listing()['total'], 1)
        self.assertEqual(quality_summaries(self.conn, [fid])[fid]['state'], 'needs_attention')

    def test_hard_issue_requires_real_signal_clearance(self):
        fid, did = self.file(['page_content_missing', 'table_structure_unverified'])
        summary = quality_summaries(self.conn, [fid])[fid]
        with self.assertRaisesRegex(ValueError, 'QUALITY_REPAIR_REQUIRED'):
            mark_reviewed(self.conn, file_id=fid, actor=self.user, fingerprint=summary['fingerprint'])
        # Simulates the existing repair path's updated signal; the new module
        # itself never rewrites a warning or counts local supplementation as full coverage.
        self.conn.execute("UPDATE kb_documents SET ingest_warning_codes_json='[]' WHERE doc_id=%s", (did,))
        self.assertEqual(quality_summaries(self.conn, [fid])[fid]['state'], 'clear')
        self.assertEqual(self.listing()['total'], 0)
