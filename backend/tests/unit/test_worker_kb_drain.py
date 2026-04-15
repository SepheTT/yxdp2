from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import AsyncMock, patch


if "arq" not in sys.modules:
    sys.modules["arq"] = types.ModuleType("arq")
if "arq.connections" not in sys.modules:
    connections = types.ModuleType("arq.connections")

    class RedisSettings:  # pragma: no cover - simple import stub
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

        @classmethod
        def from_dsn(cls, dsn: str):
            return cls(dsn=dsn)

    connections.RedisSettings = RedisSettings  # type: ignore[attr-defined]
    sys.modules["arq.connections"] = connections


class TestLegacyKbDrainHandler(unittest.IsolatedAsyncioTestCase):
    @patch("app.kb_worker.index_kb_document", new_callable=AsyncMock)
    async def test_index_kb_document_accepts_legacy_payload_with_stored_path(self, mock_new_index):
        from app.worker import index_kb_document

        mock_new_index.return_value = {"doc_id": "doc-1", "status": "success"}

        result = await index_kb_document({}, "doc-1", stored_path="/old/storage/uploads/a.pdf")

        self.assertEqual(result["doc_id"], "doc-1")
        mock_new_index.assert_awaited_once_with({}, "doc-1")

    @patch("app.kb_worker.index_kb_document", new_callable=AsyncMock)
    async def test_index_kb_document_accepts_new_payload_without_legacy_fields(self, mock_new_index):
        from app.worker import index_kb_document

        mock_new_index.return_value = {"doc_id": "doc-2", "status": "success"}

        result = await index_kb_document({}, "doc-2")

        self.assertEqual(result["doc_id"], "doc-2")
        mock_new_index.assert_awaited_once_with({}, "doc-2")
