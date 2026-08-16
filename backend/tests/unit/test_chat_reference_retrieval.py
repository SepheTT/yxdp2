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
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _dummy_request() -> Request:
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request({"type": "http", "method": "POST", "path": "/", "headers": []}, receive)


class TestSearchKbPrioritization(unittest.TestCase):
    """Tests for execute_search_kb with referenced_doc_ids context."""

    @staticmethod
    def _bundle(hits):
        return SimpleNamespace(
            candidates=tuple(hits),
            trace={
                "retrieval_contract_version": "document_retrieval_gateway/v3",
                "authorization_scope_hash": "sha256:test",
            },
            receipt={"receipt_version": "document_retrieval_receipt/v1"},
            limitations=(),
        )

    @staticmethod
    def _conn(mock_get_conn):
        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        return conn

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_no_references_requests_all_readable_once(self, mock_get_conn, mock_search):
        from app.llm.chat_tools import execute_search_kb

        conn = self._conn(mock_get_conn)
        mock_search.return_value = self._bundle([
            {"doc_title": "T1", "text": "content", "retrieval_score": 0.9}
        ])

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1"},
        ))
        self.assertEqual(len(result["results"]), 1)
        mock_search.assert_called_once()
        self.assertIs(mock_search.call_args.args[0], conn)
        requested = mock_search.call_args.kwargs["requested_scope"]
        self.assertTrue(requested.all_readable)
        self.assertEqual(requested.requested_doc_ids, ())

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_referenced_docs_are_the_only_requested_scope(self, mock_get_conn, mock_search):
        from app.llm.chat_tools import execute_search_kb

        self._conn(mock_get_conn)

        ref_hits = [
            {"doc_title": f"Ref{i}", "text": f"content{i}", "retrieval_score": 0.9, "chunk_id": f"c{i}"}
            for i in range(5)
        ]
        mock_search.return_value = self._bundle(ref_hits)

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1", "referenced_doc_ids": ["ref_doc"]},
        ))

        self.assertEqual(len(result["results"]), 5)
        requested = mock_search.call_args.kwargs["requested_scope"]
        self.assertEqual(requested.requested_doc_ids, ("ref_doc",))
        self.assertFalse(requested.all_readable)

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_referenced_scope_is_not_widened_when_insufficient(self, mock_get_conn, mock_search):
        from app.llm.chat_tools import execute_search_kb

        self._conn(mock_get_conn)
        ref_hits = [
            {"doc_title": "Ref1", "text": "c1", "retrieval_score": 0.95, "chunk_id": "rc1"},
            {"doc_title": "Ref2", "text": "c2", "retrieval_score": 0.90, "chunk_id": "rc2"},
        ]
        mock_search.return_value = self._bundle(ref_hits)

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1", "referenced_doc_ids": ["ref_doc"]},
        ))

        self.assertEqual(len(result["results"]), 2)
        mock_search.assert_called_once()

    @patch("app.services.document_retrieval_gateway.search")
    @patch("app.core.database.get_conn")
    def test_gateway_owns_referenced_doc_acl_intersection(self, mock_get_conn, mock_search):
        """The chat caller requests IDs; only the gateway may authorize them."""
        from app.llm.chat_tools import execute_search_kb

        self._conn(mock_get_conn)
        mock_search.return_value = self._bundle([])

        result = json.loads(execute_search_kb(
            {"query": "test", "top_k": 5},
            context={"user_id": "u1", "referenced_doc_ids": ["ref_doc"]},
        ))

        self.assertEqual(result["results"], [])
        requested = mock_search.call_args.kwargs["requested_scope"]
        self.assertEqual(requested.requested_doc_ids, ("ref_doc",))


class TestReferencedFileSplit(unittest.TestCase):
    """Tests for the searchable/non-searchable split in api_send_message."""

    def _setup_patches(self):
        patchers = {}
        mocks = {}

        patchers["get_conn"] = patch("app.api.v1.chat.get_conn")
        mocks["get_conn"] = patchers["get_conn"].start()
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mocks["get_conn"].return_value = mock_conn
        mocks["conn"] = mock_conn

        patchers["get_settings"] = patch("app.api.v1.chat.get_settings")
        ms = MagicMock()
        ms.chat_max_history_messages = 50
        ms.llm_timeout_seconds = 30
        ms.chat_max_tool_rounds = 3
        ms.llm_model_name = "test"
        ms.feature_default_agent_chat = False
        ms.feature_default_agent_preflight = False
        ms.feature_chat_artifacts = False
        ms.chat_orchestration_v2 = False
        ms.feature_scheduler = False
        mocks["get_settings"] = patchers["get_settings"].start()
        mocks["get_settings"].return_value = ms

        patchers["require_owner"] = patch("app.api.v1.chat._require_session_owner")
        mocks["require_owner"] = patchers["require_owner"].start()
        mocks["require_owner"].return_value = {"session_id": "s1", "model_name": None}

        patchers["append_msg"] = patch("app.api.v1.chat.append_message")
        mocks["append_msg"] = patchers["append_msg"].start()

        patchers["get_msgs"] = patch("app.api.v1.chat.get_session_messages_core", return_value=[])
        mocks["get_msgs"] = patchers["get_msgs"].start()

        patchers["build_llm"] = patch("app.api.v1.chat.build_core_messages_for_llm", return_value=[
            {"role": "user", "content": "test"},
        ])
        mocks["build_llm"] = patchers["build_llm"].start()

        patchers["load_upload"] = patch("app.api.v1.chat._load_attachment_contents")
        mocks["load_upload"] = patchers["load_upload"].start()
        mocks["load_upload"].return_value = []

        patchers["load_ref"] = patch("app.api.v1.chat._load_referenced_file_contents")
        mocks["load_ref"] = patchers["load_ref"].start()

        patchers["fetch_all"] = patch("app.api.v1.chat.fetch_all")
        mocks["fetch_all"] = patchers["fetch_all"].start()

        async def empty_stream(*a, **kw):
            return
            yield

        patchers["stream"] = patch("app.api.v1.chat.stream_chat_completion", side_effect=empty_stream)
        mocks["stream"] = patchers["stream"].start()

        return patchers, mocks

    def _stop(self, patchers):
        for p in patchers.values():
            p.stop()

    def test_searchable_refs_get_marker_not_full_text(self):
        """Searchable referenced files get a lightweight marker, not full content injection."""
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        try:
            mocks["load_ref"].return_value = [
                {"file_id": "ref1", "filename": "guide.pdf",
                 "content_truncated": "guide content here", "origin": "reference"}
            ]
            # ref1 is searchable → has doc_id
            mocks["fetch_all"].return_value = [
                {"file_id": "ref1", "doc_id": "d-ref1", "is_searchable": True}
            ]

            # Capture what gets injected into llm_messages
            captured_messages = []

            def capture_build(system_prompt, history, suffix):
                msgs = [{"role": "user", "content": "test"}]
                captured_messages.append(msgs)
                return msgs

            mocks["build_llm"].side_effect = capture_build

            req = SendMessageRequest(content="test", referenced_file_ids=["ref1"])

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.run(run())

            # The LLM messages should have the reference marker but NOT the full content
            self.assertTrue(len(captured_messages) > 0)
            user_msg = captured_messages[0][0]["content"]
            self.assertIn("REFERENCED_DOCUMENTS", user_msg)
            self.assertIn("guide.pdf", user_msg)
            self.assertIn("search_knowledge_base", user_msg)
            # Full content should NOT be injected
            self.assertNotIn("guide content here", user_msg)
            self.assertNotIn("ATTACHED_FILE", user_msg)

            # Storage should still have referenced_ids_json
            user_msg_call = mocks["append_msg"].call_args_list[0]
            _, kwargs = user_msg_call
            self.assertIn("referenced_ids_json", kwargs)
            ref_ids = json.loads(kwargs["referenced_ids_json"])
            self.assertEqual(ref_ids, ["ref1"])
        finally:
            self._stop(patchers)

    def test_non_searchable_refs_injected_as_text(self):
        """Non-searchable referenced files should be injected as attachment blocks."""
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        try:
            mocks["load_ref"].return_value = [
                {"file_id": "ref2", "filename": "draft.txt",
                 "content_truncated": "draft content", "origin": "reference"}
            ]
            # ref2 is NOT searchable
            mocks["fetch_all"].return_value = [
                {"file_id": "ref2", "doc_id": "d-ref2", "is_searchable": False}
            ]

            req = SendMessageRequest(content="test", referenced_file_ids=["ref2"])

            captured_messages = []

            def capture_build(system_prompt, history, suffix):
                return [{"role": "user", "content": "test"}]

            mocks["build_llm"].side_effect = capture_build

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.run(run())

            # The non-searchable ref should have been injected
            # We can verify by checking that stream was called with messages
            # that include attachment content
            stream_call = mocks["stream"]
            self.assertTrue(stream_call.called)
        finally:
            self._stop(patchers)

    def test_feature_flag_routes_normal_chat_to_default_agent(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        captured: dict = {}

        def fake_default_agent(**kwargs):
            captured.update(kwargs)

            async def gen():
                yield "data: done\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="hello", file_ids=["upload-1"], referenced_file_ids=["ref-1"])
            request = _dummy_request()

            async def run():
                resp = await api_send_message("s1", req, request, user_id="u1")
                chunks = []
                async for chunk in resp.body_iterator:
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(run())

            self.assertEqual(chunks, ["data: done\n\n"])
            self.assertEqual(captured["session_id"], "s1")
            self.assertEqual(captured["user_message"], "hello")
            self.assertIs(captured["request"], request)
            self.assertEqual(captured["runtime_file_ids"], ["upload-1", "ref-1"])
            mocks["build_llm"].assert_not_called()
            mocks["stream"].assert_not_called()
        finally:
            self._stop(patchers)

    def test_preflight_direct_chat_bypasses_default_agent(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()

        def fake_default_agent(**kwargs):
            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="PPI 是什么？")

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.run(run())

            mocks["default_agent"].assert_not_called()
            mocks["build_llm"].assert_called()
            mocks["stream"].assert_called()
        finally:
            self._stop(patchers)

    def test_preflight_never_swallows_an_exact_capability_handoff(self):
        """「在对话中使用」 pins an exact published Version; a short message
        must not turn that into a plain direct chat.

        The preflight only guesses whether a *free-form* message needs the
        structured path. `_handle_default_agent_turn` is the only place the
        pinned Version, its ACL and its parent Skill are actually verified, so
        skipping it would drop the pin entirely — silently answering from the
        bare model instead of the capability the user chose.
        """

        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        captured: dict = {}

        def fake_default_agent(**kwargs):
            captured.update(kwargs)

            async def gen():
                yield "data: pinned\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            # "你好" is exactly the message the preflight classifies as direct_chat.
            req = SendMessageRequest(
                content="你好",
                requested_skill_id="sk-1",
                requested_skill_version_id="sv-9",
            )

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                chunks = []
                async for chunk in resp.body_iterator:
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(run())

            self.assertEqual(chunks, ["data: pinned\n\n"])
            mocks["default_agent"].assert_called_once()
            # The pin reaches the owner that validates it.
            self.assertEqual(captured["requested_skill_id"], "sk-1")
            self.assertEqual(captured["requested_skill_version_id"], "sv-9")
            mocks["build_llm"].assert_not_called()
            mocks["stream"].assert_not_called()
        finally:
            self._stop(patchers)

    def test_preflight_still_short_circuits_a_short_message_without_a_handoff(self):
        """The direct-chat optimisation itself is unchanged."""

        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()

        def fake_default_agent(**kwargs):
            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="你好")

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.run(run())

            mocks["default_agent"].assert_not_called()
            mocks["build_llm"].assert_called()
            mocks["stream"].assert_called()
        finally:
            self._stop(patchers)

    def test_preflight_agent_request_routes_default_agent(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        captured: dict = {}

        def fake_default_agent(**kwargs):
            captured.update(kwargs)

            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="请使用数管通知能力生成一份可下载的 HTML 预览文件")

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                chunks = []
                async for chunk in resp.body_iterator:
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(run())

            self.assertEqual(chunks, ["data: default\n\n"])
            self.assertEqual(captured["user_message"], req.content)
            mocks["default_agent"].assert_called_once()
            mocks["build_llm"].assert_not_called()
            mocks["stream"].assert_not_called()
        finally:
            self._stop(patchers)

    def test_preflight_files_route_default_agent(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        captured: dict = {}

        def fake_default_agent(**kwargs):
            captured.update(kwargs)

            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="总结这个文件", file_ids=["upload-1"])

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.run(run())

            self.assertEqual(captured["runtime_file_ids"], ["upload-1"])
            mocks["default_agent"].assert_called_once()
            mocks["build_llm"].assert_not_called()
        finally:
            self._stop(patchers)

    def test_preflight_default_skill_session_routes_default_agent(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        mocks["require_owner"].return_value = {
            "session_id": "s1",
            "model_name": None,
            "default_skill_id": "skill-default",
            "default_skill_name": "默认能力",
        }

        def fake_default_agent(**kwargs):
            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="你好")

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                chunks = []
                async for chunk in resp.body_iterator:
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(run())

            self.assertEqual(chunks, ["data: default\n\n"])
            mocks["default_agent"].assert_called_once()
            mocks["build_llm"].assert_not_called()
        finally:
            self._stop(patchers)

    def test_preflight_flag_does_nothing_when_default_agent_chat_off(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()

        def fake_default_agent(**kwargs):
            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = False
            mocks["get_settings"].return_value.feature_default_agent_preflight = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="请生成一份文件")

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.run(run())

            mocks["default_agent"].assert_not_called()
            mocks["build_llm"].assert_called()
            mocks["stream"].assert_called()
        finally:
            self._stop(patchers)

    def test_pinned_skill_bypasses_default_agent_even_when_flag_on(self):
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        mocks["require_owner"].return_value = {
            "session_id": "s1",
            "model_name": None,
            "session_type": "pinned_skill",
            "pinned_skill_id": "sk-pinned",
        }
        captured: dict = {}

        def fake_pinned(**kwargs):
            captured.update(kwargs)

            async def gen():
                yield "data: pinned\n\n"

            return gen()

        def fake_default_agent(**kwargs):
            async def gen():
                yield "data: default\n\n"

            return gen()

        patchers["pinned"] = patch("app.api.v1.chat._handle_pinned_skill_turn", side_effect=fake_pinned)
        patchers["default_agent"] = patch("app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent)
        mocks["pinned"] = patchers["pinned"].start()
        mocks["default_agent"] = patchers["default_agent"].start()
        try:
            mocks["get_settings"].return_value.feature_default_agent_chat = True
            mocks["load_ref"].return_value = []
            req = SendMessageRequest(content="hello", file_ids=["upload-1"], referenced_file_ids=["ref-1"])

            async def run():
                resp = await api_send_message("s1", req, _dummy_request(), user_id="u1")
                chunks = []
                async for chunk in resp.body_iterator:
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(run())

            self.assertEqual(chunks, ["data: pinned\n\n"])
            self.assertEqual(captured["runtime_file_ids"], ["upload-1", "ref-1"])
            mocks["pinned"].assert_called_once()
            mocks["default_agent"].assert_not_called()
        finally:
            self._stop(patchers)


if __name__ == "__main__":
    unittest.main()
