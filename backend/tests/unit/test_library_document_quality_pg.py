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

    def test_rejected_version_is_skipped_by_repair_and_batch_rebuild(self):
        from app.services import kb_service
        from app.services.document_ocr_quality import REJECT_CODE, UNRELIABLE
        fid, did = self.file([REJECT_CODE])
        run_id = f"rejected-{did}"
        receipt = {"outcome": UNRELIABLE, "hits": [{"page": 2, "reason": "repeat_loop", "source_id": "unit"}]}
        self.conn.execute("""INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
            source_file_sha256,parse_strategy,parse_status,created_by,created_at,updated_at,ocr_quality_json)
            VALUES(%s,%s,%s,%s,'mineru_table_first','success','test','test','test',%s::jsonb)""",
            (run_id, did, fid, fid, json.dumps(receipt)))
        self.conn.execute("""UPDATE kb_documents SET latest_parse_run_id=%s,index_status='failed',
            availability_state='failed',is_searchable=FALSE WHERE doc_id=%s""", (run_id, did))
        issue, = quality_summaries(self.conn, [fid])[fid]["issues"]
        self.assertEqual((issue["action"], issue["pages"], issue["reviewable"]), ("upload_clear_copy", [2], False))
        rows = kb_service._fetch_no_chunk_repair_candidates(self.conn, 10_000)
        self.assertNotIn(did, {row["doc_id"] for row in rows})
        with patch.object(kb_service, "enqueue_canonical_ingest") as enqueue:
            # Only this fixture could match; avoid enqueueing unrelated rows in shared test databases.
            with patch.object(kb_service, "fetch_all", side_effect=lambda conn, sql: conn.execute(
                f"SELECT * FROM ({sql}) candidate WHERE candidate.doc_id=%s", (did,),
            ).fetchall()):
                result = kb_service.batch_enqueue_failed_reindex(self.conn)
            self.assertEqual(result["enqueued"], 0)
            enqueue.assert_not_called()
        self.conn.execute("UPDATE files SET file_sha256=%s WHERE file_id=%s", ("new-" + fid, fid))
        rows = kb_service._fetch_no_chunk_repair_candidates(self.conn, 10_000)
        self.assertIn(did, {row["doc_id"] for row in rows})

    def test_partial_receipt_stays_repairable_and_only_active_run_is_used_for_answers(self):
        from app.services import kb_service
        from app.services.document_ocr_quality import PARTIAL_CODE
        from app.services.source_qa_service import _freeze_ocr_coverage

        fid, did = self.file([PARTIAL_CODE])
        active, candidate = f"active-{did}", f"candidate-{did}"
        for run_id, outcome, page in ((active, "partial", 2), (candidate, "unreliable", 5)):
            receipt = {"outcome": outcome, "hits": [{"page": page, "reason": "repeat_loop", "source_id": "unit"}]}
            self.conn.execute("""INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
                source_file_sha256,parse_strategy,parse_status,created_by,created_at,updated_at,ocr_quality_json)
                VALUES(%s,%s,%s,%s,'mineru_table_first','success','test','test','test',%s::jsonb)""",
                (run_id, did, fid, fid, json.dumps(receipt)))
        self.conn.execute("UPDATE kb_documents SET active_parse_run_id=%s,latest_parse_run_id=%s WHERE doc_id=%s",
                          (active, candidate, did))
        partial, = quality_summaries(self.conn, [fid])[fid]["issues"]
        self.assertEqual((partial["code"], partial["pages"], partial["action"]), (PARTIAL_CODE, [2], "upload_clear_copy"))
        allowed = self.conn.execute(f"SELECT {kb_service._OCR_QUALITY_REPAIR_ALLOWED_SQL} AS allowed FROM kb_documents d WHERE d.doc_id=%s",
                                    (did,)).fetchone()
        self.assertTrue(allowed["allowed"])
        self.conn.execute("UPDATE kb_documents SET index_status='failed' WHERE doc_id=%s", (did,))
        from app.services import document_ingest_request_service as requests

        def create_without_delivering(conn, *, job_action, **kwargs):
            return requests.create_ingest_request(conn, **kwargs)

        with patch.object(kb_service, "enqueue_canonical_ingest", side_effect=create_without_delivering):
            queued = kb_service.reindex_kb_document(self.conn, doc_id=did, current_user_id=self.user,
                                                    current_user_role="admin")
        stored = self.conn.execute("""SELECT target_parse_run_id,operation_kind FROM document_ingest_requests
                                      WHERE request_id=%s""", (queued["request_id"],)).fetchone()
        self.assertEqual(dict(target_parse_run_id=active, operation_kind="projection_repair"), stored)
        self.assertEqual("unreliable", self.conn.execute("""SELECT ocr_quality_json->>'outcome' AS outcome
            FROM document_parse_runs WHERE parse_run_id=%s""", (candidate,)).fetchone()["outcome"])
        self.assertEqual(active, self.conn.execute("SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s",
                                                 (did,)).fetchone()["active_parse_run_id"])
        coverage = _freeze_ocr_coverage(self.conn, actor=self.user, is_admin=True, question="请按第2页回答",
            scope={"doc_ids": [did]}, context={"documents": [dict(source_document_id=did, parse_run_id=active,
                retrieval_projection_id="p1", document_title="合成质量资料")]})
        item, = coverage
        self.assertEqual((item["pages"], item["parse_run_id"], item["named"]), ([2], active, True))

    def test_failed_first_ingest_only_describes_candidate_pages(self):
        from app.services.library_document_quality_service import CANDIDATE_PARTIAL_CODE

        fid, did = self.file()
        run_id = f"candidate-{did}"
        receipt = {"outcome": "partial", "hits": [{"page": 2, "reason": "repeat_loop", "source_id": "unit"}]}
        self.conn.execute("""INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
            source_file_sha256,parse_strategy,parse_status,created_by,created_at,updated_at,ocr_quality_json)
            VALUES(%s,%s,%s,%s,'mineru_table_first','success','test','test','test',%s::jsonb)""",
            (run_id, did, fid, fid, json.dumps(receipt)))
        self.conn.execute("""INSERT INTO document_ingest_requests(request_id,source_document_id,operation_kind,
            request_status,target_parse_run_id,created_at,updated_at)
            VALUES(%s,%s,'ensure','failed',%s,'test','test')""", (f"req-{did}", did, run_id))
        self.conn.execute("""UPDATE kb_documents SET latest_parse_run_id=%s,index_status='failed',is_searchable=FALSE
            WHERE doc_id=%s""", (run_id, did))
        issues = {issue["code"]: issue for issue in quality_summaries(self.conn, [fid])[fid]["issues"]}
        self.assertIn("recognition_failed", issues)
        self.assertEqual([2], issues[CANDIDATE_PARTIAL_CODE]["pages"])
        self.assertIn("尚未用于问答", issues[CANDIDATE_PARTIAL_CODE]["description"])
