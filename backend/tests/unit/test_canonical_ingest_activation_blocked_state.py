"""Regression contract for a verified canonical run blocked before activation."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestActivationBlockedState(unittest.TestCase):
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
