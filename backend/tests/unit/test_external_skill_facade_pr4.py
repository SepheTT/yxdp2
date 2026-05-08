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

    @patch("app.external.adapters._import_external_artifact_as_file", return_value={"file_id": "file-1"})
    def test_submit_imports_pdf_and_calls_review_helper(self, mock_import):
        from app.external.adapters import CaseReviewPdfAdapter

        captured: dict = {}

        async def fake_submit_external_review(conn, **kwargs):
            captured.update(kwargs)
            return {"kind": "review_run", "run_id": "review-run-1", "case_id": "case-1"}

        artifact = {
            "artifact_id": "artifact-1",
            "storage_key": "runs/tenant-1/ext/artifact-1",
            "original_name": "case.pdf",
        }
        with patch("app.services.review_service.submit_external_review", side_effect=fake_submit_external_review):
            ref = CaseReviewPdfAdapter().submit_or_run(MagicMock(), self._run_row(), [artifact])

        self.assertEqual(ref.kind, "review_run")
        self.assertEqual(ref.run_id, "review-run-1")
        mock_import.assert_called_once()
        self.assertEqual(captured["selected_skill_ids"], ["review-skill-1"])
        self.assertEqual(captured["kb_doc_ids"], ["doc-1", "doc-2"])
        self.assertEqual(captured["artifact_file_id"], "file-1")
        self.assertEqual(captured["external_run_id"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(captured["request_options"]["skill_version_id"], "review-version-1")
        self.assertEqual(captured["request_options"]["patient_context"], {"chief_complaint": "fever"})

    def test_submit_rejects_missing_kb_doc_ids(self):
        from app.external.adapters import CaseReviewPdfAdapter

        row = self._run_row()
        row["runtime_options_json"] = json.dumps({"selected_skill_ids": ["review-skill-1"]})

        with self.assertRaisesRegex(ValueError, "kb_doc_ids"):
            CaseReviewPdfAdapter().submit_or_run(
                MagicMock(),
                row,
                [{"artifact_id": "artifact-1", "storage_key": "runs/t/e/a", "original_name": "case.pdf"}],
            )

    @patch("app.external.adapters.fetch_one")
    def test_sync_maps_blocked_review_to_public_blocked_error(self, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "blocked",
            "final_outcome": "blocked",
            "overall_risk_level": None,
            "overall_summary": "blocked by guardrail",
            "error_text": None,
            "warning_text": None,
            "owner_user_id": "external_facade:tenant-1",
            "ended_at": "done",
        }

        result = CaseReviewPdfAdapter().sync_status(
            MagicMock(),
            {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_json["code"], "INTERNAL_RUN_BLOCKED")

    @patch("app.external.adapters.fetch_one")
    def test_sync_projects_successful_review_detail(self, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        mock_fetch_one.return_value = {
            "run_id": "review-run-1",
            "status": "success",
            "final_outcome": "normal",
            "overall_risk_level": "low",
            "overall_summary": "ok",
            "error_text": None,
            "warning_text": None,
            "owner_user_id": "external_facade:tenant-1",
            "ended_at": "done",
        }
        with patch(
            "app.services.review_service.get_review_detail",
            return_value={"doctor_report": {"headline": "ok"}, "findings": [{"finding_id": "f1"}], "artifacts": []},
        ):
            result = CaseReviewPdfAdapter().sync_status(
                MagicMock(),
                {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
            )

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.result_json["doctor_report"], {"headline": "ok"})
        self.assertEqual(result.result_json["findings"], [{"finding_id": "f1"}])

    @patch("app.external.adapters.fetch_one", return_value={"status": "cancelled"})
    @patch("app.external.adapters.execute")
    def test_request_cancel_marks_review_cancel_requested_and_aborts(self, mock_execute, mock_fetch_one):
        from app.external.adapters import CaseReviewPdfAdapter

        async def fake_abort(*_args, **_kwargs):
            return None

        with patch("app.services.review_service._abort_review_workflow_job", side_effect=fake_abort):
            result = CaseReviewPdfAdapter().request_cancel(
                MagicMock(),
                {"internal_run_ref_json": '{"kind":"review_run","run_id":"review-run-1"}'},
            )

        self.assertTrue(result.cancelled)
        self.assertIn("cancel_requested_at", mock_execute.call_args.args[1])
        self.assertIn("status IN ('enqueueing', 'queued')", mock_fetch_one.call_args.args[1])


class ExternalReviewHelperTests(unittest.TestCase):
    def test_submit_external_review_inserts_reverse_link_and_intersected_kb_scope(self):
        from app.services.review_service import submit_external_review

        conn = MagicMock()

        class _Result:
            rowcount = 1

        async def fake_enqueue(*_args, **_kwargs):
            return None

        with patch("app.services.review_service._resolve_review_input", return_value=(["ppi_medication_review"], ["review-skill-1"])), patch(
            "app.services.review_service.fetch_one",
            return_value={
                "skill_id": "review-skill-1",
                "applicable_review_type": "ppi_medication_review",
                "capability_type": "legacy_case_review",
                "skill_version_id": "review-version-1",
                "version_label": "v1",
            },
        ), patch("app.services.review_service._load_files"), patch(
            "app.services.review_service._apply_engine_routing", return_value="medical_strict"
        ), patch(
            "app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc-2", "doc-3"]
        ), patch(
            "app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="default"
        ), patch(
            "app.services.review_service._assert_kb_bindings_ready"
        ), patch(
            "app.services.review_service._resolve_review_approval_and_dept", return_value=("none", None)
        ), patch(
            "app.services.review_service._ensure_review_case", return_value=("case-1", 1)
        ), patch(
            "app.services.review_service._append_review_terminal_event"
        ), patch(
            "app.services.review_service._enqueue_review_workflow_job", new=fake_enqueue
        ), patch(
            "app.services.review_service.push_event"
        ), patch(
            "app.services.review_service.execute", return_value=_Result()
        ) as mock_execute:
            result = asyncio.run(
                submit_external_review(
                    conn,
                    tenant_id="tenant-1",
                    facade_user_id="external_facade:tenant-1",
                    external_run_id="11111111-1111-1111-1111-111111111111",
                    exposure_id="exposure-1",
                    selected_skill_ids=["review-skill-1"],
                    kb_doc_ids=["doc-1", "doc-2"],
                    artifact_file_id="file-1",
                    artifact_id="artifact-1",
                    mode="production",
                    idempotency_key="idem-1",
                    request_options={"skill_version_id": "review-version-1"},
                )
            )

        self.assertEqual(result["kind"], "review_run")
        insert_calls = [call for call in mock_execute.call_args_list if "INSERT INTO review_runs" in call.args[1]]
        self.assertEqual(len(insert_calls), 1)
        insert_sql = insert_calls[0].args[1]
        insert_params = insert_calls[0].args[2]
        self.assertIn("external_run_id", insert_sql)
        self.assertIn("11111111-1111-1111-1111-111111111111", insert_params)
        runtime_options = json.loads(insert_params[9])
        selected_snapshot = json.loads(insert_params[4])
        self.assertEqual(selected_snapshot[0]["skill_version_id"], "review-version-1")
        self.assertEqual(runtime_options["_accessible_kb_doc_ids"], ["doc-2"])
        self.assertEqual(runtime_options["version_id_for_run"], "review-version-1")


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


if __name__ == "__main__":
    unittest.main()
