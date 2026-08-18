"""PR11: Tests for chat reference retrieval split and KB search prioritization.

Covers:
- Searchable referenced files pass doc_ids to tool context (not injected as text)
- Non-searchable referenced files still get fast-path injection
- execute_search_kb prioritizes referenced_doc_ids
- execute_search_kb falls back to broader search when referenced results insufficient
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _dummy_request() -> Request:
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request({"type": "http", "method": "POST", "path": "/", "headers": []}, receive)


class TestSearchKbPrioritization(unittest.TestCase):
    """Tests for execute_search_kb with referenced_doc_ids context."""

    @patch("app.llm.chat_tools._get_readable_kb_doc_ids")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_no_references_uses_all_docs(self, mock_search, mock_readable):
        from app.llm.chat_tools import execute_search_kb

        mock_readable.return_value = ["doc1", "doc2"]
        mock_search.return_value = [
            {"doc_title": "T1", "text": "content", "retrieval_score": 0.9}
        ]

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1"},
        ))
        self.assertEqual(len(result["results"]), 1)
        mock_search.assert_called_once()
        call_kwargs = mock_search.call_args
        self.assertEqual(set(call_kwargs[1]["doc_ids"]), {"doc1", "doc2"})

    @patch("app.llm.chat_tools._get_readable_kb_doc_ids")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_referenced_docs_searched_first(self, mock_search, mock_readable):
        from app.llm.chat_tools import execute_search_kb

        mock_readable.return_value = ["doc1", "doc2", "ref_doc"]

        ref_hits = [
            {"doc_title": f"Ref{i}", "text": f"content{i}", "retrieval_score": 0.9, "chunk_id": f"c{i}"}
            for i in range(5)
        ]
        mock_search.return_value = ref_hits

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1", "referenced_doc_ids": ["ref_doc"]},
        ))

        self.assertEqual(len(result["results"]), 5)
        first_call = mock_search.call_args_list[0]
        self.assertEqual(first_call[1]["doc_ids"], ["ref_doc"])

    @patch("app.llm.chat_tools._get_readable_kb_doc_ids")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_falls_back_to_broader_when_insufficient(self, mock_search, mock_readable):
        from app.llm.chat_tools import execute_search_kb

        mock_readable.return_value = ["doc1", "doc2", "ref_doc"]

        ref_hits = [
            {"doc_title": "Ref1", "text": "c1", "retrieval_score": 0.95, "chunk_id": "rc1"},
            {"doc_title": "Ref2", "text": "c2", "retrieval_score": 0.90, "chunk_id": "rc2"},
        ]
        broader_hits = [
            {"doc_title": "Ref1", "text": "c1", "retrieval_score": 0.95, "chunk_id": "rc1"},
            {"doc_title": "Broad1", "text": "b1", "retrieval_score": 0.80, "chunk_id": "bc1"},
            {"doc_title": "Broad2", "text": "b2", "retrieval_score": 0.70, "chunk_id": "bc2"},
        ]
        mock_search.side_effect = [ref_hits, broader_hits]

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1", "referenced_doc_ids": ["ref_doc"]},
        ))

        self.assertEqual(len(result["results"]), 4)
        self.assertEqual(mock_search.call_count, 2)

    @patch("app.llm.chat_tools._get_readable_kb_doc_ids")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_referenced_doc_not_in_readable_filtered(self, mock_search, mock_readable):
        """Referenced doc_ids not in readable list are filtered out."""
        from app.llm.chat_tools import execute_search_kb

        mock_readable.return_value = ["doc1"]
        mock_search.return_value = []

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1", "referenced_doc_ids": ["ref_doc"]},
        ))

        self.assertEqual(mock_search.call_count, 1)
        call_kwargs = mock_search.call_args[1]
        self.assertEqual(call_kwargs["doc_ids"], ["doc1"])


class TestPiAndSpecializedIngress(unittest.TestCase):
    def _patch_common(self, session: dict):
        patchers = {
            "get_conn": patch("app.api.v1.chat.get_conn"),
            "owner": patch("app.api.v1.chat._require_session_owner", return_value=session),
            "auth": patch(
                "app.services.auth_service.get_user_by_id",
                return_value={"role": "member"},
            ),
            "settings": patch("app.api.v1.chat.get_settings"),
            "uploads": patch("app.api.v1.chat._load_attachment_contents", return_value=[]),
            "references": patch("app.api.v1.chat._load_referenced_file_contents"),
            "fetch_all": patch("app.api.v1.chat.fetch_all"),
        }
        mocks = {name: patcher.start() for name, patcher in patchers.items()}
        conn = MagicMock()
        conn.__enter__ = MagicMock(return_value=conn)
        conn.__exit__ = MagicMock(return_value=False)
        mocks["get_conn"].return_value = conn
        mocks["settings"].return_value.feature_default_agent_chat = True
        return patchers, mocks

    @staticmethod
    def _stop(patchers):
        for patcher in patchers.values():
            patcher.stop()

    def test_pi_turn_freezes_explicit_reference_scope(self):
        import asyncio

        from app.api.v1.chat import api_send_message
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._patch_common({
            "session_id": "s1",
            "runtime_kind": "pi_v1",
            "runtime_lifecycle_state": "open",
            "session_type": None,
            "message_count": 0,
        })
        captured = {}
        patchers.update({
            "ready": patch(
                "app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready",
                return_value="pi_v1",
            ),
            "binding": patch(
                "app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding",
                return_value={"session_id": "runtime-s1"},
            ),
            "accept": patch("app.services.agent_runtime_chat_adapter.accept_turn"),
            "replay": patch(
                "app.services.agent_runtime_chat_adapter.replay_accepted_turn",
                return_value=None,
            ),
            "node": patch("app.services.agent_runtime_node_client.AgentRuntimeNodeClient"),
            "handler": patch("app.api.v1.chat._handle_pi_default_agent_turn"),
        })
        for name in ("ready", "binding", "accept", "replay", "node", "handler"):
            mocks[name] = patchers[name].start()
        mocks["references"].return_value = [{
            "file_id": "ref-1",
            "filename": "guide.pdf",
            "content_truncated": "verified content",
            "origin": "reference",
        }]
        mocks["fetch_all"].return_value = [{
            "file_id": "ref-1",
            "doc_id": "doc-1",
            "is_searchable": True,
        }]

        def accept(*_args, **kwargs):
            captured.update(kwargs)
            return {"turn_id": "turn-1"}

        async def stream(**kwargs):
            yield "data: done\n\n"

        mocks["accept"].side_effect = accept
        mocks["handler"].side_effect = stream
        req = SendMessageRequest(
            content="总结引用资料",
            referenced_file_ids=["ref-1"],
            client_message_id="client-1",
        )
        user = CurrentUser("u1", "member", "U1", "debug", department="d1")

        async def run():
            response = await api_send_message("s1", req, _dummy_request(), user)
            return [chunk async for chunk in response.body_iterator]

        try:
            self.assertEqual(asyncio.run(run()), ["data: done\n\n"])
            self.assertEqual(captured["dispatch_context"]["runtime_file_ids"], ["ref-1"])
            self.assertEqual(captured["dispatch_context"]["kb_scope"], {"doc_ids": ["doc-1"]})
            self.assertEqual(captured["request_identity"]["referenced_file_ids"], ["ref-1"])
            self.assertEqual(json.loads(captured["message_meta"]["referenced_ids_json"]), ["ref-1"])
        finally:
            self._stop(patchers)

    def test_pinned_skill_uses_specialized_runtime_file_context(self):
        import asyncio

        from app.api.v1.chat import api_send_message
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._patch_common({
            "session_id": "s1",
            "runtime_kind": "legacy",
            "session_type": "pinned_skill",
            "pinned_skill_id": "skill-1",
            "message_count": 2,
            "status": "active",
        })
        captured = {}
        patchers.update({
            "accept": patch("app.api.v1.chat._accept_specialized_user_message"),
            "pinned": patch("app.api.v1.chat._handle_pinned_skill_turn"),
            "node": patch("app.services.agent_runtime_node_client.AgentRuntimeNodeClient"),
        })
        for name in ("accept", "pinned", "node"):
            mocks[name] = patchers[name].start()
        mocks["references"].return_value = []
        mocks["fetch_all"].return_value = []

        def pinned(**kwargs):
            captured.update(kwargs)

            async def stream():
                yield "data: pinned\n\n"

            return stream()

        mocks["pinned"].side_effect = pinned
        req = SendMessageRequest(
            content="执行固定能力",
            file_ids=["upload-1"],
            referenced_file_ids=["ref-1"],
        )
        user = CurrentUser("u1", "member", "U1", "debug")

        async def run():
            response = await api_send_message("s1", req, _dummy_request(), user)
            return [chunk async for chunk in response.body_iterator]

        try:
            self.assertEqual(asyncio.run(run()), ["data: pinned\n\n"])
            self.assertEqual(captured["runtime_file_ids"], ["upload-1", "ref-1"])
            mocks["accept"].assert_called_once()
            mocks["node"].assert_not_called()
        finally:
            self._stop(patchers)


if __name__ == "__main__":
    unittest.main()
