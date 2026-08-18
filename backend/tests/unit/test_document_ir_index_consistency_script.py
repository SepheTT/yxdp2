from __future__ import annotations

import unittest
from unittest.mock import patch

from scripts import document_ir_index_consistency as consistency


class DocumentIrIndexConsistencyScriptTests(unittest.TestCase):
    @patch(
        "app.retrieval.vector_qdrant.scroll_qdrant_chunk_identities_by_run",
        return_value=[{
            "chunk_id": "chunk-1",
            "text_hash": "sha256:text",
            "projection_write_token": "token-1",
        }],
    )
    def test_qdrant_scroll_is_pinned_to_active_projection(self, scroll) -> None:
        result = consistency._qdrant_projection("doc-1", "run-1", "projection-1")

        scroll.assert_called_once_with("run-1", projection_id="projection-1")
        self.assertEqual({"chunk-1"}, result["ids"])
        self.assertEqual({"sha256:text"}, result["text_hashes"])

    @patch(
        "app.retrieval.vector_qdrant.scroll_qdrant_chunk_identities_by_run",
        return_value=None,
    )
    def test_disabled_qdrant_is_inconclusive(self, _scroll) -> None:
        with self.assertRaisesRegex(consistency.Inconclusive, "qdrant_disabled"):
            consistency._qdrant_projection("doc-1", "run-1", "projection-1")


if __name__ == "__main__":
    unittest.main()
