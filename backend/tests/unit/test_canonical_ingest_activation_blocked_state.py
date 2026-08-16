"""Regression contract for a verified canonical run blocked before activation."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestActivationBlockedState(unittest.TestCase):
    @patch("app.services.canonical_ingest_service.requests.finish_request_fenced")
    @patch("app.services.canonical_ingest_service.requests.assert_lease")
    @patch("app.services.canonical_ingest_service.fetch_one")
    @patch("app.services.canonical_ingest_service.execute")
    def test_failed_rebuild_restores_active_document_to_success(
        self, mock_execute, mock_fetch_one, mock_assert_lease, _mock_finish
    ):
        from app.services.canonical_ingest_service import _record_failure

        mock_assert_lease.return_value = {
            "target_projection_id": None,
            "target_structure_annotation_id": None,
        }
        mock_fetch_one.return_value = {
            "active_parse_run_id": "parse-active",
            "ingest_warning_codes_json": "[]",
        }
        self.assertTrue(
            _record_failure(
                MagicMock(),
                doc_id="doc-1",
                request_id="request-1",
                lease_owner_token="owner",
                lease_epoch=1,
                stage="parser_completed",
                code="index_failed",
                detail="boom",
            )
        )
        document_sql = mock_execute.call_args_list[0].args[1]
        self.assertIn("parse_status = 'success'", document_sql)
        self.assertIn("availability_state", document_sql)
        self.assertIn("active_job_id = NULL", document_sql)

    @patch("app.services.canonical_ingest_service.execute")
    def test_verified_blocked_document_is_deferred_and_unlocked_not_requeued(self, mock_execute):
        from app.services.canonical_ingest_service import _restore_document_state_after_shadow

        _restore_document_state_after_shadow(MagicMock(), doc_id="doc-1")

        sql = mock_execute.call_args.args[1]
        params = mock_execute.call_args.args[2]
        self.assertIn("parse_status = 'success'", sql)
        self.assertIn("active_job_id = NULL", sql)
        self.assertIn("availability_state", sql)
        self.assertNotIn("index_status = 'ingest_deferred'", sql)
        self.assertEqual(params, ("deferred", "doc-1"))
