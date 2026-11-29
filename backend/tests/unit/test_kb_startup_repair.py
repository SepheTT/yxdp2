from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services import kb_service


class TestKbStartupRepair(unittest.TestCase):
    def test_parse_repair_requires_an_active_local_source_row(self) -> None:
        with patch.object(kb_service, "fetch_one", return_value=None):
            self.assertFalse(kb_service._has_repairable_local_source(MagicMock(), "seed-doc"))

    def test_parse_repair_requires_the_local_file_to_exist(self) -> None:
        file_row = {
            "storage_backend": "local",
            "storage_key": "uploads/missing.pdf",
            "stored_path": None,
        }
        with patch.object(kb_service, "fetch_one", return_value=file_row), patch.object(
            kb_service,
            "require_local_path",
            return_value=Path("/definitely/missing/kb-source.pdf"),
        ):
            self.assertFalse(kb_service._has_repairable_local_source(MagicMock(), "missing-doc"))

    def test_parse_repair_accepts_an_existing_local_file(self) -> None:
        file_row = {
            "storage_backend": "local",
            "storage_key": "uploads/source.pdf",
            "stored_path": None,
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            source_path = Path(tmp_dir) / "source.pdf"
            source_path.write_bytes(b"source")
            with patch.object(kb_service, "fetch_one", return_value=file_row), patch.object(
                kb_service,
                "require_local_path",
                return_value=source_path,
            ):
                self.assertTrue(kb_service._has_repairable_local_source(MagicMock(), "local-doc"))

    def test_full_parse_candidate_without_source_is_not_mutated_or_enqueued(self) -> None:
        conn = MagicMock()
        with patch.object(
            kb_service,
            "fetch_all",
            side_effect=[
                [{"doc_id": "seed-doc"}],
                [],
                [],
                [],
            ],
        ), patch.object(kb_service, "_has_repairable_local_source", return_value=False), patch.object(
            kb_service, "execute"
        ) as execute_mock, patch.object(kb_service, "_sync_enqueue") as enqueue_mock:
            repaired = kb_service._do_repair(conn)

        self.assertEqual(repaired, 0)
        execute_mock.assert_not_called()
        enqueue_mock.assert_not_called()

    def test_reindex_only_candidate_does_not_require_a_source_file(self) -> None:
        """Index-only repair is a `projection_repair` request on the pinned run.

        Document IR convergence (D2/§6.3): it re-delivers `doc_id + request_id`
        and may only replay the projection of the parse run it names, so it can
        never produce a second parse version for the same document.
        """
        conn = MagicMock()
        request_row = {"request_id": "req-9", "source_document_id": "virtual-doc-with-chunks"}
        with patch.object(
            kb_service,
            "fetch_all",
            side_effect=[
                [],
                [],
                [{
                    "doc_id": "virtual-doc-with-chunks",
                    "latest_parse_run_id": "rejected-candidate",
                    "active_parse_run_id": "prun-1",
                }],
                [],
            ],
        ), patch.object(kb_service, "fetch_one", return_value={
            "active_parse_run_id": "prun-1", "index_status": "failed", "ocr_repair_allowed": True,
        }), patch.object(kb_service, "_has_repairable_local_source") as source_check, patch.object(
            kb_service, "execute"
        ), patch(
            "app.services.document_ingest_request_service.create_ingest_request",
            return_value=request_row,
        ) as create_mock, patch(
            "app.services.document_ingest_request_service.attach_queue_job"
        ), patch.object(kb_service, "_sync_enqueue") as enqueue_mock:
            repaired = kb_service._do_repair(conn)

        self.assertEqual(repaired, 1)
        source_check.assert_not_called()
        create_mock.assert_called_once()
        self.assertEqual(create_mock.call_args.kwargs["operation_kind"], "projection_repair")
        self.assertEqual(create_mock.call_args.kwargs["target_parse_run_id"], "prun-1")
        enqueue_mock.assert_called_once()
        self.assertEqual(
            enqueue_mock.call_args.args[:3],
            ("reindex_kb_document", "virtual-doc-with-chunks", "req-9"),
        )

    def test_remote_rebuild_targets_active_run_not_rejected_latest(self) -> None:
        conn = MagicMock()
        with (patch.object(kb_service, "fetch_all", return_value=[{"doc_id": "d"}]),
              patch.object(kb_service, "_check_doc_ingest_lock", return_value=False),
              patch.object(kb_service, "fetch_one", return_value={"index_status": "success", "active_parse_run_id": "A",
                  "latest_parse_run_id": "B", "ocr_repair_allowed": True}),
              patch.object(kb_service, "execute"),
              patch.object(kb_service, "enqueue_canonical_ingest") as enqueue):
            result = kb_service.rebuild_remote_index(conn, force=True)
        self.assertEqual(1, result["enqueued"])
        self.assertEqual("A", enqueue.call_args.kwargs["target_parse_run_id"])

    def test_request_creation_failure_aborts_uncommitted_status_update(self) -> None:
        conn = MagicMock()
        row = {"doc_id": "d", "doc_title": "合成资料", "parse_status": "success", "index_status": "failed",
               "active_parse_run_id": "A", "latest_parse_run_id": "B", "ocr_repair_allowed": True}
        with (patch.object(kb_service, "fetch_one", return_value=row),
              patch.object(kb_service, "execute") as execute,
              patch("app.services.document_ingest_request_service.create_ingest_request",
                    side_effect=ValueError("projection_repair_target_not_active")) as create):
            with self.assertRaisesRegex(ValueError, "projection_repair_target_not_active"):
                kb_service.reindex_kb_document(conn, doc_id="d", current_user_id="admin", current_user_role="admin")
        self.assertEqual("A", create.call_args.kwargs["target_parse_run_id"])
        self.assertIn("index_status='queued'", execute.call_args.args[1])
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
