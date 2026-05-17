from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.schemas.reviews import CreateReviewRequest, RuntimeOptions
from app.services.review_service import _build_workflow_state, create_review, create_review_async, validate_and_prepare_graph_input


class ReviewServiceSourceFileAvailabilityTests(unittest.TestCase):
    @patch("app.services.review_service.require_local_path")
    @patch("app.services.review_service.fetch_one")
    def test_load_files_rejects_missing_source_file(self, mock_fetch_one, mock_require_path) -> None:
        from app.services.review_service import _load_files

        row = {
            "file_id": "file-1",
            "original_name": "missing.pdf",
            "storage_backend": "local",
            "storage_key": "uploads/file-1.pdf",
            "storage_status": "available",
            "lifecycle_status": "active",
        }
        mock_fetch_one.return_value = row
        mock_require_path.return_value = Path("/tmp/yxdp2-missing-source-file.pdf")

        with self.assertRaisesRegex(ValueError, "source_file_missing_on_disk"):
            _load_files(MagicMock(), ["file-1"])

    @patch("app.services.review_service.require_local_path")
    @patch("app.services.review_service.fetch_one")
    def test_load_files_accepts_available_source_file(self, mock_fetch_one, mock_require_path) -> None:
        from app.services.review_service import _load_files

        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir) / "case.pdf"
            source.write_bytes(b"%PDF-1.4\n")
            row = {
                "file_id": "file-1",
                "original_name": "case.pdf",
                "storage_backend": "local",
                "storage_key": "uploads/file-1.pdf",
                "storage_status": "available",
                "lifecycle_status": "active",
            }
            mock_fetch_one.return_value = row
            mock_require_path.return_value = source

            files = _load_files(MagicMock(), ["file-1"])

        self.assertEqual(files[0]["file_id"], "file-1")

    @patch("app.services.review_service.require_local_path")
    @patch("app.services.review_service.fetch_one")
    def test_load_files_skips_disk_probe_for_remote_storage_backend(self, mock_fetch_one, mock_require_path) -> None:
        from app.services.review_service import _load_files

        mock_fetch_one.return_value = {
            "file_id": "file-remote",
            "original_name": "remote.pdf",
            "storage_backend": "s3",
            "storage_key": "uploads/remote.pdf",
            "storage_status": "available",
            "lifecycle_status": "active",
        }

        files = _load_files(MagicMock(), ["file-remote"])

        self.assertEqual(files[0]["file_id"], "file-remote")
        mock_require_path.assert_not_called()


class ReviewServiceWorkflowStateTests(unittest.TestCase):
    @patch("app.services.review_service.fetch_all")
    @patch("app.services.review_service.fetch_one")
    def test_build_workflow_state_falls_back_to_owner_user_id(self, mock_fetch_one, mock_fetch_all) -> None:
        mock_fetch_one.side_effect = [
            {
                "run_id": "run-1",
                "case_id": "case-1",
                "review_types_json": "[]",
                "runtime_options_json": "{}",
                "case_snapshot_version": 1,
                "owner_user_id": "user-123",
            },
            {
                "case_id": "case-1",
                "case_version": 1,
                "patient_context_json": "{}",
            },
        ]
        mock_fetch_all.return_value = []

        state = _build_workflow_state(MagicMock(), "run-1")

        self.assertEqual(state["user_id"], "user-123")


class ReviewServiceSkillSelectionTests(unittest.TestCase):
    @patch("app.services.review_service.visibility_where", return_value=("1=1", []))
    @patch("app.services.review_service.fetch_all")
    def test_validate_allows_multiple_skills_with_same_review_type(self, mock_fetch_all, _mock_visibility) -> None:
        mock_fetch_all.side_effect = [
            [
                {
                    "skill_id": "skill-a",
                    "applicable_review_type": "stroke_medication_review",
                    "execution_profile": "medical_strict",
                },
                {
                    "skill_id": "skill-b",
                    "applicable_review_type": "stroke_medication_review",
                    "execution_profile": "medical_strict",
                },
            ],
            [
                {"skill_id": "skill-a", "applicable_review_type": "stroke_medication_review", "has_published": 1},
                {"skill_id": "skill-b", "applicable_review_type": "stroke_medication_review", "has_published": 1},
            ],
        ]

        review_types, selected_skill_ids = validate_and_prepare_graph_input(
            MagicMock(),
            ["skill-a", "skill-b"],
            user_id="user-1",
            role="admin",
        )

        self.assertEqual(review_types, ["stroke_medication_review"])
        self.assertEqual(selected_skill_ids, ["skill-a", "skill-b"])


class ReviewServiceCreateReviewRuntimeInjectionTests(unittest.TestCase):
    def _payload(self) -> CreateReviewRequest:
        return CreateReviewRequest(
            case_name="test case",
            patient_id_masked="masked",
            file_ids=[],
            review_types=["stroke_medication_review"],
            runtime_options=RuntimeOptions(),
        )

    @patch("app.services.review_service.run_engine_workflow", return_value={"status": "success"})
    @patch("app.services.review_service._build_workflow_state", return_value={"status": "queued"})
    @patch(
        "app.services.review_service.claim_review_run_for_execution",
        return_value={"claimed": True, "status": "running", "engine_profile": "medical_strict"},
    )
    @patch("app.services.review_service.execute")
    @patch("app.services.review_service._ensure_review_case", return_value=("case-1", 1))
    @patch("app.services.review_service._resolve_review_approval_and_dept", return_value=("none", None))
    @patch("app.services.review_service._assert_kb_bindings_ready")
    @patch("app.services.auth_service.get_user_by_id", return_value={"role": "admin"})
    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc-a", "doc-b"])
    @patch("app.services.review_service._sanitize_debug_override_runtime", side_effect=lambda opts: opts)
    @patch("app.services.review_service._load_files", return_value=[])
    @patch("app.services.review_service._apply_engine_routing", return_value="medical_strict")
    @patch("app.services.review_service._resolve_review_input", return_value=(["stroke_medication_review"], ["skill-1"]))
    @patch("app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="opendataloader")
    def test_create_review_injects_user_and_accessible_kb_ids(
        self,
        _mock_parse_strategy,
        _mock_resolve_input,
        _mock_apply_engine,
        _mock_load_files,
        _mock_sanitize,
        mock_accessible,
        _mock_get_user,
        _mock_assert_bindings,
        _mock_approval,
        _mock_ensure_case,
        mock_execute,
        _mock_claim,
        _mock_build_state,
        _mock_run_engine,
    ) -> None:
        conn = MagicMock()

        run_id, status = create_review(conn, self._payload(), user_id="user-1")

        self.assertEqual(status, "success")
        self.assertTrue(run_id)
        insert_params = mock_execute.call_args_list[0].args[2]
        runtime_options = json.loads(insert_params[9])
        self.assertEqual(runtime_options["_user_id"], "user-1")
        self.assertEqual(runtime_options["_accessible_kb_doc_ids"], ["doc-a", "doc-b"])
        mock_accessible.assert_called_once()

    @patch("app.services.review_service._enqueue_review_workflow_job", new_callable=AsyncMock)
    @patch("app.services.review_service.run_engine_workflow", return_value={"status": "success"})
    @patch("app.services.review_service._build_workflow_state", return_value={"status": "queued"})
    @patch("app.services.review_service.execute")
    @patch("app.services.review_service._ensure_review_case", return_value=("case-1", 1))
    @patch("app.services.review_service._assert_kb_bindings_ready")
    @patch("app.services.auth_service.get_user_by_id", return_value={"role": "admin"})
    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc-a", "doc-b"])
    @patch("app.services.review_service._sanitize_debug_override_runtime", side_effect=lambda opts: opts)
    @patch("app.services.review_service._load_files", return_value=[])
    @patch("app.services.review_service._apply_engine_routing", return_value="medical_strict")
    @patch("app.services.review_service._resolve_review_input", return_value=(["stroke_medication_review"], ["skill-1"]))
    @patch("app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="opendataloader")
    def test_create_review_async_injects_user_and_accessible_kb_ids(
        self,
        _mock_parse_strategy,
        _mock_resolve_input,
        _mock_apply_engine,
        _mock_load_files,
        _mock_sanitize,
        mock_accessible,
        _mock_get_user,
        _mock_assert_bindings,
        _mock_ensure_case,
        mock_execute,
        _mock_build_state,
        _mock_run_engine,
        mock_enqueue,
    ) -> None:
        conn = MagicMock()

        run_id, status = create_review_async(conn, self._payload(), user_id="user-1")

        self.assertEqual(status, "queued")
        self.assertTrue(run_id)
        mock_enqueue.assert_awaited_once()
        insert_params = mock_execute.call_args_list[0].args[2]
        runtime_options = json.loads(insert_params[9])
        self.assertEqual(runtime_options["_user_id"], "user-1")
        self.assertEqual(runtime_options["_accessible_kb_doc_ids"], ["doc-a", "doc-b"])
        mock_accessible.assert_called_once()

    @patch("app.services.review_service._mark_review_run_failed")
    @patch("app.services.review_service.run_engine_workflow", side_effect=RuntimeError("sync blew up"))
    @patch("app.services.review_service._build_workflow_state", return_value={"status": "queued"})
    @patch(
        "app.services.review_service.claim_review_run_for_execution",
        return_value={"claimed": True, "status": "running", "engine_profile": "medical_strict"},
    )
    @patch("app.services.review_service.execute")
    @patch("app.services.review_service._ensure_review_case", return_value=("case-1", 1))
    @patch("app.services.review_service._resolve_review_approval_and_dept", return_value=("none", None))
    @patch("app.services.review_service._assert_kb_bindings_ready")
    @patch("app.services.auth_service.get_user_by_id", return_value={"role": "admin"})
    @patch("app.services.library_access_service.resolve_readable_doc_ids", return_value=["doc-a"])
    @patch("app.services.review_service._sanitize_debug_override_runtime", side_effect=lambda opts: opts)
    @patch("app.services.review_service._load_files", return_value=[])
    @patch("app.services.review_service._apply_engine_routing", return_value="medical_strict")
    @patch("app.services.review_service._resolve_review_input", return_value=(["stroke_medication_review"], ["skill-1"]))
    @patch("app.services.system_settings_service.get_kb_default_pdf_parse_strategy", return_value="opendataloader")
    def test_create_review_marks_failed_before_reraising_execution_errors(
        self,
        _mock_parse_strategy,
        _mock_resolve_input,
        _mock_apply_engine,
        _mock_load_files,
        _mock_sanitize,
        _mock_accessible,
        _mock_get_user,
        _mock_assert_bindings,
        _mock_approval,
        _mock_ensure_case,
        mock_execute,
        _mock_claim,
        _mock_build_state,
        _mock_run_engine,
        mock_mark_failed,
    ) -> None:
        conn = MagicMock()

        with self.assertRaisesRegex(RuntimeError, "sync blew up"):
            create_review(conn, self._payload(), user_id="user-1")

        inserted_run_id = mock_execute.call_args_list[0].args[2][0]
        mock_mark_failed.assert_called_once_with(
            inserted_run_id,
            "sync blew up",
            error_stage="execution",
        )


if __name__ == "__main__":
    unittest.main()
