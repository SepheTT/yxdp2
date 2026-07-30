"""Generic Chat route wiring for unified grounding.

Covers only the first wiring slice:
- the generic native chat request creates exactly one HostReceiptRegistry and
  every search_knowledge_base invocation of that request receives it through the
  same mutable tool_context;
- registries are distinct per request;
- the Default Agent route never creates one;
- tool availability/routing is untouched;
- the generic system prompt carries the visible-citation contract.
"""
from __future__ import annotations

import asyncio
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


def _event(event_type: str, data):
    return SimpleNamespace(type=event_type, data=data)


class _ChatRouteHarness(unittest.TestCase):
    """Minimal patch set to drive api_send_message's generic native path."""

    def _setup_patches(self):
        patchers = {}
        mocks = {}

        patchers["get_conn"] = patch("app.api.v1.chat.get_conn")
        mocks["get_conn"] = patchers["get_conn"].start()
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mocks["get_conn"].return_value = mock_conn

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
        mocks["settings"] = ms

        patchers["require_owner"] = patch("app.api.v1.chat._require_session_owner")
        mocks["require_owner"] = patchers["require_owner"].start()
        mocks["require_owner"].return_value = {"session_id": "s1", "model_name": None}

        patchers["append_msg"] = patch("app.api.v1.chat.append_message")
        mocks["append_msg"] = patchers["append_msg"].start()

        patchers["get_msgs"] = patch("app.api.v1.chat.get_session_messages_core", return_value=[])
        mocks["get_msgs"] = patchers["get_msgs"].start()

        patchers["build_llm"] = patch(
            "app.api.v1.chat.build_core_messages_for_llm",
            return_value=[{"role": "user", "content": "test"}],
        )
        mocks["build_llm"] = patchers["build_llm"].start()

        patchers["load_upload"] = patch("app.api.v1.chat._load_attachment_contents", return_value=[])
        mocks["load_upload"] = patchers["load_upload"].start()

        patchers["load_ref"] = patch("app.api.v1.chat._load_referenced_file_contents", return_value=[])
        mocks["load_ref"] = patchers["load_ref"].start()

        patchers["fetch_all"] = patch("app.api.v1.chat.fetch_all", return_value=[])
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

    def _kb_search_stream(self, mocks, *, call_count: int):
        """Make round 0 emit `call_count` search_knowledge_base calls, then stop."""
        rounds = {"n": 0}

        async def fake_stream(*a, **kw):
            rounds["n"] += 1
            if rounds["n"] > 1:
                return
            for idx in range(call_count):
                yield _event(
                    "tool_call_done",
                    {
                        "id": f"call-{idx}",
                        "name": "search_knowledge_base",
                        "args": {"query": "阿司匹林"},
                    },
                )

        mocks["stream"].side_effect = fake_stream

    def _run_turn(self, session_id="s1", content="阿司匹林用法"):
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        async def run():
            resp = await api_send_message(
                session_id, SendMessageRequest(content=content), _dummy_request(), user_id="u1"
            )
            async for _ in resp.body_iterator:
                pass

        asyncio.run(run())


class TestGenericChatReceiptRegistryWiring(_ChatRouteHarness):
    def test_every_kb_tool_call_gets_the_one_request_registry(self):
        from app.services.knowledge_source_projection_service import (
            SCOPE_SYSTEM_KB,
            HostReceiptRegistry,
        )

        patchers, mocks = self._setup_patches()
        contexts: list[dict] = []

        def fake_execute(executor, args, context, **kwargs):
            contexts.append(context)
            return json.dumps({"results": []}, ensure_ascii=False)

        patchers["exec_tool"] = patch(
            "app.api.v1.chat._execute_tool_with_persistence", side_effect=fake_execute
        )
        patchers["exec_tool"].start()
        try:
            self._kb_search_stream(mocks, call_count=2)
            self._run_turn()

            self.assertEqual(len(contexts), 2)
            registries = [ctx.get("knowledge_receipt_registry") for ctx in contexts]
            for registry in registries:
                self.assertIsInstance(registry, HostReceiptRegistry)
                self.assertEqual(registry.scope, SCOPE_SYSTEM_KB)
            # Same mutable context object → one registry for the whole request,
            # so receipts minted by the first call are visible to the second.
            self.assertIs(contexts[0], contexts[1])
            self.assertIs(registries[0], registries[1])
            self.assertEqual(
                [key for key in contexts[0] if key == "knowledge_receipt_registry"],
                ["knowledge_receipt_registry"],
            )
        finally:
            self._stop(patchers)

    def test_registry_is_distinct_per_request(self):
        patchers, mocks = self._setup_patches()
        contexts: list[dict] = []

        def fake_execute(executor, args, context, **kwargs):
            contexts.append(context)
            return json.dumps({"results": []}, ensure_ascii=False)

        patchers["exec_tool"] = patch(
            "app.api.v1.chat._execute_tool_with_persistence", side_effect=fake_execute
        )
        patchers["exec_tool"].start()
        try:
            self._kb_search_stream(mocks, call_count=1)
            self._run_turn()
            self._kb_search_stream(mocks, call_count=1)
            self._run_turn()

            self.assertEqual(len(contexts), 2)
            first = contexts[0]["knowledge_receipt_registry"]
            second = contexts[1]["knowledge_receipt_registry"]
            self.assertIsNot(first, second)
            self.assertNotEqual(first.request_id, second.request_id)
            self.assertNotEqual(first.registry_id, second.registry_id)
            # A ref minted by one request cannot resolve in the other.
            receipt = first.mint(
                document_id="d1",
                document_name="指南",
                usage="citation",
                runtime_owner="chat",
                chunk_id="c1",
            )
            self.assertIsNone(second.get(receipt.source_ref))
            self.assertTrue(second.is_foreign_ref(receipt.source_ref))
        finally:
            self._stop(patchers)

    def test_tool_availability_and_routing_unchanged(self):
        from app.llm.chat_tools import CHAT_TOOLS

        patchers, mocks = self._setup_patches()

        def fake_execute(executor, args, context, **kwargs):
            return json.dumps({"results": []}, ensure_ascii=False)

        patchers["exec_tool"] = patch(
            "app.api.v1.chat._execute_tool_with_persistence", side_effect=fake_execute
        )
        patchers["exec_tool"].start()
        try:
            self._kb_search_stream(mocks, call_count=1)
            self._run_turn()

            offered = [
                t["function"]["name"] for t in mocks["stream"].call_args_list[0][1]["tools"]
            ]
            expected = [
                t["function"]["name"]
                for t in CHAT_TOOLS
                if t["function"]["name"] != "create_scheduled_task"
            ]
            self.assertEqual(offered, expected)
        finally:
            self._stop(patchers)

    def test_default_agent_route_creates_no_registry(self):
        patchers, mocks = self._setup_patches()

        def fake_default_agent(**kwargs):
            async def gen():
                yield "data: done\n\n"

            return gen()

        patchers["default_agent"] = patch(
            "app.api.v1.chat._handle_default_agent_turn", side_effect=fake_default_agent
        )
        patchers["default_agent"].start()
        patchers["registry"] = patch("app.api.v1.chat._new_chat_receipt_registry")
        mock_registry = patchers["registry"].start()
        try:
            mocks["settings"].feature_default_agent_chat = True
            self._run_turn()
            mock_registry.assert_not_called()
        finally:
            self._stop(patchers)


class TestChatReceiptRegistryFactory(unittest.TestCase):
    def test_factory_scope_and_uniqueness(self):
        from app.api.v1.chat import _new_chat_receipt_registry
        from app.services.knowledge_source_projection_service import (
            SCOPE_SYSTEM_KB,
            HostReceiptRegistry,
        )

        first = _new_chat_receipt_registry("s1")
        second = _new_chat_receipt_registry("s1")
        for registry in (first, second):
            self.assertIsInstance(registry, HostReceiptRegistry)
            self.assertEqual(registry.scope, SCOPE_SYSTEM_KB)
            self.assertEqual(registry.receipts, ())
        self.assertNotEqual(first.request_id, second.request_id)
        self.assertNotEqual(first.registry_token, second.registry_token)


class TestGenericChatCitationPromptContract(unittest.TestCase):
    def test_visible_citation_format_is_specified(self):
        from app.api.v1.chat import _SYSTEM_PROMPT

        self.assertIn("来源：《文档名》第 N 页", _SYSTEM_PROMPT)
        # Title-only fallback when the returned hit has no page.
        self.assertIn("来源：《文档名》", _SYSTEM_PROMPT)
        self.assertIn("没有页码", _SYSTEM_PROMPT)
        # Only when returned content was actually used.
        self.assertIn("search_knowledge_base", _SYSTEM_PROMPT)
        self.assertIn("实际使用", _SYSTEM_PROMPT)
        # No source requirement for ordinary non-KB answers.
        self.assertIn("普通回答不需要写来源", _SYSTEM_PROMPT)

    def test_internal_identifiers_are_forbidden_in_output(self):
        from app.api.v1.chat import _SYSTEM_PROMPT

        for token in ("doc_id", "chunk_id", "file_id", "source_ref", "检索分数", "切片编号"):
            self.assertIn(token, _SYSTEM_PROMPT)
        self.assertIn("绝对禁止", _SYSTEM_PROMPT)
        # The old "just name the document" instruction must be gone, otherwise
        # the model has two conflicting citation contracts.
        self.assertNotIn("引用知识库内容时，标注来源文档名称", _SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
