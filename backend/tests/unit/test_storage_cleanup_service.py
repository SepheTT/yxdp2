from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


class TestStorageCleanupService(unittest.TestCase):
    @patch("app.services.storage_cleanup_service.fetch_one")
    @patch("app.services.storage_cleanup_service.fetch_all")
    def test_plan_legacy_storage_cleanup_summarizes_targets(self, mock_fetch_all, mock_fetch_one):
        from app.services.storage_cleanup_service import plan_legacy_storage_cleanup

        mock_fetch_all.side_effect = [
            [
                {
                    "file_id": "f1",
                    "original_name": "a.pdf",
                    "source_channel": "library_upload",
                    "created_at": "2026-04-01T00:00:00Z",
                },
                {
                    "file_id": "f2",
                    "original_name": "b.pdf",
                    "source_channel": "kb_upload",
                    "created_at": "2026-04-02T00:00:00Z",
                },
                {
                    "file_id": "f3",
                    "original_name": "orphan.pdf",
                    "source_channel": "library_upload",
                    "created_at": "2026-04-03T00:00:00Z",
                },
            ],
            [],
            [],
            [],
            [],
            [],
            [],
            [
                {"doc_id": "d1", "doc_title": "文档 A", "source_file_id": "f1"},
                {"doc_id": "d2", "doc_title": "文档 B", "source_file_id": "f2"},
            ],
        ]
        mock_fetch_one.return_value = {"cnt": 7}

        result = plan_legacy_storage_cleanup(MagicMock(), sample_limit=2)

        self.assertEqual(result["files_count"], 3)
        self.assertEqual(result["kb_documents_count"], 2)
        self.assertEqual(result["kb_chunks_count"], 7)
        self.assertEqual(result["files_with_kb_documents_count"], 2)
        self.assertEqual(result["kb_documents_deleted_with_files_count"], 2)
        self.assertEqual(result["source_channel_counts"]["library_upload"], 2)
        self.assertEqual(result["source_channel_counts"]["kb_upload"], 1)
        self.assertEqual(result["affected_documents_sample"][0]["doc_title"], "文档 A")
        self.assertEqual(result["kb_documents_deleted_with_files_sample"][0]["cleanup_action"], "delete_with_source_file")
        self.assertEqual(result["files_with_kb_documents_sample"][0]["cleanup_action"], "delete_file_and_linked_kb_documents")
        self.assertEqual(result["files_without_documents_sample"][0]["file_id"], "f3")
        self.assertEqual(result["blocked_files_count"], 0)

    @patch("app.services.storage_cleanup_service.execute")
    @patch("app.services.storage_cleanup_service.fetch_one")
    @patch("app.services.storage_cleanup_service.fetch_all")
    def test_apply_legacy_storage_cleanup_deletes_in_required_order(self, mock_fetch_all, mock_fetch_one, mock_execute):
        from app.services.storage_cleanup_service import apply_legacy_storage_cleanup

        mock_fetch_all.side_effect = [
            [
                {
                    "file_id": "f1",
                    "original_name": "a.pdf",
                    "source_channel": "library_upload",
                    "created_at": "2026-04-01T00:00:00Z",
                },
            ],
            [],
            [],
            [],
            [],
            [],
            [],
            [
                {"doc_id": "d1", "doc_title": "文档 A", "source_file_id": "f1"},
            ],
        ]
        mock_fetch_one.side_effect = [
            {"locked": True},
            {"cnt": 3},
            {"file_id": "f1", "original_name": "a.pdf", "source_channel": "library_upload"},
        ]

        result = apply_legacy_storage_cleanup(MagicMock(), env="local", maintenance_window=True)

        sql_calls = [call.args[1] for call in mock_execute.call_args_list]
        self.assertIn("SET LOCAL lock_timeout", sql_calls[0])
        self.assertIn("LOCK TABLE", sql_calls[1])
        self.assertIn("DELETE FROM kb_chunks", sql_calls[2])
        self.assertIn("DELETE FROM kb_documents", sql_calls[3])
        self.assertIn("SAVEPOINT cleanup_file_0", sql_calls[4])
        self.assertIn("RELEASE SAVEPOINT cleanup_file_0", sql_calls[5])
        self.assertEqual(result["deleted_counts"]["kb_chunks"], 3)
        self.assertEqual(result["deleted_counts"]["kb_documents"], 1)
        self.assertEqual(result["deleted_counts"]["files"], 1)
        self.assertEqual(result["planned_file_count"], 1)
        self.assertTrue(result["apply_consistent"])
        self.assertEqual(result["environment"], "local")
        self.assertTrue(result["maintenance_window_required"])

    @patch("app.services.storage_cleanup_service.fetch_one")
    @patch("app.services.storage_cleanup_service.fetch_all")
    def test_plan_legacy_storage_cleanup_excludes_fk_blocked_files(self, mock_fetch_all, mock_fetch_one):
        from app.services.storage_cleanup_service import plan_legacy_storage_cleanup

        mock_fetch_all.side_effect = [
            [
                {
                    "file_id": "f1",
                    "original_name": "a.pdf",
                    "source_channel": "library_upload",
                    "created_at": "2026-04-01T00:00:00Z",
                },
                {
                    "file_id": "f2",
                    "original_name": "b.pdf",
                    "source_channel": "kb_upload",
                    "created_at": "2026-04-02T00:00:00Z",
                },
            ],
            [
                {
                    "file_id": "f2",
                    "ref_table": "review_case_files",
                    "ref_count": 1,
                },
            ],
            [],
            [],
            [],
            [],
            [
                {
                    "file_id": "f2",
                    "ref_table": "sandbox_runs",
                    "ref_count": 2,
                },
            ],
            [
                {"doc_id": "d1", "doc_title": "文档 A", "source_file_id": "f1"},
            ],
        ]
        mock_fetch_one.return_value = {"cnt": 2}

        result = plan_legacy_storage_cleanup(MagicMock(), sample_limit=5)

        self.assertEqual(result["candidate_files_count"], 2)
        self.assertEqual(result["files_count"], 1)
        self.assertEqual(result["blocked_files_count"], 1)
        self.assertEqual(result["target_file_ids"], ["f1"])
        self.assertEqual(result["blocked_reference_counts"]["review_case_files"], 1)
        self.assertEqual(result["blocked_reference_counts"]["sandbox_runs"], 1)
        self.assertEqual(result["blocked_files_sample"][0]["file_id"], "f2")

    def test_validate_cleanup_environment_rejects_production(self):
        from app.services.storage_cleanup_service import validate_cleanup_environment

        with self.assertRaises(ValueError):
            validate_cleanup_environment("production")

    def test_validate_cleanup_environment_accepts_local(self):
        from app.services.storage_cleanup_service import validate_cleanup_environment

        self.assertEqual(validate_cleanup_environment("LOCAL"), "local")

    def test_apply_requires_explicit_maintenance_window_confirmation(self):
        from app.services.storage_cleanup_service import apply_legacy_storage_cleanup

        with self.assertRaises(ValueError):
            apply_legacy_storage_cleanup(MagicMock(), env="local")

    @patch("app.services.storage_cleanup_service.fetch_one", return_value={"locked": False})
    @patch("app.services.storage_cleanup_service.execute")
    def test_apply_requires_cleanup_advisory_lock(self, mock_execute, mock_fetch_one):
        from app.core.advisory_locks import StorageMaintenanceLocked
        from app.services.storage_cleanup_service import apply_legacy_storage_cleanup

        with self.assertRaises(StorageMaintenanceLocked):
            apply_legacy_storage_cleanup(MagicMock(), env="local", maintenance_window=True)

        sql_calls = [call.args[1] for call in mock_execute.call_args_list]
        self.assertTrue(any("SET LOCAL lock_timeout" in sql for sql in sql_calls))
        self.assertFalse(any("LOCK TABLE" in sql for sql in sql_calls))

    @patch("app.services.storage_cleanup_service.fetch_one")
    @patch("app.services.storage_cleanup_service.fetch_all")
    def test_plan_legacy_storage_cleanup_adds_nested_summary_blocks(self, mock_fetch_all, mock_fetch_one):
        from app.services.storage_cleanup_service import plan_legacy_storage_cleanup

        mock_fetch_all.side_effect = [
            [
                {
                    "file_id": "f1",
                    "original_name": "a.pdf",
                    "source_channel": "library_upload",
                    "created_at": "2026-04-01T00:00:00Z",
                },
            ],
            [],
            [],
            [],
            [],
            [],
            [],
            [],
        ]
        mock_fetch_one.return_value = {"cnt": 0}

        result = plan_legacy_storage_cleanup(MagicMock(), sample_limit=2)

        self.assertEqual(result["to_delete"]["files_count"], 1)
        self.assertEqual(result["blocked"]["files_count"], 0)
