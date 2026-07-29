"""Online KB creation must use the library-only MinerU default."""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

for mod_name in ("arq", "arq.constants", "qdrant_client", "qdrant_client.models"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = types.ModuleType(mod_name)
_arq_consts = sys.modules["arq.constants"]
if not hasattr(_arq_consts, "default_queue_name"):
    _arq_consts.default_queue_name = "arq:queue"  # type: ignore[attr-defined]
if not hasattr(_arq_consts, "health_check_key_suffix"):
    _arq_consts.health_check_key_suffix = "health-check"  # type: ignore[attr-defined]


class TestCreateKbDocumentAsyncStrategy(unittest.TestCase):
    def setUp(self):
        self.execute_calls: list[tuple[str, tuple]] = []
        self.conn = MagicMock()

    def _file_row(self, source_channel: str) -> dict:
        return {
            "file_id": f"f-{source_channel}",
            "original_name": "guide.pdf",
            "storage_backend": "local",
            "storage_key": f"uploads/{source_channel}.pdf",
            "stored_path": None,
            "visibility_scope": "system",
            "owner_user_id": "system",
            "source_channel": source_channel,
        }

    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service.execute")
    @patch("app.services.kb_service.fetch_one")
    def test_all_online_library_channels_ignore_global_case_default(
        self, mock_fetch_one, mock_execute, mock_enqueue
    ):
        from app.services.kb_service import create_kb_document_async

        mock_enqueue.return_value = {"status": "queued", "request_id": "dir-1"}
        mock_execute.side_effect = lambda _conn, sql, params: self.execute_calls.append((sql, params))

        for source_channel in (
            "library_upload",
            "system_kb_upload",
            "kb_upload",
            "kb_submission",
        ):
            with self.subTest(source_channel=source_channel):
                self.execute_calls.clear()
                mock_fetch_one.return_value = self._file_row(source_channel)
                with patch(
                    "app.services.system_settings_service.get_kb_default_pdf_parse_strategy",
                    return_value="fast",
                ) as global_default:
                    doc_id, status = create_kb_document_async(
                        self.conn,
                        file_id=f"f-{source_channel}",
                        doc_title="guide.pdf",
                        doc_type="guideline",
                        version_label=None,
                        effective_date=None,
                    )
                self.assertTrue(doc_id)
                self.assertEqual(status, "queued")
                self.assertIn("mineru_table_first", self.execute_calls[0][1])
                global_default.assert_not_called()

    @patch("app.services.kb_service.enqueue_canonical_ingest")
    @patch("app.services.kb_service.execute")
    @patch("app.services.kb_service.fetch_one")
    def test_non_library_pdf_keeps_global_default(
        self, mock_fetch_one, mock_execute, mock_enqueue
    ):
        from app.services.kb_service import create_kb_document_async

        mock_fetch_one.return_value = self._file_row("case_review_upload")
        mock_enqueue.return_value = {"status": "queued", "request_id": "dir-1"}
        mock_execute.side_effect = lambda _conn, sql, params: self.execute_calls.append((sql, params))

        with patch(
            "app.services.system_settings_service.get_kb_default_pdf_parse_strategy",
            return_value="force_vlm_ocr",
        ) as global_default:
            create_kb_document_async(
                self.conn,
                file_id="f-case", doc_title="case.pdf", doc_type="other",
                version_label=None, effective_date=None,
            )

        global_default.assert_called_once()
        self.assertIn("force_vlm_ocr", self.execute_calls[0][1])
