"""Quality progress never changes source safety or mistakes acknowledgement for repair."""
import unittest
from unittest.mock import MagicMock, patch
from app.services import library_document_quality_service as quality


def row(**values):
    return dict(dict(file_id='f1', doc_id='d1', file_sha256='bytes1', active_parse_run_id='parse1',
                active_retrieval_projection_id='projection1', identity_card_revision=2,
                parse_status='success', index_status='success', ingest_warning_codes_json='[]'),
                **values)


class QualitySummaryTests(unittest.TestCase):
    def test_normal_exclusions_and_recognition_notice_are_not_tasks(self):
        result = quality.summarize(row(ingest_warning_codes_json='["program_recognized_unreviewed","figure_structure_unverified"]', excluded_unit_count=9))
        self.assertEqual(result['state'], 'clear')
        self.assertEqual(result['issues'], [])

    def test_label_pending_and_explicit_conflict_cannot_be_acknowledged(self):
        for values in ({'identity_needs_review':True}, {'document_identity_conflict':{'code':'filename_body_subject_conflict'}}):
            with self.subTest(values=values):
                result = quality.summarize(row(**values))
                self.assertEqual(result['state'], 'needs_attention')
                self.assertFalse(result['can_mark_reviewed'])

    def test_review_records_progress_without_removing_limits(self):
        data = row(ingest_warning_codes_json='["table_structure_unverified"]')
        before = quality.summarize(data)
        receipt = {'fingerprint':before['fingerprint'], 'reviewed_by':'admin', 'reviewed_at':'2026-11-18'}
        after = quality.summarize(data, receipt)
        self.assertEqual(after['state'], 'reviewed_with_limits')
        self.assertEqual(after['issues'], before['issues'])
        self.assertEqual(after['reviewed_at'], '2026-11-18')
        self.assertFalse(after['can_mark_reviewed'])

    def test_new_parse_and_file_bytes_invalidate_review(self):
        data = row(ingest_warning_codes_json='["table_structure_unverified"]')
        receipt = {'fingerprint':quality.summarize(data)['fingerprint']}
        for key in ('active_parse_run_id', 'active_retrieval_projection_id', 'file_sha256', 'identity_card_revision'):
            changed = dict(data, **{key:99 if key=='identity_card_revision' else 'new'})
            self.assertEqual(quality.summarize(changed, receipt)['state'], 'needs_attention')

    def test_missing_body_and_failure_stay_pending_even_with_matching_receipt(self):
        for data in (row(ingest_warning_codes_json='["page_content_missing","table_structure_unverified"]'),
                     row(parse_status='failed'), row(index_status='failed')):
            receipt = {'fingerprint':quality.summarize(data)['fingerprint']}
            result = quality.summarize(data, receipt)
            self.assertEqual(result['state'], 'needs_attention')
            self.assertFalse(result['can_mark_reviewed'])

    def test_unknown_warnings_do_not_silently_become_reviewable(self):
        result = quality.summarize(row(ingest_warning_codes_json='["new_unknown_warning"]'))
        self.assertEqual(result['issues'], [])

    def test_no_document_is_not_applicable(self):
        self.assertEqual(quality.summarize({'file_id':'f1'})['state'], 'not_applicable')

    def test_review_rejects_stale_version_and_hard_problem(self):
        data = row(ingest_warning_codes_json='["table_structure_unverified"]')
        with patch.object(quality, 'fetch_all', return_value=[]), patch.object(quality, 'load_quality_rows', return_value=[data]):
            with self.assertRaisesRegex(ValueError, 'QUALITY_VERSION_CHANGED'):
                quality.mark_reviewed(object(), file_id='f1', actor='u1', fingerprint='old')
        data['ingest_warning_codes_json']='["page_content_missing"]'
        with patch.object(quality, 'fetch_all', return_value=[]), patch.object(quality, 'load_quality_rows', return_value=[data]):
            with self.assertRaisesRegex(ValueError, 'QUALITY_REPAIR_REQUIRED'):
                quality.mark_reviewed(object(), file_id='f1', actor='u1', fingerprint=quality.summarize(data)['fingerprint'])

    def test_review_persists_only_version_and_actor_without_source_text(self):
        data = row(ingest_warning_codes_json='["table_structure_unverified"]')
        conn = MagicMock()
        with patch.object(quality, 'fetch_all', return_value=[]), patch.object(quality, 'load_quality_rows', return_value=[data]):
            result = quality.mark_reviewed(conn, file_id='f1', actor='u1', fingerprint=quality.summarize(data)['fingerprint'])
        self.assertEqual(result['state'], 'reviewed_with_limits')
        sql, params = conn.execute.call_args.args
        self.assertIn('system_settings', sql)
        self.assertEqual(params[0], 'library_quality_review:f1')
        import json
        self.assertEqual(set(json.loads(params[1])), {'fingerprint', 'reviewed_by', 'reviewed_at'})
        self.assertEqual(json.loads(params[1])['reviewed_by'], 'u1')


class QualityReviewApiTests(unittest.TestCase):
    def request(self, role='member', owner='u1', visible=True, state='active'):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1 import library
        from app.api.deps import get_current_user, get_db
        from app.schemas.auth import CurrentUser
        app = FastAPI()
        app.include_router(library.router)
        conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('u1', role, 'test', 'test')
        get_file = MagicMock(return_value=dict(file_id='f1', visibility_scope='user', owner_user_id=owner, lifecycle_status=state))
        if not visible:
            get_file.side_effect = ValueError('FILE_NOT_FOUND')
        with patch.object(library, 'get_file_or_raise', get_file), patch.object(library, '_ensure_system_kb_file_write_enabled'), patch.object(quality, 'mark_reviewed', return_value={'state':'reviewed_with_limits'}) as mark:
            response = TestClient(app).post('/library/files/f1/quality-review', json={'fingerprint':'a'*64})
        return response, mark, conn

    def test_viewer_foreign_file_deleted_and_unreadable_cannot_write(self):
        for args, status in (({'role':'viewer'},403), ({'owner':'other'},403), ({'visible':False},404), ({'state':'deleted'},404)):
            with self.subTest(args=args):
                response, mark, conn = self.request(**args)
                self.assertEqual(response.status_code, status)
                mark.assert_not_called()
                conn.commit.assert_not_called()

    def test_owner_and_admin_can_record_progress(self):
        for args in ({}, {'role':'admin', 'owner':'other'}):
            response, mark, conn = self.request(**args)
            self.assertEqual(response.status_code, 200)
            mark.assert_called_once()
            conn.commit.assert_called_once()
