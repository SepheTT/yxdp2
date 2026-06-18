from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


class ReindexKbScriptTests(unittest.TestCase):
    @staticmethod
    def _load_script():
        path = Path(__file__).resolve().parents[3] / "scripts" / "reindex_kb.py"
        spec = importlib.util.spec_from_file_location("reindex_kb_script", path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module

    def test_enqueue_uses_arq_sync_enqueue_not_redis_list(self):
        module = self._load_script()

        with patch("app.services.kb_service._sync_enqueue") as mock_enqueue:
            module._enqueue_kb_ingest_job("doc-1", "job-1")

        mock_enqueue.assert_called_once_with(
            "index_kb_document",
            "doc-1",
            _job_id="job-1",
            _queue_name="arq:kb_ingest",
        )

    def test_non_indexable_placeholder_docs_are_detected_before_enqueue(self):
        module = self._load_script()

        self.assertEqual(
            module._non_indexable_reason({"source_file_id": None, "joined_file_id": None}),
            "source_file_id is empty",
        )
        self.assertEqual(
            module._non_indexable_reason({"source_file_id": "file-1", "joined_file_id": None}),
            "source file row is missing",
        )
        self.assertEqual(
            module._non_indexable_reason({"source_file_id": "file-1", "joined_file_id": "file-1"}),
            "",
        )


if __name__ == "__main__":
    unittest.main()
