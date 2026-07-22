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
        conn = MagicMock()
        with patch.object(
            kb_service,
            "fetch_all",
            side_effect=[
                [],
                [],
                [{"doc_id": "virtual-doc-with-chunks"}],
                [],
            ],
        ), patch.object(kb_service, "_has_repairable_local_source") as source_check, patch.object(
            kb_service, "execute"
        ), patch.object(kb_service, "_sync_enqueue") as enqueue_mock:
            repaired = kb_service._do_repair(conn)

        self.assertEqual(repaired, 1)
        source_check.assert_not_called()
        enqueue_mock.assert_called_once()
        self.assertEqual(enqueue_mock.call_args.args[:2], ("reindex_kb_document", "virtual-doc-with-chunks"))


if __name__ == "__main__":
    unittest.main()
