from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import MagicMock, patch


class CaseReviewPdfAdapterTests(unittest.TestCase):
    def _run_row(self) -> dict:
        return {
            "external_run_id": "11111111-1111-1111-1111-111111111111",
            "tenant_id": "tenant-1",
            "exposure_id": "exposure-1",
            "facade_user_id": "external_facade:tenant-1",
            "skill_id": "review-skill-1",
            "skill_version_id": "review-version-1",
            "mode": "production",
            "idempotency_key": "idem-1",
            "request_json": json.dumps(
                {
                    "input": {
                        "case_name": "case A",
                        "patient_id_masked": "patient-1",
                        "patient_context": {"chief_complaint": "fever"},
                    },
                    "options": {"client_reference_id": "client-1"},
                }
            ),
            "runtime_options_json": json.dumps(
                {
                    "selected_skill_ids": ["review-skill-1"],
                    "kb_doc_ids": ["doc-1", "doc-2"],
                    "strict_mode": True,
                }
            ),
        }











class ExternalFacadeWorkerReviewReconcileTests(unittest.TestCase):
    @patch("app.external.worker.fetch_one")
    @patch("app.external.worker.fetch_all")
    def test_reconcile_repairs_forward_reference_from_review_reverse_link(self, mock_fetch_all, mock_fetch_one):
        from app.external.worker import reconcile_external_run_refs

        mock_fetch_all.side_effect = [
            [{"external_run_id": "ext-1", "kind": "review_run", "run_id": "review-run-1"}],
            [],
            [],
        ]
        mock_fetch_one.return_value = {"external_run_id": "ext-1"}

        repaired = reconcile_external_run_refs(MagicMock())

        self.assertEqual(repaired, 1)
        self.assertEqual(json.loads(mock_fetch_one.call_args.args[2][0])["kind"], "review_run")

    @patch("app.external.worker.fetch_one")
    @patch("app.external.worker.fetch_all")
    def test_reconcile_marks_review_reverse_mismatch_inconsistent(self, mock_fetch_all, mock_fetch_one):
        from app.external.worker import reconcile_external_run_refs

        mock_fetch_all.side_effect = [
            [],
            [
                {
                    "external_run_id": "ext-1",
                    "internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}',
                    "facade_user_id": "external_facade:tenant-1",
                }
            ],
            [],
        ]
        mock_fetch_one.side_effect = [
            {"run_id": "review-run-1", "external_run_id": "other-ext", "owner_user_id": "external_facade:tenant-1"},
            {"external_run_id": "ext-1"},
        ]

        repaired = reconcile_external_run_refs(MagicMock())

        self.assertEqual(repaired, 1)
        self.assertIn("INCONSISTENT_INTERNAL_REF", mock_fetch_one.call_args.args[2][0])

    @patch("app.external.worker.logger.exception")
    @patch("app.external.worker._mark_external_failed")
    @patch("app.external.worker._load_artifacts", return_value=[])
    @patch("app.external.worker.get_adapter")
    def test_submit_failure_rolls_back_before_marking_external_failed(
        self,
        mock_get_adapter,
        _mock_load_artifacts,
        mock_mark_failed,
        _mock_log_exception,
    ):
        from app.external.worker import submit_claimed_run

        conn = MagicMock()
        adapter = MagicMock()
        adapter.submit_or_run.side_effect = RuntimeError("db failure")
        mock_get_adapter.return_value = adapter

        submitted = submit_claimed_run(conn, {"external_run_id": "ext-1", "adapter_kind": "case_review_pdf"})

        self.assertFalse(submitted)
        conn.rollback.assert_called_once()
        mock_mark_failed.assert_called_once()


if __name__ == "__main__":
    unittest.main()
